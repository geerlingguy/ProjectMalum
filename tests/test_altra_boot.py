# SPDX-License-Identifier: MIT
"""drivers/experimental/altra/ and boards/experimental/thelio-astra/: the machine's description, the payload, and the UEFI loader and EL2
stub in QEMU with altra_el1_check.c in the kernel's place. The test of the whole device tree needs Apple's file and skips without it."""
from __future__ import annotations

import dataclasses
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CHIP = ROOT / "drivers/experimental/altra"
BOARD = ROOT / "boards/experimental/thelio-astra"
sys.path.insert(0, str(CHIP / "boot"))
import altra_boot_data as data  # noqa: E402
import altra_cpus  # noqa: E402
import altra_interrupts as interrupts  # noqa: E402
import altra_kernel  # noqa: E402
import altra_machine as machine  # noqa: E402
import altra_pack as pack  # noqa: E402
import altra_psets  # noqa: E402
import altra_tickets  # noqa: E402
from appledt import DeviceTree  # noqa: E402

GCC, QEMU = shutil.which("aarch64-linux-gnu-gcc"), shutil.which("qemu-system-aarch64")
UEFI = next((p for p in map(Path, ("/usr/share/qemu-efi-aarch64/QEMU_EFI.fd", "/usr/share/edk2/aarch64/QEMU_EFI.fd")) if p.is_file()), None)
DRIVE = data.Nvme(ecam=0x3FFF_F000_0000, smmu=0x3FFF_E000_0000, root_port="0000:00:01.0", drive="0000:01:00.0", root_port_id=0xE101_1DEF)
USB = data.Usb(ecam=0x27FF_F000_0000, smmu=0x27FF_E000_0000, root_port="0003:00:03.0", controller="0003:04:00.0", root_port_id=0xE101_1DEF,
               controller_id=0x3042_1B21, bar=0x1130_0000, intid=148)
I210 = data.I210(ecam=USB.ecam, smmu=USB.smmu, root_port="0003:00:04.0", port="0003:05:00.0", root_port_id=0xE101_1DEF,
                 bar=0x1120_0000, intid=149)
SFP = data.Sfp(ecam=0x23FF_F000_0000, smmu=0x23FF_E000_0000, root_port="0002:00:03.0", root_port_id=0xE103_1DEF,
               ports=("0002:03:00.0", "0002:03:00.1"), regs=(0x2000_0021_0000, 0x2000_0020_0000), bells=(0x2000_0010_0000, 0x2000_0000_0000))
CARD = data.Card(ecam=0x2BFF_F000_0000, smmu=0x2BFF_E000_0000, root_port="0004:00:01.0", root_port_id=0xE101_1DEF, card="0004:03:00.0",
                 card_id=0x7550_1002, bars=((0x2800_0000_0000, 1 << 34), (0, 0), (0x2804_0000_0000, 1 << 28), (0, 0), (0, 0), (0x2000_0000, 1 << 19)),
                 rom=(0x2008_0000, 1 << 17), ram=(0xA480_0000, 768 << 20), bridges=("0004:01:00.0", "0004:02:00.0"))
WRITABLE = dataclasses.replace(DRIVE, writes="AB12")
# The Thelio Astra with 128 cores, as altra_machine.py describes it
ASTRA = data.Machine(uart=0x1000_0260_0000, gicd=0x1001_0000_0000, gicr=0x1001_0014_0000, gicr_bytes=0x100_0000, boot_mpidr=0x12_0000,
                     boot_frame=36, frames=tuple(range(128)), timer_hz=25_000_000, ram=0x801_0000_0000, ram_bytes=508 << 30, nvme=DRIVE)
VIRT = data.Machine(uart=0x0900_0000, gicd=0x0800_0000, gicr=0x080A_0000, gicr_bytes=0xF6_0000, boot_mpidr=0, boot_frame=0,
                    frames=(0, 1, 2, 3), timer_hz=62_500_000, ram=0x6000_0000, ram_bytes=1 << 30)


def table(size: int, *fields: tuple[int, str, tuple[int, ...]]) -> bytes:
    out = bytearray(size)
    for at, form, values in fields:
        struct.pack_into("<" + form, out, at, *values)
    return bytes(out)


def aml_package(op: bytes, content: bytes) -> bytes:
    length = len(content) + 2  # a PkgLength of two bytes
    return op + bytes([0x40 | length & 0xF, length >> 4]) + content


def aml_bridge(segment: int, intids: tuple[bytes, ...]) -> bytes:
    """A host bridge whose root port 4 has these interrupts"""
    entries = b"".join(aml_package(b"\x12", b"\x04\x0c\xff\xff\x04\0" + (bytes([pin]) if pin < 2 else bytes([0x0A, pin])) + b"\0" + intid)
                       for pin, intid in enumerate(intids))
    return aml_package(b"\x5b\x82", b"PCI0\x08_SEG\x0a" + bytes([segment]) + b"\x08_PRT" + aml_package(b"\x12", b"\x04" + entries))


DSDT = bytes(36) + aml_package(b"\x5b\x82", b"SB00" + aml_bridge(2, (b"\x0a\x21",)) + aml_bridge(
    3, (b"\x0a\x94", b"\x0b\x95\0", b"\x0c\x96\0\0\0", b"\x0b\xe8\x03")))


class Description(unittest.TestCase):
    def test_file(self) -> None:
        for one in (ASTRA, VIRT, dataclasses.replace(ASTRA, nvme=WRITABLE), dataclasses.replace(ASTRA, usb=USB),
                    dataclasses.replace(ASTRA, usb=USB, i210=I210), dataclasses.replace(ASTRA, sfp=SFP)):
            self.assertEqual(data.Machine.from_json(one.to_json()), one)
        for wrong in ("", "[]", "{}", ASTRA.to_json().replace('"uart"', '"wart"'), ASTRA.to_json().replace('"ecam"', '"x"')):
            with self.subTest(wrong[:20]), self.assertRaisesRegex(data.LayoutError, "altra_machine.py"):
                data.Machine.from_json(wrong)

    def test_what_a_machine_cannot_have(self) -> None:
        for change, why in (({"frames": ()}, "damaged"), ({"frames": (0, 1)}, "damaged"), ({"frames": (36, 36)}, "damaged"),
                            ({"frames": (36, 128)}, "first 128"), ({"gicr_bytes": 36 * 0x2_0000}, "first 128"),
                            ({"ram": 0x801_0010_0000}, "32 MiB"), ({"uart": 0x900_0000}, "one window")):
            with self.subTest(change), self.assertRaisesRegex(data.LayoutError, why):
                dataclasses.replace(ASTRA, **change)

    def test_cpus(self) -> None:
        self.assertEqual(ASTRA.cpus(1), (36,))
        self.assertEqual(ASTRA.cpus(32), tuple(range(36, 68)))
        gaps = dataclasses.replace(ASTRA, frames=(2, 3, 36, 40))
        self.assertEqual(gaps.cpus(4), (36, 40, 2, 3))
        self.assertEqual(ASTRA.cpus(64), tuple(range(36, 100)))
        self.assertEqual(ASTRA.cpus(128), (*range(36, 128), *range(36)))
        for one, count in ((ASTRA, 0), (ASTRA, 129), (gaps, 5)):
            with self.assertRaisesRegex(data.LayoutError, "possible"):
                one.cpus(count)

    def test_acpi(self) -> None:
        def cpu(mpidr: int, flags: int) -> bytes:
            return table(80, (0, "BB", (0x0B, 80)), (12, "I", (flags,)), (68, "Q", (mpidr,)))

        gicd = table(24, (0, "BB", (0x0C, 24)), (8, "Q", (0x1000,)))
        gicr = table(16, (0, "BB", (0x0E, 16)), (4, "QI", (0x2000, 0x4_0000)))
        self.assertEqual(machine.interrupt_controller(bytes(44) + cpu(0x100, 1) + cpu(0x200, 0) + gicd + gicr), (0x1000, 0x2000, 0x4_0000, {0x100}))
        with self.assertRaisesRegex(machine.MachineError, "one processor"):  # two sockets
            machine.interrupt_controller(bytes(44) + cpu(0x100, 1) + gicd + gicr + gicr)
        self.assertEqual(machine.config_spaces(bytes(44) + struct.pack("<QHBB4x", 0x5000, 3, 0, 255)), {3: 0x5000})
        self.assertEqual(machine.uart(table(80, (44, "Q", (0x9000,)))), 0x9000)
        with self.assertRaisesRegex(machine.MachineError, "not in memory"):
            machine.uart(table(80, (40, "B", (1,))))
        smmu = table(68, (0, "BH", (4, 68)), (16, "Q", (0x7000,)))
        root = table(56, (0, "BH", (2, 56)), (8, "II", (1, 36)), (28, "I", (5,)), (36 + 12, "I", (48,)))
        self.assertEqual(machine.smmus(table(48, (36, "II", (2, 48))) + smmu + root), {5: 0x7000})

    def test_kernel_log(self) -> None:
        line = "GICv3: CPU{}: found redistributor {:x} region 0:0x{:016x}\n".format
        log = line(0, 0x12_0000, 36 * 0x2_0000) + line(1, 0x100, 0) + "arch_timer: cp15 timer(s) running at 25.00MHz (phys).\n"
        self.assertEqual(machine.redistributors(log, 0, 0x100_0000, {0x12_0000, 0x100}), ({0x12_0000: 36, 0x100: 0}, 0x12_0000))
        for cpus, bytes_, why in (({0x12_0000}, 0x100_0000, "all CPUs"), ({0x12_0000, 0x100}, 0x2_0000, "not in the MADT")):
            with self.assertRaisesRegex(machine.MachineError, why):
                machine.redistributors(log, 0, bytes_, cpus)
        self.assertEqual(machine.timer_hz(log.replace("timer(s)", "timers")), 25_000_000)
        self.assertEqual(machine.timer_hz(log.replace("timer(s)", "timer")), 25_000_000)
        with self.assertRaisesRegex(machine.MachineError, "how fast"):
            machine.timer_hz("")

    def test_ram(self) -> None:
        text = "88300000-8fffffff : System RAM\n  89000000-89ffffff : System RAM\n80100000000-87fffffffff : System RAM\n"
        self.assertEqual(machine.largest_ram(text), (0x801_0000_0000, 508 << 30))
        with self.assertRaisesRegex(machine.MachineError, "root"):
            machine.largest_ram("00000000-00000000 : System RAM\n")

    def test_drive(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            devices, port = Path(folder) / "devices", Path(folder) / "pci0000:00" / DRIVE.root_port
            drive = port / DRIVE.drive
            drive.mkdir(parents=True)
            devices.mkdir()
            for at, values in ((port, {"vendor": "0x1def", "device": "0xe101", "class": "0x060400"}), (drive, {"class": "0x010802"})):
                (devices / at.name).symlink_to(at)
                for name, value in values.items():
                    (at / name).write_text(value + "\n")
            spaces, through = {0: DRIVE.ecam}, {0: DRIVE.smmu}
            self.assertEqual(machine.nvme_drive(DRIVE.drive, spaces, through, devices), DRIVE)
            for bdf, known, why in ((DRIVE.root_port, spaces, "not an NVMe"), ("0000:09:00.0", spaces, "no PCI device"), (DRIVE.drive, {}, "ACPI")):
                with self.assertRaisesRegex(machine.MachineError, why):
                    machine.nvme_drive(bdf, known, through, devices)
            with self.assertRaisesRegex(machine.MachineError, "serial number"):  # Linux has no driver on it
                machine.nvme_drive(DRIVE.drive, spaces, through, devices, "AB12")
            (drive / "nvme/nvme3").mkdir(parents=True)
            (drive / "nvme/nvme3/serial").write_text("AB12                \n")
            self.assertEqual(machine.nvme_drive(DRIVE.drive, spaces, through, devices, "AB12"), WRITABLE)
            self.assertEqual(machine.nvme_drive(DRIVE.drive, spaces, through, devices), DRIVE)
            with self.assertRaisesRegex(machine.MachineError, "serial number"):
                machine.nvme_drive(DRIVE.drive, spaces, through, devices, "AB1")

    def test_usb_controller(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            devices, irqs, port = Path(folder) / "devices", Path(folder) / "irq", Path(folder) / "pci0003:00" / USB.root_port
            controller = port / USB.controller
            controller.mkdir(parents=True)
            devices.mkdir()
            (irqs / "77").mkdir(parents=True)
            for at, values in ((port, {"vendor": "0x1def", "device": "0xe101", "class": "0x060400"}),
                               (controller, {"vendor": "0x1b21", "device": "0x3042", "class": "0x0c0330", "irq": "77",
                                             "resource": "0x0000000011300000 0x0000000011307fff 0x0000000000140204"}),
                               (irqs / "77", {"hwirq": "148", "chip_name": "GICv3"})):
                if at.parent != irqs:
                    (devices / at.name).symlink_to(at)
                for name, value in values.items():
                    (at / name).write_text(value + "\n")
            spaces, through = {3: USB.ecam}, {3: USB.smmu}
            self.assertEqual(machine.usb_controller(USB.controller, spaces, through, devices, irqs), USB)
            with self.assertRaisesRegex(machine.MachineError, "not an NVMe"):
                machine.nvme_drive(USB.controller, spaces, through, devices)
            (irqs / "77/chip_name").write_text("ITS-PCI-MSI\n")
            with self.assertRaisesRegex(machine.MachineError, "which interrupt"):
                machine.usb_controller(USB.controller, spaces, through, devices, irqs)
        for change in ({"bar": 0x1130_8000}, {"bar": 1 << 32}, {"bar": 0}, {"intid": 31}, {"intid": 1020}):
            with self.subTest(change), self.assertRaises(data.LayoutError):
                dataclasses.replace(USB, **change)

    def test_network_port(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            devices, irqs, root = Path(folder) / "devices", Path(folder) / "irq", Path(folder) / "pci0003:00"
            devices.mkdir()
            for irq, hwirq, chip in (("1", "", "x"), ("2", "150", "GICv3"), ("3", "149", "ITS-PCI-MSI")):
                (irqs / irq).mkdir(parents=True)
                (irqs / irq / "hwirq").write_text(hwirq + "\n")
                (irqs / irq / "chip_name").write_text(chip + "\n")
            port = root / I210.root_port / I210.port
            port.mkdir(parents=True)
            for at, kind, ids, pin in ((port.parent, "0x060400", ("0x1def", "0xe101"), 0), (port, "0x020000", ("0x8086", "0x1533"), 1)):
                (devices / at.name).symlink_to(at)
                for name, value in (("class", kind), ("vendor", ids[0]), ("device", ids[1])):
                    (at / name).write_text(value + "\n")
                (at / "config").write_bytes(bytes(0x3D) + bytes([pin]) + bytes(0xC2))
            log = "pci 0003:05:00.0: BAR 0 [mem 0x11200000-0x1127ffff]\npci 0003:05:00.0: BAR 0 [mem 0x11400000-0x1147ffff]: assigned\n"
            args = {3: USB.ecam}, {3: USB.smmu}
            self.assertEqual(machine.network_port(I210.port, *args, log, DSDT, devices, irqs), I210)
            with self.assertRaisesRegex(interrupts.RouteError, "where UEFI"):
                machine.network_port(I210.port, *args, log.split("\n")[1], DSDT, devices, irqs)
            (port / "device").write_text("0x1539\n")
            with self.assertRaisesRegex(machine.MachineError, "not an Intel I210"):
                machine.network_port(I210.port, *args, log, DSDT, devices, irqs)
        both = dataclasses.replace(ASTRA, usb=USB)
        for change, why in (({"bar": 0x1110_0000}, "next to"), ({"intid": 148}, "same interrupt"), ({"bar": 0}, "1 MiB"), ({"intid": 7}, "interrupt")):
            with self.subTest(change), self.assertRaisesRegex(data.LayoutError, why):
                dataclasses.replace(both, i210=dataclasses.replace(I210, **change))
        with self.assertRaisesRegex(data.LayoutError, "USB controller"):
            dataclasses.replace(ASTRA, i210=I210)

    def test_sfp_ports(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            devices, port = Path(folder) / "devices", Path(folder) / "pci0002:00" / SFP.root_port
            devices.mkdir()
            for at, kind, ids in ((port, "0x060400", ("0x1def", "0xe103")), *((port / one, "0x020000", ("0x14e4", "0x16d7")) for one in SFP.ports)):
                at.mkdir(parents=True)
                (devices / at.name).symlink_to(at)
                for name, value in (("class", kind), ("vendor", ids[0]), ("device", ids[1])):
                    (at / name).write_text(value + "\n")
            log = "".join(f"pci {one}: BAR {number} [mem {bar:#x}-{bar + 0xFFFF:#x} 64bit pref]\n"
                          for number, bars in ((0, SFP.regs), (2, SFP.bells)) for one, bar in zip(SFP.ports, bars, strict=True))
            args = {2: SFP.ecam}, {2: SFP.smmu}
            self.assertEqual(machine.sfp_ports(list(SFP.ports), *args, log, devices), SFP)
            self.assertEqual(machine.sfp_ports(list(SFP.ports), *args, re.sub(r"BAR (\d)", lambda m: f"reg {16 + 4 * int(m[1]):#x}:", log), devices), SFP)
            with self.assertRaisesRegex(data.LayoutError, "different"):
                machine.sfp_ports([SFP.ports[0]] * 2, *args, log, devices)
            (port / SFP.ports[1] / "device").write_text("0x16d6\n")
            with self.assertRaisesRegex(machine.MachineError, "not a Broadcom"):
                machine.sfp_ports(list(SFP.ports), *args, log, devices)
            self.assertEqual(machine.sfp_ports([SFP.ports[0]], *args, log, devices).regs, SFP.regs[:1])
        for change in ({"ports": ()}, {"regs": SFP.regs[:1]}, {"bells": (0, 0x1000)}, {"ports": ("0002:03:00.0", "0002:04:00.0")}):
            with self.subTest(change), self.assertRaises(data.LayoutError):
                dataclasses.replace(SFP, **change)

    def test_graphics_card(self) -> None:
        iomem = "90000000-91ffffff : System RAM\n92000000-f6ffffff : System RAM\n  92000000-93ffffff : Kernel code\n80100000000-87fffffffff : System RAM\n"
        with tempfile.TemporaryDirectory() as folder:
            devices, port = Path(folder) / "devices", Path(folder) / "pci0004:00" / CARD.root_port
            devices.mkdir()
            inner = port / "0004:01:00.0" / "0004:02:00.0"  # the card's own switch
            for at, kind, ids in ((port, "0x060400", ("0x1def", "0xe101")), (inner.parent, "0x060400", ("0x1002", "0x1478")),
                                  (inner, "0x060400", ("0x1002", "0x1479")), (inner / CARD.card, "0x030000", ("0x1002", "0x7550"))):
                at.mkdir(parents=True)
                (devices / at.name).symlink_to(at)
                for name, value in (("class", kind), ("vendor", ids[0]), ("device", ids[1])):
                    (at / name).write_text(value + "\n")
            new = "".join(f"pci {CARD.card}: {'ROM' if number == 8 else f'BAR {number}'} [mem {at:#x}-{at + size - 1:#x}{' 64bit pref' if number < 5 else ''}]\n"
                          for number, (at, size) in enumerate((*CARD.bars, (0, 0), (0, 0), CARD.rom)) if size)
            new += (f"pci {CARD.card}: BAR 4 [io  0x1000-0x10ff]\npci 0004:03:00.1: BAR 1 [mem 0x20100000-0x20103fff]\n"
                    f"amdgpu {CARD.card}: BAR 0 [mem 0x280000000000-0x2807ffffffff 64bit pref]: assigned\n")  # resized later
            old = re.sub(r"(BAR (\d)|ROM) \[", lambda m: f"reg {0x10 + 4 * int(m[2] or 8):#x}: [", new)
            args = {4: CARD.ecam}, {4: CARD.smmu}
            for log in (new, old):
                found = machine.graphics_card(CARD.card, *args, log, iomem, devices)
                self.assertEqual(dataclasses.replace(found, ram=CARD.ram), CARD)
                self.assertEqual(found.ram, (0x92000000 + (0x65000000 - (768 << 20)) // 2 & ~0x3FFFFF, 768 << 20))
            with self.assertRaisesRegex(data.LayoutError, "no usable addresses"):
                machine.graphics_card(CARD.card, *args, "", iomem, devices)
            with self.assertRaisesRegex(machine.MachineError, "below 4 GiB"):
                machine.graphics_card(CARD.card, *args, new, "80100000000-87fffffffff : System RAM\n", devices)
            with self.assertRaisesRegex(machine.MachineError, "not a graphics card"):
                machine.graphics_card("0004:02:00.0", *args, new, iomem, devices)
        described = dataclasses.replace(ASTRA, card=CARD)
        self.assertEqual(data.Machine.from_json(described.to_json()), described)
        for change in ({"bars": CARD.bars[:5]}, {"bars": ((0x1000, 0x2000), *CARD.bars[1:])}, {"ram": (0xA480_0000, 2 << 30)}, {"ram": (0xA480_0000, 0)}, {"bridges": ("0004:01:00.0",) * 5}):
            with self.subTest(change), self.assertRaises(data.LayoutError):
                dataclasses.replace(CARD, **change)

    def test_interrupt_routes(self) -> None:
        found = interrupts.routes(DSDT, 3)
        self.assertEqual(found, {(4, 0): 148, (4, 1): 149, (4, 2): 150, (4, 3): 1000})
        for segment, wrong, why in ((5, DSDT, "no interrupts"), (3, DSDT.replace(b"\x0a\x94", b"\x5c\x94"), "plain number")):
            with self.subTest(why), self.assertRaisesRegex(interrupts.RouteError, why):
                interrupts.routes(wrong, segment)
        self.assertEqual(interrupts.root_pin(0, [4, 0]), (4, 0))
        self.assertEqual(interrupts.root_pin(3, [4, 0, 2]), (4, 1))
        self.assertEqual(interrupts.spare(found, [(4, 0), (9, 0)], {149}), 150)
        with self.assertRaisesRegex(interrupts.RouteError, "in use"):
            interrupts.spare(found, [(4, 0)], {149, 150, 1000})

    def test_serial_number(self) -> None:
        for wrong in (" AB", "AB ", "A" * 21, "A\0B", "\u00e4"):
            with self.subTest(wrong), self.assertRaisesRegex(data.LayoutError, "serial number"):
                dataclasses.replace(DRIVE, writes=wrong)
        for right in ("A", "A" * 20, "AB 12"):
            self.assertEqual(dataclasses.replace(DRIVE, writes=right).writes, right)


class Payload(unittest.TestCase):
    def test_layout(self) -> None:
        at = data.Layout.of(ASTRA, 256, 358 << 20)
        self.assertEqual((at.phys_base - data.VIRT_BASE) % (32 << 20), 0, "XNU maps itself with blocks of 32 MiB")
        self.assertEqual(at.kernel - at.phys_base, data.KERNEL_BASE_VA - data.VIRT_BASE)
        self.assertTrue(at.rtc < at.el2 < at.trustcache < at.kernel < at.device_tree < at.boot_args < at.ramdisk < at.free < at.end)
        self.assertLessEqual(at.kernel + pack.KERNEL_BYTES, at.device_tree)
        whole = data.Layout.of(ASTRA, 508)
        self.assertLessEqual(whole.end, ASTRA.ram + ASTRA.ram_bytes)
        self.assertEqual(whole.end % 0x4000, 0)
        for gib in (7, 509):
            with self.assertRaisesRegex(data.LayoutError, "possible"):
                data.Layout.of(ASTRA, gib)

    def test_boot_args(self) -> None:
        at = data.Layout.of(ASTRA, 64)
        args = data.boot_args(at, 1234, 32, "malum=1")
        self.assertEqual(struct.unpack_from("<QQQQ", args, 8), (data.VIRT_BASE, at.phys_base, 64 << 30, at.free))
        self.assertEqual(struct.unpack_from("<QI", args, 0x60), (data.VIRT_BASE + at.device_tree - at.phys_base, 1234))
        line = args[0x6C:args.index(b"\0", 0x6C)].decode()
        self.assertTrue(line.endswith(" cpus=32 malum=1"), line)
        self.assertIn(" malum_nvme_dc_ivac=0 ", line)
        self.assertIn(b" rd=disk1s1 -s\0", data.boot_args(data.Layout.of(ASTRA, 64, 1), 0, 1))
        self.assertIn(b" cpus=1 -s\0", data.boot_args(at, 0, 1, shell=True))
        with self.assertRaisesRegex(data.LayoutError, "room for 1023"):
            data.boot_args(at, 0, 1, "x" * 1024)

    def test_volume(self) -> None:
        self.assertIn(b"<key>Role</key><array><string>System</string></array>", data.start_from())
        self.assertIn(b"<key>UUID</key><string>0A1B2C3D-0000-4000-8000-000000000001</string>",
                      data.start_from("0a1b2c3d-0000-4000-8000-000000000001"))
        with self.assertRaisesRegex(data.LayoutError, "not the UUID"):
            data.start_from("disk4s1")

    def test_trustcache(self) -> None:
        first = struct.pack("<I16sI", 1, b"u" * 16, 2) + b"b" * 20 + b"\2\0" + b"c" * 20 + b"\2\0"
        second = struct.pack("<I16sI", 2, b"v" * 16, 2) + b"a" * 20 + b"\2\0\7\0" + b"b" * 20 + b"\2\0\7\0"
        header, spares = (CHIP.parents[2] / "core/kext/addon_slot.h").read_text(), b"".join(code + rest for code, rest in pack.SPARES.items())
        prefix = re.search(r'ADDON_TRUST_PREFIX "(.{16})"', header)[1].encode()
        self.assertEqual(spares, b"".join(prefix + struct.pack(">I", i) + b"\2\0\0\0" for i in range(int(re.search(r"ADDON_TRUST_SPARES (\d+)u", header)[1]))))
        self.assertEqual(pack.trustcache([]), struct.pack("<III16xI", 1, 8, 2, 32) + spares)
        self.assertEqual(pack.trustcache([second]), struct.pack("<III16sI", 1, 8, 2, b"v" * 16, 34) + spares + second[24:])
        self.assertEqual(pack.trustcache([first, second]), struct.pack("<III16sI", 1, 8, 2, b"u" * 16, 35) + spares
                         + b"".join(letter * 20 + b"\2\0\0\0" for letter in (b"a", b"b", b"c")))
        for wrong in (b"", first[:-1], b"\3" + first[1:]):
            with self.assertRaisesRegex(pack.PackError, "not a trust cache"):
                pack.trustcache([wrong])

    def test_header(self) -> None:
        text = (CHIP / "boot/altra_payload.h").read_text()
        self.assertEqual(int(re.search(r"PAYLOAD_MAGIC (0x\w+)ULL", text)[1], 0), pack.MAGIC)
        self.assertEqual(int(re.search(r"PAYLOAD_VERSION (\d+)u", text)[1]), pack.VERSION)
        self.assertEqual(int(re.search(r"PAYLOAD_MOST_PIECES (\d+)u", text)[1]), pack.MOST_PIECES)
        self.assertIn(f"sizeof(struct payload) == {pack.HEADER.size + pack.MOST_PIECES * pack.PIECE.size}u", text)
        at = data.Layout.of(ASTRA, 8)
        payload = pack.pack(ASTRA, at, [pack.Piece("a", at.el2, b"stub"), pack.Piece("b", at.kernel, b"kernel")])
        fields = pack.HEADER.unpack_from(payload)
        self.assertEqual(fields, (pack.MAGIC, 3, 2, at.start, at.end - at.start, at.free + 0x40_0000 - at.start, at.el2, at.rtc, ASTRA.uart,
                                  ASTRA.gicd, ASTRA.gicr, ASTRA.gicr_bytes, 36, 0x12_0000, 25_000_000, 0, 0))
        with_card = pack.pack(dataclasses.replace(ASTRA, card=CARD), at, [pack.Piece("a", at.el2, b"stub")])
        self.assertEqual(pack.HEADER.unpack_from(with_card)[-2:], CARD.ram)
        start, to, size = pack.PIECE.unpack_from(payload, pack.HEADER.size + pack.PIECE.size)
        self.assertEqual((to, payload[start:start + size]), (at.kernel, b"kernel"))

    def test_pieces_that_do_not_fit(self) -> None:
        at = data.Layout.of(ASTRA, 8)
        for pieces in ([], [pack.Piece("a", at.el2, b"xx"), pack.Piece("b", at.el2 + 1, b"x")], [pack.Piece("a", at.start - 1, b"x")],
                       [pack.Piece("a", at.free, b"x")], [pack.Piece("a", at.el2 + i, b"x") for i in range(9)]):
            with self.subTest(len(pieces)), self.assertRaises(pack.PackError):
                pack.pack(ASTRA, at, pieces)

    def test_a_card_with_the_kernels_ram(self) -> None:
        at = data.Layout(VIRT.ram, 0x3000_0000)
        for ram, fits in (((0x5000_0000, 1 << 28), True), ((at.end & ~0x3F_FFFF, 1 << 28), False), ((0x5040_0000, 1 << 28), False), ((0xA000_0000, 1 << 28), True)):
            described = dataclasses.replace(VIRT, card=dataclasses.replace(CARD, ram=ram))
            with self.subTest(hex(ram[0])):
                if fits:
                    pack.pack(described, at, [pack.Piece("a", at.el2, b"x")])
                else:
                    with self.assertRaisesRegex(pack.PackError, "the kernel's, too"):
                        pack.pack(described, at, [pack.Piece("a", at.el2, b"x")])

    def test_kernel_patches(self) -> None:
        kernel = bytearray(max(va for va, *_ in altra_kernel.PATCHES) - data.KERNEL_BASE_VA + 8)
        for va, form, old, _ in altra_kernel.PATCHES:
            struct.pack_into(form, kernel, va - data.KERNEL_BASE_VA, old)
        out = altra_kernel.patch(bytes(kernel))
        for va, form, _, new in altra_kernel.PATCHES:
            self.assertEqual(struct.unpack_from(form, out, va - data.KERNEL_BASE_VA)[0], new)
        for wrong, why in ((out, "patched already"), (bytes(len(kernel)), "another kernel"), (b"", "cut off")):
            with self.assertRaisesRegex(altra_kernel.PatchError, why):
                altra_kernel.patch(wrong)
        for _, form, old, new in altra_kernel.ADDRESSES:  # only TCR_EL1.IPS, bits 34 to 32: 40 bits become 48
            shift = 32 if form == "<Q" else 5
            self.assertEqual((old >> shift & 7, new >> shift & 7, old ^ new), (0b010, 0b101, 0b111 << shift))

    def test_a_kernel_that_is_cut_off(self) -> None:
        with self.assertRaisesRegex(pack.PackError, "cut off"):
            pack.make_payload("A machine", ASTRA, bytes(100), b"", Path("nowhere"), cpus=1, ram_gib=8)

    def test_usb_needs_both_files(self) -> None:
        for one, frame, why in ((ASTRA, data.KERNEL_BASE_VA, "--usb"), (dataclasses.replace(ASTRA, usb=USB), data.VIRT_BASE, "not in the kernel")):
            with self.assertRaisesRegex(pack.PackError, why):
                pack.make_payload("A machine", one, bytes(pack.KERNEL_BYTES), b"", Path("nowhere"), cpus=1, ram_gib=8, msi_frame_va=frame)

    def test_usb_nodes(self) -> None:
        def node(name: str, props: dict[str, bytes], *children: bytes) -> bytes:
            out = struct.pack("<2I", len(props) + 1, len(children))
            for key, value in ({"name": name.encode() + b"\0"} | props).items():
                out += key.encode().ljust(32, b"\0") + struct.pack("<I", len(value)) + value + bytes(-len(value) & 3)
            return out + b"".join(children)

        io, one = "/device-tree/arm-io", dataclasses.replace(ASTRA, usb=USB)
        tree = DeviceTree(node("device-tree", {}, node("defaults", {}), node(
            "arm-io", {"ranges": bytes(48)}, node("gic", {"reg": bytes(32), "AAPL,phandle": b"\x39\0\0\0"}), node("pcie", {}))))
        data._usb(tree, one, 0x801_0400_0000)
        self.assertEqual(struct.unpack("<6Q", tree.get(io, "ranges")[48:]),
                         (data.MSI_FRAME, 0x801_0400_0000, 0x4000, data.USB_BAR, USB.bar, 1 << 20))
        self.assertEqual(tree.get(f"{io}/gic", "reg")[32:], tree.get(f"{io}/pcie", "reg"))
        self.assertEqual(struct.unpack("<I3Q", tree.get(f"{io}/pcie", "ranges")), (0x0200_0000, USB.bar, data.USB_BAR, 1 << 20))
        self.assertEqual(tree.get(f"{io}/pcie", "device-interrupt-parent"), b"\x39\0\0\0")
        self.assertEqual(tree.get("/device-tree/defaults", "malum-altra-usb"), USB.place(ASTRA.gicd, ASTRA.boot_mpidr))
        with self.assertRaisesRegex(data.LayoutError, "page"):
            data._usb(tree, one, 0x801_0400_1000)
        self.assertNotIn("malum-altra-i210", tree.nodes["/device-tree/defaults"])
        data._usb(tree, dataclasses.replace(one, i210=I210), 0x801_0400_0000)
        self.assertEqual(struct.unpack("<I3Q", tree.get(f"{io}/pcie", "ranges")), (0x0200_0000, I210.bar, data.USB_BAR, 2 << 20))
        self.assertEqual(struct.unpack("<3Q", tree.get(io, "ranges")[-24:]), (data.USB_BAR, I210.bar, 2 << 20))
        self.assertEqual(tree.get("/device-tree/defaults", "malum-altra-i210"), I210.place(ASTRA.gicd, ASTRA.boot_mpidr))

    def test_cpu_nodes(self) -> None:
        def node(props: dict[str, bytes], *children: bytes) -> bytes:
            out = struct.pack("<2I", len(props), len(children))
            for name, value in props.items():
                out += name.encode().ljust(32, b"\0") + struct.pack("<I", len(value)) + value + bytes(-len(value) & 3)
            return out + b"".join(children)

        cpus = [node({"name": f"cpu{i}\0".encode(), "cpu-id": struct.pack("<I", i), "AAPL,phandle": struct.pack("<I", 7 + i)}) for i in range(2)]
        for count in (1, 2, 5):
            tree = DeviceTree(node({"name": b"device-tree\0", "AAPL,phandle": struct.pack("<I", 9)}, node({"name": b"cpus\0"}, *cpus)))
            data._cpus(tree, ASTRA.cpus(count), 25_000_000)
            tree = DeviceTree(tree.serialize())
            paths = tree.children["/device-tree/cpus"]
            self.assertEqual(paths, [f"/device-tree/cpus/cpu{i}" for i in range(count)])
            numbers = [[struct.unpack("<I", tree.get(path, name))[0] for name in ("cpu-id", "reg", "AAPL,phandle")] for path in paths]
            self.assertEqual([n[:2] for n in numbers], [[i, 36 + i] for i in range(count)])
            self.assertEqual(len({n[2] for n in numbers} | {9}), count + 1)

    @unittest.skipUnless(pack.DEVICE_TREE.is_file(), f"needs {pack.DEVICE_TREE}")
    def test_device_tree(self) -> None:
        at = data.Layout.of(ASTRA, 64)
        tree = DeviceTree(data.device_tree(pack.DEVICE_TREE.read_bytes(), "A machine", ASTRA, at, 32, 32, from_drive=True))
        self.assertEqual(len(tree.children["/device-tree/cpus"]), 32)
        self.assertEqual(tree.get("/device-tree/chosen", "root-matching"), data.start_from())
        self.assertEqual(tree.get("/device-tree/defaults", "malum-altra-nvme"), DRIVE.place())
        self.assertEqual(struct.unpack("<QQ", tree.get("/device-tree/arm-io/uart0", "reg")), (ASTRA.uart - ASTRA.io, 0x1000))
        self.assertIsNone(tree.nodes["/device-tree/defaults"].get("malum-altra-nvme-writes"))
        writable = data.device_tree(pack.DEVICE_TREE.read_bytes(), "A machine", dataclasses.replace(ASTRA, nvme=WRITABLE), at, 32, 32, from_drive=True)
        self.assertEqual(DeviceTree(writable).get("/device-tree/defaults", "malum-altra-nvme-writes"), b"AB12".ljust(21, b"\0"))
        self.assertFalse(set(tree.nodes) & {f"/device-tree/arm-io/{name}" for name in data.NOT_THERE})
        usb = DeviceTree(data.device_tree(pack.DEVICE_TREE.read_bytes(), "A machine", dataclasses.replace(ASTRA, usb=USB), at, 32, 32,
                                          msi_frame=at.kernel))
        self.assertEqual(usb.get("/device-tree/arm-io/pcie", "compatible"), b"pcie,vmapple1\0")


def adrp(at: int, target: int) -> int:
    """adrp x9, target"""
    pages = (target >> 12) - (at >> 12)
    return 0x90000009 | (pages & 3) << 29 | (pages >> 2 & 0x7FFFF) << 5


class MoreCpus(unittest.TestCase):
    """altra_cpus.py on an image that is empty but for the places that it changes"""
    BASE = data.KERNEL_BASE_VA

    def kernel(self) -> bytearray:
        out = bytearray(altra_cpus.POOL + altra_cpus.POOL_BYTES - self.BASE)
        for at, distance, name, offset in altra_cpus.SITES:
            old = altra_cpus.ARRAYS[name][0] + offset
            struct.pack_into("<I", out, at, adrp(self.BASE + at, old))
            if distance:
                struct.pack_into("<I", out, at + distance, 0x91000129 | (old & 0xFFF) << 10)  # add x9, x9, #low
        for va, old, _ in altra_cpus.LIMITS + altra_cpus.WINDOWS + altra_cpus.NUMBERS:
            struct.pack_into("<I", out, va - self.BASE, old)
        struct.pack_into("<Q", out, altra_cpus.TOPOLOGY_CPUS - self.BASE, 1 << 52 | altra_cpus.ARRAYS["topology_cpu_array"][0] - self.BASE)
        return out

    def test_places(self) -> None:
        spans = sorted((at, at + altra_cpus.ARRAYS[name][1] * altra_cpus.CPUS) for name, at in altra_cpus.places().items())
        self.assertGreaterEqual(spans[0][0], altra_cpus.POOL + altra_cpus.POOL_BYTES // 2)
        self.assertLessEqual(spans[-1][1], altra_cpus.POOL + altra_cpus.POOL_BYTES)
        for before, after in zip(spans, spans[1:]):
            self.assertLessEqual(before[1], after[0])

    def test_every_place_names_the_new_array(self) -> None:
        kernel = self.kernel()
        out, new, changed = altra_cpus.make_room(bytes(kernel)), altra_cpus.places(), set()
        for at, distance, name, offset in altra_cpus.SITES:
            target = new[name] + offset
            self.assertEqual(struct.unpack_from("<I", out, at)[0], adrp(self.BASE + at, target))
            if distance:
                self.assertEqual(struct.unpack_from("<I", out, at + distance)[0], 0x91000129 | (target & 0xFFF) << 10)
            changed |= {at, at + distance}
        for va, _, now in altra_cpus.LIMITS + altra_cpus.WINDOWS + altra_cpus.NUMBERS:
            self.assertEqual(struct.unpack_from("<I", out, va - self.BASE)[0], now)
            changed.add(va - self.BASE)
        pointer = altra_cpus.TOPOLOGY_CPUS - self.BASE
        self.assertEqual(struct.unpack_from("<Q", out, pointer)[0], 1 << 52 | new["topology_cpu_array"] - self.BASE)
        for at in changed | {pointer, pointer + 4}:
            out = out[:at] + kernel[at:at + 4] + out[at + 4:]
        self.assertEqual(out, kernel, "something else has changed")

    def test_another_kernel(self) -> None:
        good = self.kernel()
        used = altra_cpus.ARRAYS["processor_array"][0] - self.BASE
        for at, why in ((altra_cpus.LIMITS[0][0] - self.BASE, "another kernel"), (altra_cpus.SITES[0][0], "adrp"),
                        (altra_cpus.SITES[0][0] + altra_cpus.SITES[0][1], "instruction|no add"), (used, "not empty"),
                        (altra_cpus.places()["zone_bool_gen"] - self.BASE, "not empty"), (altra_cpus.TOPOLOGY_CPUS - self.BASE, "topology")):
            wrong = bytearray(good)
            wrong[at:at + 4] = b"\1\2\3\4"
            with self.subTest(hex(at)), self.assertRaisesRegex(altra_kernel.PatchError, why):
                altra_cpus.make_room(bytes(wrong))
        with self.assertRaisesRegex(altra_kernel.PatchError, "cut off"):
            altra_cpus.make_room(bytes(good[:-1]))


@mock.patch.object(altra_psets, "CODE_CRC", zlib.crc32(bytes(altra_psets.CODE_SIZE)))
class SecondSet(MoreCpus):
    """altra_psets.py on such an image"""
    DETOURS = (*altra_psets.BASE_SITES, *altra_psets.LOAD_SITES, altra_psets.CHOOSE_NEXT_PSET, altra_psets.DEADLINE_RECOMMENDED,
               altra_psets.DEADLINE_ARRAY, altra_psets.SIGNAL_IDLE, altra_psets.PICK_PSET, altra_psets.SCHED_INIT)
    SETS = ((altra_psets.PSETS_SITES, altra_psets.PSETS_OLD, "psets"),
            (altra_psets.PSET_ARRAY_SITES, altra_psets.PSET_ARRAY_OLD, "pset_array"))

    def kernel(self) -> bytearray:
        out = super().kernel()
        for sites, old, _ in self.SETS:
            for va in sites:
                struct.pack_into("<2I", out, va - self.BASE, adrp(va, old), 0x91000129 | (old & 0xFFF) << 10)
        for va, old, *_ in altra_psets.PATCHES + self.DETOURS + altra_tickets.PLACES:
            struct.pack_into("<I", out, va - self.BASE, old)
        struct.pack_into("<2I", out, altra_psets.MSGBUF - self.BASE, *altra_psets.MSGBUF_HEAD)
        out[altra_psets.NUM_PSETS - self.BASE] = 0xFF
        return out

    def test_places(self) -> None:
        sizes = {name: size * altra_psets.CPUS for name, (_, size, _) in altra_cpus.ARRAYS.items()}
        sizes |= {"psets": 2 * altra_psets.PSET_SIZE, "pset_array": 16}
        spans = sorted((at, at + sizes[name]) for name, at in altra_psets.places().items())
        for before, after in zip(spans, spans[1:]):
            self.assertLessEqual(before[1], after[0])
        for start, end in spans:
            self.assertTrue(altra_cpus.POOL + altra_cpus.POOL_BYTES // 2 <= start and end <= altra_cpus.POOL + altra_cpus.POOL_BYTES
                            or altra_psets.MSG_FREE <= start and end <= altra_psets.MSG_END)
        self.assertEqual(data.MOST_CPUS, altra_psets.CPUS)

    def test_every_place_names_the_new_array(self) -> None:
        out, new = altra_psets.make_room(bytes(self.kernel())), altra_psets.places()

        def word(va: int) -> int:
            return struct.unpack_from("<I", out, va - self.BASE)[0]

        def target(va: int) -> int:
            return va + (((word(va) & 0x3FF_FFFF) ^ 0x200_0000) - 0x200_0000) * 4

        for at, _, name, offset in altra_cpus.SITES:
            self.assertEqual(word(self.BASE + at), adrp(self.BASE + at, new[name] + offset))
        for sites, _, name in self.SETS:
            for va in sites:
                self.assertEqual((word(va), word(va + 4)), (adrp(va, new[name]), 0x91000129 | (new[name] & 0xFFF) << 10))
        for va, _, now in altra_psets.PATCHES + altra_cpus.NUMBERS:
            self.assertEqual(word(va), now, hex(va))
        for va, now in (altra_psets.WIDER | altra_psets.WIDER_WINDOWS).items():
            self.assertEqual(word(va), now, hex(va))
        self.assertEqual((word(altra_psets.MSGBUF + 4), out[altra_psets.NUM_PSETS - self.BASE]), (0x1_0000, 2))
        # Each detour goes to code of its own, which comes back to the instruction after it
        code = range(altra_psets.CODE, altra_psets.CODE + altra_psets.CODE_SIZE, 4)
        backs = {target(va) for va in code if word(va) >> 26 == 5}  # b, not bl
        for va, *_ in self.DETOURS:
            self.assertIn(target(va), code)
            if va != altra_psets.SCHED_INIT[0]:
                self.assertIn(va + (8 if va == altra_psets.SIGNAL_IDLE[0] else 4), backs)
        self.assertEqual(len({target(va) for va, *_ in self.DETOURS}), len(self.DETOURS))

    def test_another_kernel(self) -> None:
        good, new = self.kernel(), altra_psets.places()
        for va, why in ((altra_psets.PATCHES[0][0], "another kernel"), (altra_psets.SCHED_INIT[0], "another kernel"),
                        (altra_psets.BASE_SITES[0][0], "no add|does not name|unexpected"), (altra_psets.PSETS_SITES[0], "adrp"),
                        (new["psets"], "not empty"), (altra_psets.PSETS_OLD, "not empty"), (altra_psets.MSGBUF, "msgbuf"),
                        (altra_psets.CODE, "page for our code")):
            wrong = bytearray(good)
            wrong[va - self.BASE:va - self.BASE + 4] = b"\1\2\3\4"
            with self.subTest(hex(va)), self.assertRaisesRegex(altra_kernel.PatchError, why):
                altra_psets.make_room(bytes(wrong))
        with self.assertRaisesRegex(altra_kernel.PatchError, "cut off"):
            altra_psets.make_room(bytes(good[:-1]))


    def test_ticket_locks(self) -> None:
        self.assertEqual(len({va for va, *_ in altra_tickets.PLACES}), 54)
        kernel = altra_psets.make_room(bytes(self.kernel()))
        out = altra_tickets.count_by_one(kernel)
        changed = {va - self.BASE for va, *_ in altra_tickets.PLACES}
        for va, _, now in altra_tickets.PLACES:
            self.assertEqual(struct.unpack_from("<I", out, va - self.BASE)[0], now, hex(va))
        for at in changed:
            out = out[:at] + kernel[at:at + 4] + out[at + 4:]
        self.assertEqual(out, kernel, "something else has changed")
        with self.assertRaisesRegex(altra_kernel.PatchError, "flag"):
            altra_tickets.count_by_one(bytes(self.kernel()))
        with self.assertRaisesRegex(altra_kernel.PatchError, "patched already"):
            altra_tickets.count_by_one(altra_tickets.count_by_one(kernel))


class Driver(unittest.TestCase):
    def test_place(self) -> None:
        text = (CHIP / "nvme_altra.cpp").read_text()
        self.assertEqual(DRIVE.place(), struct.pack("<5Q", DRIVE.ecam, DRIVE.smmu, 1 << 15, 1 << 20, DRIVE.root_port_id))
        order = re.findall(r"uint64_t\s+(\w+);", text[text.index("struct Place {"):text.index("static_assert")])
        self.assertEqual(order, ["ecam", "smmu", "root_port", "drive", "root_port_id"])
        self.assertIn('"malum-altra-nvme"', text)
        self.assertIn('"malum-altra-nvme"', (CHIP / "boot/altra_boot_data.py").read_text())

    def test_the_drive_is_read_only_unless_it_is_named(self) -> None:
        text = (CHIP / "nvme_altra.cpp").read_text()
        self.assertIn("inline constexpr bool kReadOnly = true;", text)
        self.assertIn('if (!kpi_PE_get_default("malum-altra-nvme-writes", named, sizeof(named))) return false;', text)
        self.assertIn('"malum-altra-nvme-writes"', (CHIP / "boot/altra_boot_data.py").read_text())
        self.assertIn(f"kSerialBytes = {data.SERIAL_BYTES}u;", (CHIP / "pci_altra.hpp").read_text())

    def test_usb_place(self) -> None:
        text = (CHIP / "usb_altra.cpp").read_text()
        self.assertEqual(USB.place(1, 2), struct.pack("<10Q", USB.ecam, USB.smmu, 3 << 15, 4 << 20, USB.root_port_id, USB.controller_id, USB.bar, 148, 1, 2))
        names = re.sub(r"/\*.*?\*/|uint64_t|\s", "", text[text.index("struct Place {") + 14:text.index("static_assert")]).split("}")[0]
        self.assertEqual(re.split("[,;]", names.strip(";")), ["ecam", "smmu", "root_port", "function", "root_port_id", "id", "bar", "intid", "gicd", "boot_mpidr"])
        for file in (CHIP / "boot/altra_boot_data.py", CHIP / "usb_altra.cpp"):
            self.assertIn('"malum-altra-usb"', file.read_text())

    def test_i210_place(self) -> None:
        text = (CHIP / "i210_altra.cpp").read_text()
        self.assertEqual(I210.place(1, 2), struct.pack("<9Q", I210.ecam, I210.smmu, 4 << 15, 5 << 20, I210.root_port_id, I210.bar, 149, 1, 2))
        names = re.sub(r"/\*.*?\*/|uint64_t|\s", "", text[text.index("struct Place {") + 14:text.index("static_assert")]).split("}")[0]
        self.assertEqual(re.split("[,;]", names.strip(";")), ["ecam", "smmu", "root_port", "function", "root_port_id", "bar", "intid", "gicd", "boot_mpidr"])
        self.assertIn('"malum-altra-i210"', text)
        self.assertIn(f"kId = {machine.I210_ID:#x}u;", (CHIP / "i210_function_altra.hpp").read_text())

    def test_sfp_place(self) -> None:
        text = (CHIP / "sfp_altra.cpp").read_text()
        ports = (3 << 20, SFP.regs[0], SFP.bells[0], 3 << 20 | 1 << 12, SFP.regs[1], SFP.bells[1])
        self.assertEqual(SFP.place(), struct.pack("<11Q", SFP.ecam, SFP.smmu, 3 << 15, SFP.root_port_id, 2, *ports))
        one = dataclasses.replace(SFP, ports=SFP.ports[:1], regs=SFP.regs[:1], bells=SFP.bells[:1])
        self.assertEqual(one.place(), struct.pack("<11Q", SFP.ecam, SFP.smmu, 3 << 15, SFP.root_port_id, 1, *ports[:3], 0, 0, 0))
        for wanted in ('"malum-altra-sfp"', f"kPorts = {data.MOST_SFP}u;", "sizeof(Place) == 88u"):
            self.assertIn(wanted, text)
        self.assertIn(f"kId = {machine.BNXT_ID:#x}".lower(), (CHIP / "bnxt.hpp").read_text().lower())

    def test_card_place(self) -> None:
        text = (CHIP / "card_altra.hpp").read_text()
        ranges = [value for one in (*CARD.bars, CARD.rom, CARD.ram) for value in one]
        self.assertEqual(CARD.place(), struct.pack("<26Q", CARD.ecam, CARD.smmu, 1 << 15, CARD.root_port_id, 3 << 20, CARD.card_id, *ranges, 1 << 20, 2 << 20, 0, 0))
        names = re.sub(r"/\*.*?\*/|uint64_t|addon_range|\s", "", text[text.index("struct Place {") + 14:text.index("static_assert")]).split("}")[0]
        self.assertEqual(re.split("[,;]", names.strip(";")), ["ecam", "smmu", "root_port", "root_port_id", "function", "id", "bars[6]", "rom", "ram", "bridges[4]"])
        self.assertIn(f"sizeof(Place) == {len(CARD.place())}u", text)
        for file in (CHIP / "boot/altra_boot_data.py", CHIP / "card_altra.cpp"):
            self.assertIn('"malum-altra-card"', file.read_text())

    def test_addon(self) -> None:
        cxx = shutil.which("clang++") or shutil.which("g++")
        if not cxx:
            raise unittest.SkipTest("no host C++ compiler")
        with tempfile.TemporaryDirectory() as folder:
            for name in ("malum_platform.hpp", "vma2_kpi.hpp"):
                (Path(folder) / name).write_text('#include "card_altra_kpi.hpp"\n')
            # Copied, because a file's own folder comes first when it includes another one
            shutil.copy(CHIP / "card_altra.cpp", folder)
            subprocess.run([cxx, "-std=c++20", "-Wall", "-Wextra", "-Werror", f"-I{folder}", f"-I{ROOT / 'tests'}", f"-I{CHIP}", f"-I{ROOT / 'core/kext'}",
                            Path(folder) / "card_altra.cpp", ROOT / "tests/card_altra_addon.cpp", "-o", Path(folder) / "driver"], check=True)
            self.assertEqual(subprocess.run([Path(folder) / "driver"], capture_output=True, text=True, timeout=30).stdout, "ok\n")

    def test_configuration_space(self) -> None:
        cxx = shutil.which("clang++") or shutil.which("g++")
        if not cxx:
            raise unittest.SkipTest("no host C++ compiler")
        with tempfile.TemporaryDirectory() as folder:
            driver = Path(folder) / "driver"
            for name in ("pci_altra_driver", "usb_bridge_altra_driver", "i210_function_altra_driver", "card_altra_driver"):
                subprocess.run([cxx, "-std=c++20", "-Wall", "-Wextra", "-Werror", f"-I{CHIP}", f"-I{ROOT / 'core/kext'}", ROOT / f"tests/{name}.cpp", "-o", driver], check=True)
                self.assertEqual(subprocess.run([driver], capture_output=True, text=True, timeout=30).stdout, "ok\n")


@unittest.skipUnless(GCC and shutil.which("clang") and shutil.which("lld-link"), "needs aarch64-linux-gnu-gcc, clang and lld-link")
class Boot(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.work = Path(folder.name)
        cls.at = data.Layout(VIRT.ram, 0x3000_0000)
        elf, program = cls.work / "el1.elf", cls.work / "el1.bin"
        subprocess.run([GCC, *pack.CFLAGS, f"-DUART_BASE={VIRT.uart:#x}ULL", f"-DGICR_BASE={VIRT.gicr:#x}ULL", f"-DCLOCK={cls.at.rtc:#x}ULL",
                        f"-Wl,--defsym=el2_pa={cls.at.entry:#x}",
                        "-Wl,-T", CHIP / "boot/altra_el2.ld", ROOT / "tests/altra_el1_check.c", "-o", elf], check=True)
        subprocess.run(["aarch64-linux-gnu-objcopy", "-O", "binary", elf, program], check=True)
        cls.program = program.read_bytes() + bytes(0x1_0000)  # its .bss
        subprocess.run([BOARD / "boot/build_loader.sh", cls.work / "loader.efi"], check=True)

    def payload(self, described: data.Machine) -> bytes:
        args = data.boot_args(self.at, 0, 4)
        return pack.pack(described, self.at, [pack.Piece("stub", self.at.el2, pack.build_el2(VIRT, self.at, self.work)),
                                              pack.Piece("program", self.at.entry, self.program), pack.Piece("boot_args", self.at.boot_args, args)])

    def start(self, payload: bytes, until: str) -> str:
        """What the serial port shows until a line has this text, or for 60 seconds"""
        with tempfile.TemporaryDirectory() as disk:
            for name, content in (("EFI/BOOT/BOOTAA64.EFI", (self.work / "loader.efi").read_bytes()), ("EFI/malum/payload.bin", payload)):
                (Path(disk) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(disk) / name).write_bytes(content)
            command = ["timeout", "60", QEMU, "-M", "virt,virtualization=on,gic-version=3", "-cpu", "neoverse-n1", "-smp", "4", "-m", "3072",
                       "-bios", UEFI, "-drive", f"file=fat:rw:{disk},format=raw,if=virtio", "-net", "none", "-display", "none", "-serial", "stdio",
                       "-monitor", "none", "-no-reboot"]
            shown = ""
            with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace") as qemu:
                for line in qemu.stdout:
                    shown += line
                    if until in line:
                        break
                qemu.terminate()
        return shown

    @unittest.skipUnless(QEMU and UEFI, "needs qemu-system-aarch64 and qemu-efi-aarch64")
    def test_from_uefi_to_the_kernel(self) -> None:
        shown = self.start(self.payload(VIRT), "EL1 PASSED")
        for text in ("leaving UEFI", "[ALTRA-EL2] caches on", f"EL1 boot_args.physBase {self.at.phys_base:016x}", "EL1 PASSED"):
            self.assertIn(text, shown, shown[-4000:])
        clock = int(re.search(r"EL1 clock (\w{16})", shown)[1], 16)
        self.assertLess(abs(time.time() - clock), 60, "the kernel's time")

    @unittest.skipUnless(QEMU and UEFI, "needs qemu-system-aarch64 and qemu-efi-aarch64")
    def test_a_payload_for_another_machine(self) -> None:
        shown = self.start(self.payload(dataclasses.replace(VIRT, timer_hz=25_000_000)), "Back to UEFI")
        self.assertIn("payload.bin was made for another machine", shown, shown[-4000:])
        self.assertNotIn("leaving UEFI", shown)

    @unittest.skipUnless(QEMU and UEFI, "needs qemu-system-aarch64 and qemu-efi-aarch64")
    def test_a_damaged_payload(self) -> None:
        shown = self.start(self.payload(VIRT)[:200], "Back to UEFI")
        self.assertIn("payload.bin is damaged", shown, shown[-4000:])

    @unittest.skipUnless(QEMU and UEFI, "needs qemu-system-aarch64 and qemu-efi-aarch64")
    def test_ram_for_a_graphics_card(self) -> None:
        for ram, until in (((0xA000_0000, 1 << 28), "EL1 PASSED"), ((0xF000_0000, 1 << 28), "Back to UEFI")):  # UEFI keeps some of the last block
            with self.subTest(hex(ram[0])):
                shown = self.start(self.payload(dataclasses.replace(VIRT, card=dataclasses.replace(CARD, ram=ram))), until)
                self.assertIn(until, shown, shown[-4000:])
                self.assertEqual("the graphics card's RAM is not free" in shown, until == "Back to UEFI", shown[-4000:])

    def test_the_astras_stub(self) -> None:
        stub = pack.build_el2(ASTRA, data.Layout.of(ASTRA, 256), self.work)
        self.assertLess(len(stub), 0x4000)
        self.assertNotIn("RWE", subprocess.run(["aarch64-linux-gnu-readelf", "-lW", self.work / "altra_el2.elf"], capture_output=True, text=True, check=True).stdout)


if __name__ == "__main__":
    unittest.main()
