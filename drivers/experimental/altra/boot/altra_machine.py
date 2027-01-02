#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Writes down what the packer has to know about an Ampere Altra machine. Run it on that machine, in Linux, as root:

    altra_machine.py --nvme 0000:01:00.0 --usb 0003:04:00.0 > machine.json

It only reads: the ACPI tables MADT (GIC, CPUs), SPCR (UART), MCFG (configuration space), IORT (SMMU) and DSDT (PCI interrupts),
/proc/iomem, sysfs, and the kernel's log for the timer's frequency and each CPU's redistributor, which no table has. ACPI 6.5;
Arm DEN0049 (IORT).
"""
from __future__ import annotations

import argparse
import re
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import altra_interrupts  # noqa: E402
from altra_boot_data import CARD_RAM, GICR_FRAME, Card, I210, LayoutError, Machine, Nvme, Sfp, Usb  # noqa: E402

TABLES = Path("/sys/firmware/acpi/tables")
DEVICES, IRQS = Path("/sys/bus/pci/devices"), Path("/sys/kernel/irq")
I210_ID = 0x1533_8086  # kId in i210_function_altra.hpp
BNXT_ID = 0x16D7_14E4  # kId in bnxt.hpp
BDF = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]")


class MachineError(ValueError):
    pass


def interrupt_controller(madt: bytes) -> tuple[int, int, int, set[int]]:
    """The distributor, the redistributors and their size, and the MPIDR of each CPU that is on"""
    gicd, ranges, cpus, at = [], [], set(), 44
    while at + 2 <= len(madt) and madt[at + 1] >= 2:
        if madt[at] == 0x0B and struct.unpack_from("<I", madt, at + 12)[0] & 1:
            cpus.add(struct.unpack_from("<Q", madt, at + 68)[0])
        elif madt[at] == 0x0C:
            gicd.append(struct.unpack_from("<Q", madt, at + 8)[0])
        elif madt[at] == 0x0E:
            ranges.append(struct.unpack_from("<QI", madt, at + 4))
        at += madt[at + 1]
    if len(gicd) != 1 or len(ranges) != 1 or not cpus:
        raise MachineError(f"the MADT has {len(gicd)} distributors, {len(ranges)} ranges of redistributors and {len(cpus)} CPUs; "
                           "only a machine with one processor is supported")
    return gicd[0], *ranges[0], cpus


def uart(spcr: bytes) -> int:
    if spcr[40] != 0:
        raise MachineError("the SPCR's UART is not in memory")
    return struct.unpack_from("<Q", spcr, 44)[0]


def config_spaces(mcfg: bytes) -> dict[int, int]:
    """By PCI segment"""
    entries = (struct.unpack_from("<QHB", mcfg, at) for at in range(44, len(mcfg) - 15, 16))
    return {segment: base for base, segment, first_bus in entries if first_bus == 0}


def smmus(iort: bytes) -> dict[int, int]:
    """The SMMUv3 that each PCI segment goes through"""
    count, at = struct.unpack_from("<II", iort, 36)
    nodes = {}
    for _ in range(count):
        nodes[at] = iort[at]
        at += struct.unpack_from("<H", iort, at + 1)[0]
    found = {}
    for at in (at for at, kind in nodes.items() if kind == 2):  # a root complex
        mappings, first = struct.unpack_from("<II", iort, at + 8)
        segment = struct.unpack_from("<I", iort, at + 28)[0]
        for i in range(mappings):
            to = struct.unpack_from("<I", iort, at + first + 20 * i + 12)[0]
            if nodes.get(to) == 4:  # an SMMUv3
                found[segment] = struct.unpack_from("<Q", iort, to + 16)[0]
    return found


def largest_ram(iomem: str) -> tuple[int, int]:
    blocks = [(int(last, 16) + 1 - int(first, 16), int(first, 16))
              for first, last in re.findall(r"(?m)^([0-9a-f]+)-([0-9a-f]+) : System RAM$", iomem)]
    size, start = max(blocks, default=(0, 0))
    if size <= 1:
        raise MachineError("/proc/iomem shows no RAM: run this as root")
    return start, size


def redistributors(log: str, gicr: int, gicr_bytes: int, cpus: set[int]) -> tuple[dict[int, int], int]:
    """The number of each CPU's redistributor by MPIDR, and the boot CPU's MPIDR. A processor with fewer cores has gaps."""
    frames, boot = {}, None
    for number, mpidr, address in re.findall(r"CPU(\d+): found redistributor ([0-9a-f]+) region \d+:0x([0-9a-f]+)", log):
        frame, rest = divmod(int(address, 16) - gicr, GICR_FRAME)
        if rest or not 0 <= frame < gicr_bytes // GICR_FRAME:
            raise MachineError(f"the redistributor of CPU {number} is not in the MADT's range")
        frames[int(mpidr, 16)] = frame
        if number == "0":
            boot = int(mpidr, 16)
    if boot is None or set(frames) != cpus:
        raise MachineError(f"the kernel's log has the redistributors of {len(frames)} CPUs, and the MADT {len(cpus)} CPUs: restart Linux "
                           "with all CPUs and run this again")
    return frames, boot


def timer_hz(log: str) -> int:
    found = re.search(r"arch_timer: cp15 timers? running at ([0-9.]+)MHz", log)
    if not found:
        raise MachineError("the kernel's log doesn't say how fast the timer runs: restart Linux and run this again")
    return round(float(found[1]) * 1e6)


def pci_id(device: Path) -> int:
    return int((device / "device").read_text(), 16) << 16 | int((device / "vendor").read_text(), 16)


def pci_function(bdf: str, kind: str, what: str, spaces: dict[int, int], through: dict[int, int], devices: Path,
                 behind_others: bool = False) -> tuple[int, int, str, int]:
    """Its segment's configuration space and SMMU, and its root port with that one's ID. kind: how its class starts"""
    device = devices / bdf
    if not BDF.fullmatch(bdf) or not device.is_dir():
        raise MachineError(f"there is no PCI device {bdf}; `lspci -D` lists them")
    if not (device / "class").read_text().startswith(kind):
        raise MachineError(f"{bdf} is not {what}")
    above = [part for part in device.resolve().parts[:-1] if BDF.fullmatch(part)]
    if not above or (len(above) != 1 and not behind_others):
        raise MachineError(f"{bdf} has {len(above)} PCI bridges above it; the driver only knows a device directly at a root port")
    segment, port = int(bdf[:4], 16), devices / above[0]
    if segment not in spaces or segment not in through:
        raise MachineError(f"ACPI has no configuration space or no SMMUv3 for PCI segment {segment}")
    return spaces[segment], through[segment], above[0], pci_id(port)


def nvme_drive(bdf: str, spaces: dict[int, int], through: dict[int, int], devices: Path = DEVICES, writes: str = "") -> Nvme:
    ecam, smmu, port, port_id = pci_function(bdf, "0x010802", "an NVMe drive", spaces, through, devices)
    if writes:
        serials = [f.read_text().strip() for f in (devices / bdf).glob("nvme/nvme*/serial")]
        if serials != [writes]:
            raise MachineError(f"{bdf} doesn't have the serial number {writes}; `lsblk -d -o NAME,SERIAL,MODEL` lists them")
    return Nvme(ecam, smmu, port, bdf, port_id, writes)


def usb_controller(bdf: str, spaces: dict[int, int], through: dict[int, int], devices: Path = DEVICES, irqs: Path = IRQS) -> Usb:
    ecam, smmu, port, port_id = pci_function(bdf, "0x0c0330", "an xHCI controller", spaces, through, devices)
    device = devices / bdf
    irq = irqs / (device / "irq").read_text().strip()
    if not irq.is_dir() or not (irq / "chip_name").read_text().startswith("GIC"):
        raise MachineError(f"Linux doesn't say which interrupt of the GIC {bdf} has")
    return Usb(ecam, smmu, port, bdf, port_id, pci_id(device), int((device / "resource").read_text().split()[0], 16),
               int((irq / "hwirq").read_text()))


def unused_interrupt(segment: int, dsdt: bytes, devices: Path, irqs: Path) -> int:
    pins = []
    for device in devices.glob(f"{segment:04x}:*"):
        pin = altra_interrupts.interrupt_pin((device / "config").read_bytes()[:64])
        if pin is not None:
            way = [int(part[8:10], 16) for part in device.resolve().parts if BDF.fullmatch(part)]
            pins.append(altra_interrupts.root_pin(pin, way))
    taken = {int((irq / "hwirq").read_text()) for irq in irqs.iterdir()
             if (irq / "hwirq").is_file() and (irq / "hwirq").read_text().strip() and (irq / "chip_name").read_text().startswith("GIC")}
    return altra_interrupts.spare(altra_interrupts.routes(dsdt, segment), pins, taken)


def network_port(bdf: str, spaces: dict[int, int], through: dict[int, int], log: str, dsdt: bytes, devices: Path = DEVICES,
                 irqs: Path = IRQS) -> I210:
    ecam, smmu, port, port_id = pci_function(bdf, "0x020000", "a network port", spaces, through, devices)
    if pci_id(devices / bdf) != I210_ID:
        raise MachineError(f"{bdf} is not an Intel I210 (8086:1533)")
    return I210(ecam, smmu, port, bdf, port_id, altra_interrupts.firmware_bar(log, bdf),
                unused_interrupt(int(bdf[:4], 16), dsdt, devices, irqs))


def sfp_ports(bdfs: list[str], spaces: dict[int, int], through: dict[int, int], log: str, devices: Path = DEVICES) -> Sfp:
    above = [pci_function(bdf, "0x020000", "a network port", spaces, through, devices) for bdf in bdfs]
    for bdf in bdfs:
        if pci_id(devices / bdf) != BNXT_ID:
            raise MachineError(f"{bdf} is not a Broadcom BCM57414 (14e4:16d7)")
    regs, bells = (tuple(altra_interrupts.firmware_bar(log, bdf, number) for bdf in bdfs) for number in (0, 2))
    return Sfp(*above[0], tuple(bdfs), regs, bells)


def card_ram(iomem: str) -> tuple[int, int]:
    """From the middle of the largest block below 4 GiB: UEFI takes its own memory from the ends."""
    size, start = max(((int(last, 16) + 1 - int(first, 16), int(first, 16))
                       for first, last in re.findall(r"(?m)^([0-9a-f]+)-([0-9a-f]+) : System RAM$", iomem) if int(last, 16) < 1 << 32), default=(0, 0))
    at = start + (size - CARD_RAM) // 2 & ~((4 << 20) - 1)
    if at < start:
        raise MachineError(f"no {CARD_RAM >> 20} MiB of RAM below 4 GiB for the graphics card")
    return at, CARD_RAM


def graphics_card(bdf: str, spaces: dict[int, int], through: dict[int, int], log: str, iomem: str, devices: Path = DEVICES) -> Card:
    # Many cards have a PCI Express switch of their own, so there may be more bridges.
    ecam, smmu, port, port_id = pci_function(bdf, "0x03", "a graphics card", spaces, through, devices, behind_others=True)
    bridges = [part for part in (devices / bdf).resolve().parts[:-1] if BDF.fullmatch(part)][1:]
    ranges = altra_interrupts.firmware_ranges(log, bdf)
    return Card(ecam, smmu, port, port_id, bdf, pci_id(devices / bdf), tuple(ranges.get(number, (0, 0)) for number in range(6)),
                ranges.get(8, (0, 0)), card_ram(iomem), tuple(bridges))


def kernel_log() -> str:
    return subprocess.run(["journalctl", "-k", "-b", "0", "--no-pager"], capture_output=True, text=True, check=True).stdout


def main() -> int:
    ap = argparse.ArgumentParser(description="Describe this Ampere Altra machine for the packer.")
    ap.add_argument("--nvme", metavar="ADDRESS", help="the PCI address of the drive with macOS, as `lspci -D` shows it")
    ap.add_argument("--allow-writes", metavar="SERIAL", default="",
                    help="let macOS change what is on that drive, which must have this serial number (default: write-protected)")
    ap.add_argument("--usb", metavar="ADDRESS", help="the PCI address of the USB controller for macOS")
    ap.add_argument("--i210", metavar="ADDRESS", help="the PCI address of the Intel I210 network port for macOS; needs --usb")
    ap.add_argument("--sfp", metavar="ADDRESS[,ADDRESS]", help="the PCI addresses of one or both SFP28 ports of a Broadcom BCM57414 for macOS")
    ap.add_argument("--card", metavar="ADDRESS", help="the PCI address of a graphics card for an add-on in the kernel that has its driver")
    args = ap.parse_args()
    if args.allow_writes and not args.nvme:
        ap.error("--allow-writes needs --nvme")
    if args.i210 and not args.usb:
        ap.error("--i210 needs --usb")
    try:
        gicd, gicr, gicr_bytes, cpus = interrupt_controller((TABLES / "APIC").read_bytes())
        log = kernel_log()
        frames, boot = redistributors(log, gicr, gicr_bytes, cpus)
        iomem = Path("/proc/iomem").read_text()
        ram, ram_bytes = largest_ram(iomem)
        nvme = usb = i210 = sfp = card = None
        if args.nvme or args.usb or args.sfp or args.card:
            spaces, through = config_spaces((TABLES / "MCFG").read_bytes()), smmus((TABLES / "IORT").read_bytes())
            nvme = nvme_drive(args.nvme, spaces, through, writes=args.allow_writes) if args.nvme else None
            usb = usb_controller(args.usb, spaces, through) if args.usb else None
            i210 = network_port(args.i210, spaces, through, log, (TABLES / "DSDT").read_bytes()) if args.i210 else None
            sfp = sfp_ports(args.sfp.split(","), spaces, through, log) if args.sfp else None
            card = graphics_card(args.card, spaces, through, log, iomem) if args.card else None
        machine = Machine(uart=uart((TABLES / "SPCR").read_bytes()), gicd=gicd, gicr=gicr, gicr_bytes=gicr_bytes, boot_mpidr=boot,
                          boot_frame=frames[boot], frames=tuple(sorted(frames.values())), timer_hz=timer_hz(log), ram=ram,
                          ram_bytes=ram_bytes, nvme=nvme, usb=usb, i210=i210, sfp=sfp, card=card)
    except (OSError, subprocess.CalledProcessError, MachineError, LayoutError, altra_interrupts.RouteError) as error:
        sys.exit(f"altra_machine.py: {error}")
    sys.stdout.write(machine.to_json())
    return 0


if __name__ == "__main__":
    sys.exit(main())
