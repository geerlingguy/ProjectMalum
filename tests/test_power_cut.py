#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""linux_build.py on drives that lose their power, lie about their size or have errors (rig/linux_cuts.py)."""
from __future__ import annotations

import hashlib
import io
import random
import ssl
import struct
import sys
import tempfile
import unittest
import urllib.error
import uuid
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "rig")]
import cutdrive  # noqa: E402
import linux_cuts  # noqa: E402
import test_aea  # noqa: E402
from linux_cuts import small  # noqa: E402

import gpt  # noqa: E402
import install_drive  # noqa: E402
import install_events as events  # noqa: E402
import install_linux  # noqa: E402
import install_media as media  # noqa: E402
import ipsw_stream as stream  # noqa: E402

GIB = 1 << 30


@unittest.skipUnless(cutdrive.can_show_files(), "needs qemu-storage-daemon and FUSE")
class PowerCutTest(linux_cuts.Bench):
    def runs_on(self, drive, note) -> str:
        receipt, text = self.build(drive, note)
        self.assertTrue(receipt, text[-800:])
        self.check_drive(drive, receipt)
        return text

    def test_goes_on_after_a_cut_anywhere(self):
        """A few flushes and a few moments in between, chosen by a fixed seed."""
        whole = self.new_drive()
        self.assertTrue(self.build(whole, None)[0])
        rng = random.Random(28)
        last = len(whole.history)
        for count in (*rng.sample(whole.cuts(), 6), *rng.sample(range(last), 3), last - 2, last):
            with self.subTest(count=count, of=last):
                drive = whole.after_cut(count, lambda op: rng.random() < 0.5, rng)
                self.runs_on(drive, linux_cuts.remembered(whole, count, rng.randrange(2)))

    def test_a_drive_that_was_in_use_goes_on(self):
        """The first run takes away the old partition table. That must not make it a drive nobody knows."""
        whole = self.new_drive()
        whole.write(0, random.Random(1).randbytes(300 << 10))
        self.assertTrue(self.build(whole, None)[0])
        count = [i for i, op in enumerate(whole.history) if op.kind == cutdrive.NOTE and op.note and
                 "Cryptex1,SystemOS" in op.note][0] + 1
        drive = whole.after_cut(count)
        self.assertTrue(self.build(drive, linux_cuts.remembered(whole, count, 0))[0])
        end = linux_cuts.START + len(self.system)
        again = sum(op.length for op in drive.history if op.kind == cutdrive.WRITE and small.BLOCK + linux_cuts.START
                    <= op.offset < end)
        self.assertEqual(again, 0, "the OS image was downloaded and written again")

    def test_another_drive_does_not_go_on(self):
        whole = self.new_drive()
        self.assertTrue(self.build(whole, None)[0])
        count = whole.cuts()[len(whole.cuts()) // 2]
        self.assertNotIn("no longer has", self.runs_on(self.new_drive(), linux_cuts.remembered(whole, count, 0)))

    def test_a_drive_that_is_smaller_than_it_says(self):
        for real in (8 * GIB, 16 * GIB):
            with self.subTest(real=real):
                drive = self.new_drive()
                drive.real_size = real
                receipt, text = self.build(drive, None)
                self.assertIsNone(receipt, "it says that this drive is ready")
                self.assertIn("smaller than it says", text)
                self.assertLess(drive.history[-1].place, 1 << 20, "it was noticed only after the download")

    def test_errors_of_the_drive(self):
        whole = self.new_drive()
        self.assertTrue(self.build(whole, None)[0])
        writes = [op for op in whole.history if op.kind == cutdrive.WRITE and op.offset >= linux_cuts.START]
        for op in random.Random(5).sample(writes, 6):
            for kind in ("write", "read"):
                with self.subTest(kind=kind, offset=op.offset):
                    drive = self.new_drive()
                    drive.faults.append(cutdrive.broken(op.offset, op.offset + 512, (kind,)))
                    receipt, text = self.build(drive, None)
                    drive.faults.clear()
                    self.assertIsNone(receipt, text[-300:])
                    self.assertIsNone(self.table(drive), "it looks like a finished drive")
                    self.runs_on(drive, linux_cuts.remembered(drive, len(drive.history), 0))


@unittest.skipUnless(cutdrive.can_show_files(), "needs qemu-storage-daemon and FUSE")
class TableTest(unittest.TestCase):
    def test_a_header_is_never_there_without_its_entries(self):
        """Each of the last writes may be lost alone, and a header without its entries is a damaged table."""
        drive = cutdrive.Drive(64 << 20)
        with cutdrive.as_file(drive) as path, open(path, "r+b", buffering=0) as file:
            gpt.write_table(file, drive.size // 512, [{"type": install_drive.EFI_TYPE, "guid": str(uuid.UUID(int=1)),
                                                       "first_lba": 2048, "last_lba": 8191, "name": "BOOT"}], uuid.UUID(int=2))
        headers = 0
        for count in range(len(drive.history) + 1):
            for lost in range(count):
                after = drive.after_cut(count, lambda op, lost=lost: op is not drive.history[lost])
                for at in (1, drive.size // 512 - 1):
                    head = after.read(at * 512, 92)
                    if head[:8] == b"EFI PART":
                        headers += 1
                        table, = struct.unpack_from("<Q", head, 72)
                        self.assertEqual(zlib.crc32(after.read(table * 512, 128 * 128)), struct.unpack_from("<I", head, 88)[0],
                                         f"cut behind {count}, without {lost}: the header in sector {at} has no entries")
        self.assertGreater(headers, 0)


class PartsTest(unittest.TestCase):
    """The small file with the start parts of macOS, which stays on the computer that runs the installer."""

    def setUp(self):
        self.addCleanup(events.set_reporter, events.CURRENT)
        events.set_reporter(events.Reporter(out=io.StringIO(), err=io.StringIO()))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        parts = {"kernel": b"k" * 5000, "tree": b"t" * 3000, "cache": b"c" * 100}
        with zipfile.ZipFile(self.dir / "ipsw", "w") as z:
            z.writestr("BuildManifest.plist", b"manifest")
            for name, data in parts.items():
                z.writestr(name, data)
        manifest = {key: {"Info": {"Path": name}, "Digest": hashlib.sha384(parts[name]).digest()}
                    for key, name in (("KernelCache", "kernel"), ("DeviceTree", "tree"), ("OSTrustCache", "cache"))}
        patch = mock.patch.object(media, "manifest_identity", lambda _: manifest)
        patch.start()
        self.addCleanup(patch.stop)
        self.args = SimpleNamespace(cache=self.dir / "cache", ipsw=self.dir / "ipsw")
        self.rep = events.CURRENT

    def test_a_file_that_a_power_cut_emptied_is_fetched_again(self):
        """ext4 has the name on the drive up to 30 seconds before the contents."""
        def contents(path):
            with zipfile.ZipFile(path) as z:  # not its bytes: it also has the time when it was made
                return {name: z.read(name) for name in z.namelist()}

        out = install_linux.fetch_parts(self.args, self.rep)
        good, parts = out.read_bytes(), contents(out)
        for name, bad in (("empty", b""), ("half", good[:len(good) // 2]), ("damaged", good.replace(b"k" * 9, b"x" * 9))):
            with self.subTest(name):
                out.write_bytes(bad)
                self.assertEqual(contents(install_linux.fetch_parts(self.args, self.rep)), parts)
        with mock.patch.object(stream, "boot_parts", side_effect=AssertionError("fetched again")):
            install_linux.fetch_parts(self.args, self.rep)

    def test_it_is_on_the_drive_before_it_has_its_name(self):
        order = []
        real = {name: getattr(stream.os, name) for name in ("fsync", "replace")}
        with mock.patch.object(stream.os, "fsync", lambda fd: (order.append("fsync"), real["fsync"](fd))[1]), \
                mock.patch.object(stream.os, "replace", lambda a, b: (order.append("name"), real["replace"](a, b))[1]):
            install_linux.fetch_parts(self.args, self.rep)
            self.assertEqual(order, ["fsync", "name", "fsync"])
            order.clear()
            stream.Resume(self.dir / "note", "drive").put("OS", [1])
            self.assertEqual(order, ["fsync", "name", "fsync"])

    def test_a_wrong_clock_is_named(self):
        said = []
        self.rep.info = lambda step, text, **_: said.append(text)
        error = urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate is not yet valid"))
        remote = stream.Remote("https://x/y", 10, patience=-1, urlopen=mock.Mock(side_effect=error), sleep=lambda _: None)
        with self.assertRaisesRegex(media.MediaError, "clock"):
            remote.read(5)

    def test_the_key_server_gets_as_much_patience_as_the_download(self):
        """A home router needs a few minutes to start again."""
        now, tries = [0.0], []

        def key(_head):
            tries.append(now[0])
            if now[0] < 300:
                raise urllib.error.URLError("no route")
            return test_aea.KEY

        data = test_aea.archive(b"x" * 100000)
        ipsw = SimpleNamespace(info=lambda _: SimpleNamespace(file_size=len(data), filename="os.aea"),
                               reader=lambda _key, start: lambda count: data[start:start + count])
        with mock.patch.object(media, "aea_key", key), mock.patch.object(stream.time, "monotonic", lambda: now[0]), \
                mock.patch.object(stream.time, "sleep", lambda s: now.__setitem__(0, now[0] + s)):
            self.assertEqual(stream._open_archive(ipsw, "OS").size, 100000)


if __name__ == "__main__":
    unittest.main()
