#!/usr/bin/env python3
"""Deterministic unit tests for malum-xlate/pack_altra.py and the Altra EL2 stub."""
from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
XLATE = REPO_ROOT / "malum-xlate"
sys.path.insert(0, str(XLATE))

import pack_altra as pa  # noqa: E402


def fake_kernelcache() -> bytearray:
    kc = bytearray(pa.PA48_PATCHES[0][0] - pa.VMA2_VIRT_BASE + 4)
    for va, fmt, old, _ in pa.PA48_PATCHES:
        struct.pack_into(fmt, kc, va - pa.VMA2_VIRT_BASE, old)
    return kc


class TestPa48(unittest.TestCase):
    def test_only_ips_changes(self) -> None:
        for _, fmt, old, new in pa.PA48_PATCHES:
            if fmt == "<Q":
                self.assertEqual((old >> 32) & 7, 0b010)
                self.assertEqual((new >> 32) & 7, 0b101)
                self.assertEqual(old & ~(7 << 32), new & ~(7 << 32))
            else:  # MOVK Xd, #imm16, LSL #32: the immediate holds TCR_EL1[47:32]
                self.assertEqual(old & ~(0xFFFF << 5), new & ~(0xFFFF << 5))
                self.assertEqual(((old >> 5) & 0xFFFF, (new >> 5) & 0xFFFF), (0x22, 0x25))

    def test_patches_every_site(self) -> None:
        out = pa.patch_pa48(bytes(fake_kernelcache()))
        for va, fmt, _, new in pa.PA48_PATCHES:
            self.assertEqual(struct.unpack_from(fmt, out, va - pa.VMA2_VIRT_BASE)[0], new)

    def test_rejects_unexpected_or_short_input(self) -> None:
        for va, _, _, _ in pa.PA48_PATCHES:
            kc = fake_kernelcache()
            kc[va - pa.VMA2_VIRT_BASE] ^= 1
            with self.assertRaises(ValueError):
                pa.patch_pa48(bytes(kc))
        with self.assertRaises(ValueError):
            pa.patch_pa48(bytes(64))


class TestLayout(unittest.TestCase):
    def test_block_mapping_congruence(self) -> None:
        self.assertEqual((pa.PHYS_BASE - pa.VIRT_BASE) % 0x2000000, 0)

    def test_payload_round_trip(self) -> None:
        segments = [(pa.HANDOFF_PA, pa.build_handoff()), (pa.EL2_PA, b"stub" * 100)]
        blob = pa.pack_payload(segments)
        fields = pa.HEADER.unpack_from(blob)
        self.assertEqual(fields[:3], (pa.PAYLOAD_MAGIC, pa.FORMAT_VERSION, 2))
        for i, (addr, data) in enumerate(segments):
            off, seg_pa, size = pa.SEGMENT.unpack_from(blob, pa.HEADER.size + i * pa.SEGMENT.size)
            self.assertEqual((seg_pa, blob[off:off + size]), (addr, data))

    def test_rejects_bad_segments(self) -> None:
        for segments in ([], [(pa.EL2_PA, b"x")] * 2, [(pa.REGION_PA - 1, b"x")], [(pa.TOP_KD, b"x")],
                         [(pa.EL2_PA + i * 16, b"x") for i in range(pa.MAX_SEGMENTS + 1)]):
            with self.assertRaises(ValueError):
                pa.pack_payload(segments)

    def test_trustcache_wrapping(self) -> None:
        tc = struct.pack("<I16sI", 2, bytes(16), 0)
        self.assertEqual(pa.external_trustcache(tc), struct.pack("<II", 1, 8) + tc)
        with self.assertRaises(ValueError):
            pa.external_trustcache(b"\x09" * 32)

    def test_boot_args_limit(self) -> None:
        self.assertEqual(len(pa.build_boot_args(1, "")), 0x1000)
        with self.assertRaises(ValueError):
            pa.build_boot_args(1, "x" * 1024)


class TestStub(unittest.TestCase):
    def test_header_matches_c_layout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src, obj = Path(td) / "t.c", Path(td) / "t.o"
            checks = [("struct malum_payload", "segments", pa.HEADER.size),
                      ("struct malum_payload", "board_cntfrq_hz", pa.HEADER.size - 8),
                      ("struct malum_handoff", "boot_args_pa", len(pa.build_handoff()) - 8)]
            src.write_text('#include "malum_handoff.h"\n' + "".join(
                f"_Static_assert(__builtin_offsetof({t}, {m}) == {o}, \"{m}\");\n" for t, m, o in checks)
                + f"_Static_assert(sizeof(struct malum_payload) == {pa.HEADER_SIZE}, \"size\");\n"
                + f"_Static_assert(MALUM_PAYLOAD_MAGIC == {pa.PAYLOAD_MAGIC}ULL, \"magic\");\n"
                + f"_Static_assert(MALUM_HANDOFF_MAGIC == {pa.HANDOFF_MAGIC}ULL, \"magic\");\n")
            subprocess.run(["aarch64-linux-gnu-gcc", "-ffreestanding", "-I", str(XLATE), "-c", str(src),
                            "-o", str(obj)], check=True)

    def test_stub_is_position_independent(self) -> None:
        """The stub is linked at the Pi's address but runs wherever the loader reserved memory."""
        ld = (XLATE / "malum_el2.ld").read_text()
        self.assertEqual(ld.count("0x40080000;"), 1)
        with tempfile.TemporaryDirectory() as td:
            blobs = [pa.build_stub(Path(td))]
            moved = Path(td) / "moved.ld"
            moved.write_text(ld.replace("0x40080000;", "0x52340000;"))
            elf, binf = Path(td) / "moved.elf", Path(td) / "moved.bin"
            subprocess.run(["aarch64-linux-gnu-gcc", "-ffreestanding", "-nostdlib", "-static", "-no-pie", "-Os",
                            "-mcpu=cortex-a76", "-DTARGET_ALTRA", "-Wl,--build-id=none", f"-Wl,-T,{moved}",
                            str(XLATE / "malum_el2.S"), str(XLATE / "malum_el2.c"), "-o", str(elf)], check=True)
            subprocess.run(["aarch64-linux-gnu-objcopy", "-O", "binary", str(elf), str(binf)], check=True)
            blobs.append(binf.read_bytes())
        self.assertEqual(blobs[0], blobs[1])


if __name__ == "__main__":
    unittest.main()
