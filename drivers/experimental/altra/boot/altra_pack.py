# SPDX-License-Identifier: MIT
"""Makes payload.bin for the UEFI loader of an Ampere Altra machine: the EL2 stub, Apple's kernel and what it needs, each with its address.

Used by the pack_*.py of each board, which knows the board's name. Needs aarch64-linux-gnu-gcc, and Apple's files as
core/kernel/README.md says. The payload has Apple's kernel in it, so it must not be given to others.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import altra_boot_data as data  # noqa: E402
import altra_cpus  # noqa: E402
import altra_kernel  # noqa: E402
import altra_psets  # noqa: E402
import altra_tickets  # noqa: E402
from extract_ipsw import unwrap_im4p  # noqa: E402  (core/kernel, which altra_boot_data adds to the path)

DEVICE_TREE = Path(os.environ.get("MALUM_DOWNLOADS_DIR", "build/downloads/macos27-27.2.1-26B131")) / "DeviceTree.vma2macosap.bin"
CFLAGS = ["-ffreestanding", "-nostdlib", "-static", "-Os", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-mcpu=neoverse-n1",
          "-mgeneral-regs-only", "-mstrict-align", "-mno-outline-atomics", "-fno-pic", "-fno-pie", "-no-pie", "-fno-jump-tables",
          "-fno-tree-loop-distribute-patterns", "-fno-stack-protector", "-fno-asynchronous-unwind-tables", "-Wl,--build-id=none",
          "-Wl,-z,noexecstack"]
# struct payload and struct payload_piece of altra_payload.h
HEADER, PIECE, MOST_PIECES = struct.Struct("<QII14Q"), struct.Struct("<3Q"), 8
MAGIC, VERSION = int.from_bytes(b"MALUMALT", "little"), 3
PAGE = 4096
# Code hashes of no program, which the installer of an add-on can replace (core/kext/addon_slot.h)
SPARES = {b"ADDON SPARE HASH" + struct.pack(">I", i): bytes([2, 0, 0, 0]) for i in range(32)}
KERNEL_BYTES = 81_674_240  # vma2_arm64.img of 26B131


class PackError(ValueError):
    pass


@dataclass(frozen=True)
class Piece:
    name: str
    at: int
    content: bytes


def _run(*command: object) -> str:
    done = subprocess.run([str(c) for c in command], capture_output=True, text=True)
    if done.returncode:
        raise PackError(f"{command[0]} failed:\n{done.stderr}")
    return done.stdout


def build_el2(machine: data.Machine, at: data.Layout, work: Path, entry: int | None = None, kernel_cpus: int = altra_cpus.STOCK_CPUS) -> bytes:
    elf, binary = work / "altra_el2.elf", work / "altra_el2.bin"
    values = {"UART_BASE": machine.uart, "GICD_BASE": machine.gicd, "GICR_BASE": machine.gicr, "GICR_BYTES": machine.gicr_bytes,
              "KERNEL_ENTRY_PA": at.entry if entry is None else entry, "BOOT_ARGS_PA": at.boot_args, "KERNEL_CPUS": kernel_cpus}
    _run("aarch64-linux-gnu-gcc", *CFLAGS, *(f"-D{name}={value:#x}ULL" for name, value in values.items()),
         f"-Wl,--defsym=el2_pa={at.el2:#x}", "-Wl,-T", HERE / "altra_el2.ld", HERE / "altra_el2.S", HERE / "altra_el2.c", "-o", elf)
    _run("aarch64-linux-gnu-objcopy", "-O", "binary", elf, binary)
    ends = [int(line.split()[0], 16) for line in _run("aarch64-linux-gnu-nm", elf).splitlines() if line.endswith(" __bss_end")]
    if ends[0] > at.phys_base:
        raise PackError("the EL2 stub runs into the kernel's memory")
    return binary.read_bytes()


def trustcache(files: list[bytes]) -> bytes:
    """The programs that the kernel lets run, as iBoot passes them: a table of one list, because the kernel leaves out later ones."""
    lists = [unwrap_im4p(raw) if raw[:1] == b"\x30" else raw for raw in files]
    programs, sizes = {}, {1: 22, 2: 24}
    for one in lists:
        version, count = struct.unpack_from("<I16xI", one) if len(one) >= 24 else (0, 0)
        if version not in sizes or len(one) != 24 + count * sizes[version]:
            raise PackError("not a trust cache of version 1 or 2")
        for at in range(24, len(one), sizes[version]):
            # A single list keeps its launch constraints, in the last two bytes. A copied system, with several, doesn't meet them all.
            constraint = one[at + 22:at + sizes[version]] if len(lists) == 1 else b""
            programs.setdefault(one[at:at + 20], one[at:at + 22] + constraint.ljust(2, b"\0"))
    programs |= {code: code + rest for code, rest in SPARES.items()}
    return struct.pack("<III16sI", 1, 8, 2, lists[0][4:20] if lists else b"", len(programs)) + b"".join(v for _, v in sorted(programs.items()))


def pack(machine: data.Machine, at: data.Layout, pieces: list[Piece]) -> bytes:
    if not 0 < len(pieces) <= MOST_PIECES:
        raise PackError(f"{len(pieces)} pieces; the loader takes from 1 to {MOST_PIECES}")
    # The kernel writes its first page tables from at.free on with the caches off, so the loader cleans that memory, too.
    loaded = at.free + 0x40_0000 - at.start
    if at.start + loaded > at.end:
        raise PackError("the pieces don't fit in the kernel's memory")
    last, before = at.start, "the start of the RAM"
    for piece in sorted(pieces, key=lambda p: p.at):
        if piece.at < last or piece.at + len(piece.content) > at.free:
            raise PackError(f"{piece.name} at {piece.at:#x} runs into {before} or over the end")
        last, before = piece.at + len(piece.content), piece.name
    card_ram = machine.card.ram if machine.card else (0, 0)
    if card_ram[1] and card_ram[0] < at.end and at.start < sum(card_ram):
        raise PackError("the graphics card's RAM is the kernel's, too")
    header = HEADER.pack(MAGIC, VERSION, len(pieces), at.start, at.end - at.start, loaded, at.el2, at.rtc, machine.uart,
                         machine.gicd, machine.gicr, machine.gicr_bytes, machine.boot_frame, machine.boot_mpidr, machine.timer_hz, *card_ram)
    table, body = bytearray(), bytearray()
    for piece in pieces:
        body += bytes(-len(body) % PAGE)
        table += PIECE.pack(PAGE + len(body), piece.at, len(piece.content))
        body += piece.content
    return (header + table).ljust(PAGE, b"\0") + bytes(body)


def make_payload(name: str, machine: data.Machine, kernel: bytes, stock_tree: bytes, work: Path, *, cpus: int, ram_gib: int,
                 ramdisk: bytes = b"", trusted: list[bytes] | None = None, volume: str = "", extra_args: str = "", msi_frame_va: int = 0) -> bytes:
    if len(kernel) < KERNEL_BYTES:
        raise PackError(f"the kernel has {len(kernel)} bytes, and macOS 27.2.1 (26B131) at least {KERNEL_BYTES}: the file is cut off")
    at, trust = data.Layout.of(machine, ram_gib, len(ramdisk)), trustcache(trusted or [])
    from_drive = machine.nvme is not None and not ramdisk
    if volume and not from_drive:
        raise PackError("--volume is for a start from the NVMe drive")
    if msi_frame_va and not machine.usb:
        raise PackError("the machine's file names no USB controller: run altra_machine.py with --usb")
    if msi_frame_va and not 0 <= msi_frame_va - data.KERNEL_BASE_VA < len(kernel):
        raise PackError(f"the MSI frame at {msi_frame_va:#x} is not in the kernel")
    msi_frame = msi_frame_va and at.phys_base + msi_frame_va - data.VIRT_BASE
    kernel, room = altra_kernel.patch(kernel), altra_cpus.STOCK_CPUS
    if cpus > altra_cpus.CPUS:
        kernel, room = altra_psets.make_room(kernel), altra_psets.CPUS
        if cpus > altra_psets.TICKET_CPUS:
            kernel = altra_tickets.count_by_one(kernel)
    elif cpus > room:
        kernel, room = altra_cpus.make_room(kernel), altra_cpus.CPUS
    if msi_frame and machine.i210:
        extra_args = f"{data.I210_ARGS} {extra_args}"
    tree = data.device_tree(stock_tree, name, machine, at, cpus, len(trust), from_drive, volume, msi_frame)
    pieces = [Piece("the clock", at.rtc, bytes(data.RTC_BYTES)), Piece("the EL2 stub", at.el2, build_el2(machine, at, work, kernel_cpus=room)),
              Piece("the trust cache", at.trustcache, trust), Piece("the kernel", at.kernel, kernel),
              Piece("the device tree", at.device_tree, tree),
              Piece("boot_args", at.boot_args, data.boot_args(at, len(tree), cpus, extra_args, from_drive and not machine.nvme.writes))]
    if ramdisk:
        pieces.append(Piece("the RAM disk", at.ramdisk, ramdisk))
    return pack(machine, at, pieces)


def main(name: str, folder: str, argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=f"Make payload.bin for the {name}.")
    ap.add_argument("--machine", type=Path, default=Path(f"build/work/{folder}/machine.json"),
                    help="from altra_machine.py, run on the machine (default: %(default)s)")
    ap.add_argument("--kernel", type=Path, default=Path(f"build/work/{folder}/kernel.img"),
                    help="with Malum's drivers in it, from core/kext/build_malum_kext.py (default: %(default)s)")
    ap.add_argument("--device-tree", type=Path, default=DEVICE_TREE)
    ap.add_argument("--ramdisk", type=Path, help="Apple's RAM disk, for a shell")
    ap.add_argument("--trustcache", type=Path, action="append", default=[],
                    help="of the RAM disk or of the system on the drive, as Apple gives it; can be repeated")
    ap.add_argument("--volume", default="", metavar="UUID", help="the APFS volume to start from (default: the first with the role System)")
    ap.add_argument("--usb-layout", type=Path, metavar="FILE",
                    help="USB, and the I210 if the machine's file has it, with apple_usb.json from build_malum_kext.py --apple-usb-coherent (default: no USB)")
    ap.add_argument("--cpus", type=int, help=f"default: all, but at most {data.MOST_CPUS}")
    ap.add_argument("--ram", type=int, metavar="GIB", help="default: the largest block of RAM, but at most 256")
    ap.add_argument("--extra-args", default="", help="more boot-args")
    ap.add_argument("--out", type=Path, default=Path(f"build/work/{folder}/payload.bin"))
    args = ap.parse_args(argv)
    if args.ramdisk and not args.trustcache:
        ap.error("--ramdisk needs its --trustcache")
    try:
        machine = data.Machine.from_json(args.machine.read_text())
        with tempfile.TemporaryDirectory() as work:
            payload = make_payload(name, machine, args.kernel.read_bytes(), args.device_tree.read_bytes(), Path(work),
                                   cpus=min(data.MOST_CPUS, len(machine.frames)) if args.cpus is None else args.cpus,
                                   ram_gib=min(256, machine.ram_bytes // data.GIB) if args.ram is None else args.ram,
                                   ramdisk=args.ramdisk.read_bytes() if args.ramdisk else b"",
                                   trusted=[p.read_bytes() for p in args.trustcache], volume=args.volume, extra_args=args.extra_args,
                                   msi_frame_va=int(json.loads(args.usb_layout.read_text())["msi_frame_va"], 0) if args.usb_layout else 0)
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(f"{Path(sys.argv[0]).name}: {error}") from None
    args.out.parent.mkdir(parents=True, exist_ok=True)
    new = args.out.with_name(args.out.name + ".new")
    new.write_bytes(payload)
    new.replace(args.out)
    print(f"{args.out}: {len(payload) / 2**20:.1f} MiB, SHA-256 {hashlib.sha256(payload).hexdigest()}")
    return 0
