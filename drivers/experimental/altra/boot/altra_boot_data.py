# SPDX-License-Identifier: MIT
"""One Altra machine, where everything goes in its memory, and the Apple device tree and boot_args that say so to the kernel.

The input is DeviceTree.vma2macosap.bin of macOS 27.2.1 (26B131), which describes Apple's virtual machine. No address of the machine is
in this file: altra_machine.py reads them on the machine, from its ACPI tables and Linux, and writes them to a file.
"""
from __future__ import annotations

import json
import os
import re
import struct
import sys
import uuid
from dataclasses import asdict, dataclass, fields
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "core/kernel"))
from appledt import DeviceTree, Property  # noqa: E402
from nvram import NVRAMBootSpec, empty_bank  # noqa: E402

KERNEL_BASE_VA = 0xFFFF_FE00_0700_4000  # of the image that core/kernel makes
KERNEL_ENTRY_VA = 0xFFFF_FE00_09ED_0480
VIRT_BASE = 0xFFFF_FE00_06F0_4000
MOST_CPUS = 128  # above 32 with altra_cpus.py, above 64 with altra_psets.py, above 126 with altra_tickets.py
GICR_FRAME = 0x2_0000
MOST_FRAMES = 128  # MAX_CPUS in altra_el2.c
WINDOW = 1 << 36  # of the device tree's arm-io, for the UART and the GIC together
RTC_BYTES = 0x4000
USB_BAR_BYTES = 1 << 20  # kBarMask in usb_bridge_altra.hpp
MSI_FRAME, USB_BAR = WINDOW + USB_BAR_BYTES, WINDOW + 2 * USB_BAR_BYTES  # more addresses in arm-io
GIB = 1 << 30
# XNU gives Apple's network driver one physical address for each segment of packet buffers. Without an IOMMU only a page is contiguous.
I210_ARGS = "skmem_drv_buf_seg_size=16384"
CARD_RAM = 768 << 20  # what a graphics card gets below 4 GiB: some cards can't address the RAM where the kernel is
WRITE_BACK = 2  # VM_WIMG_COPYBACK
MOST_SFP = 2  # kPorts in sfp_altra.cpp
SERIAL_BYTES = 21  # kSerialBytes in pci_altra.hpp
# Nodes of the virtual machine that an Altra has nothing for
NOT_THERE = ("pcie", "aes", "avp-ctrr", "avp-rtc", "avp-sealed-registers", "gfx", "pl061-buttons", "pvpanic", "iosurface-mapper")
# fips_mode=64: corecrypto's self-test skips the hash of its own code, which the EL1 shim rewrites.
# malum_nvme_dc_ivac=0: PCI Express snoops the caches here, so the driver must not throw away lines that it has not written back.
BOOT_ARGS = "debug=0x14e serial=3 -v -noprogressonce keepsyms=1 -vm_compressor_wk_sw fips_mode=64 malum_nvme_dc_ivac=0"
PREBOOT_UUID = b"D10C5F4D-49C2-499F-96A2-16C7463AC473\0"  # of the APFS volume group on Apple's RAM disk
ANY_SYSTEM_VOLUME = "<key>Role</key><array><string>System</string></array>"


class LayoutError(ValueError):
    pass


def start_from(volume: str = "") -> bytes:
    """The APFS volume that the kernel starts from, by its UUID or else by its role, whatever its number (xnu, IOFindBSDRoot())."""
    try:
        which = f"<key>UUID</key><string>{str(uuid.UUID(volume)).upper()}</string>" if volume else ANY_SYSTEM_VOLUME
    except ValueError:
        raise LayoutError(f"{volume} is not the UUID of a volume") from None
    return ("<dict><key>IOProviderClass</key><string>AppleAPFSVolume</string><key>IOPropertyMatch</key>"
            f"<dict>{which}</dict></dict>").encode() + b"\0"


def config_offset(bdf: str) -> int:
    """Where the configuration space of 0000:01:00.0 is in its segment's."""
    bus, device, function = int(bdf[5:7], 16), int(bdf[8:10], 16), int(bdf[11], 16)
    return bus << 20 | device << 15 | function << 12


@dataclass(frozen=True)
class Nvme:
    ecam: int  # the PCI segment's configuration space
    smmu: int
    root_port: str  # 0000:00:01.0
    drive: str
    root_port_id: int  # vendor, and device in the upper half
    writes: str = ""  # the drive's serial number if macOS may change what is on it

    def __post_init__(self) -> None:
        if self.writes and not re.fullmatch(r"[!-~]([ -~]{0,18}[!-~])?", self.writes):
            raise LayoutError(f"{self.writes!r} is not the serial number of an NVMe drive")

    def place(self) -> bytes:
        """struct Place of nvme_altra.cpp"""
        return struct.pack("<5Q", self.ecam, self.smmu, config_offset(self.root_port), config_offset(self.drive), self.root_port_id)


def _check_function(what: str, bar: int, intid: int) -> None:
    if bar <= 0 or bar % USB_BAR_BYTES or bar >= 1 << 32:
        raise LayoutError(f"the {what}'s registers at {bar:#x} are not at a multiple of 1 MiB below 4 GiB")
    if not 32 <= intid < 1020:
        raise LayoutError(f"{intid} is not the interrupt of a device")


@dataclass(frozen=True)
class Usb:
    """An xHCI controller"""
    ecam: int
    smmu: int
    root_port: str
    controller: str
    root_port_id: int
    controller_id: int
    bar: int
    intid: int  # the GIC's number of its INTA

    def __post_init__(self) -> None:
        _check_function("USB controller", self.bar, self.intid)

    def place(self, gicd: int, boot_mpidr: int) -> bytes:
        """struct Place of usb_altra.cpp"""
        return struct.pack("<10Q", self.ecam, self.smmu, config_offset(self.root_port), config_offset(self.controller),
                           self.root_port_id, self.controller_id, self.bar, self.intid, gicd, boot_mpidr)


@dataclass(frozen=True)
class I210:
    """An Intel I210 network port"""
    ecam: int
    smmu: int
    root_port: str
    port: str
    root_port_id: int
    bar: int  # where UEFI puts it; Linux may move it
    intid: int  # one that no device uses, because i210_altra.cpp raises it by hand

    def __post_init__(self) -> None:
        _check_function("I210", self.bar, self.intid)

    def place(self, gicd: int, boot_mpidr: int) -> bytes:
        """struct Place of i210_altra.cpp"""
        return struct.pack("<9Q", self.ecam, self.smmu, config_offset(self.root_port), config_offset(self.port), self.root_port_id,
                           self.bar, self.intid, gicd, boot_mpidr)


@dataclass(frozen=True)
class Sfp:
    """One or two ports of a Broadcom BCM57414"""
    ecam: int
    smmu: int
    root_port: str
    root_port_id: int
    ports: tuple[str, ...]
    regs: tuple[int, ...]  # BAR 0 of each, where UEFI puts it
    bells: tuple[int, ...]  # BAR 2

    def __post_init__(self) -> None:
        if not 1 <= len(self.ports) <= MOST_SFP or len(self.regs) != len(self.ports) or len(self.bells) != len(self.ports):
            raise LayoutError(f"{len(self.ports)} SFP28 ports; 1 or {MOST_SFP} are possible, each with two blocks of registers")
        if len(set(self.ports)) != len(self.ports) or len({port[:-2] for port in self.ports}) != 1:
            raise LayoutError("the SFP28 ports are not different ports of one chip")
        if any(bar <= 0 or bar % 0x1000 for bar in self.regs + self.bells):
            raise LayoutError("the SFP28 ports' registers are not at the start of a page")

    def place(self) -> bytes:
        """struct Place of sfp_altra.cpp"""
        each = [value for port in zip(map(config_offset, self.ports), self.regs, self.bells, strict=True) for value in port]
        return struct.pack("<5Q", self.ecam, self.smmu, config_offset(self.root_port), self.root_port_id, len(self.ports)) + struct.pack(
            f"<{3 * MOST_SFP}Q", *each, *[0] * (3 * MOST_SFP - len(each)))


@dataclass(frozen=True)
class Card:
    """A graphics card, for an add-on with its driver. Ranges are an address and a size; (0, 0) is none"""
    ecam: int
    smmu: int
    root_port: str
    root_port_id: int
    card: str
    card_id: int
    bars: tuple[tuple[int, int], ...]  # where UEFI puts them
    rom: tuple[int, int]
    ram: tuple[int, int]  # for the card and its driver
    bridges: tuple[str, ...] = ()  # between the root port and the card: the card's own switch

    def __post_init__(self) -> None:
        if len(self.bars) != 6 or any(len(one) != 2 for one in (*self.bars, self.rom, self.ram)):
            raise LayoutError("the graphics card's ranges are damaged")
        if any(size and (not at or size & size - 1 or at % size) for at, size in (*self.bars, self.rom)) or not any(size for _, size in self.bars):
            raise LayoutError("the graphics card has no usable addresses from UEFI")
        if self.ram[0] % (4 << 20) or not 0 < self.ram[1] <= (1 << 32) - self.ram[0] or self.ram[1] % (4 << 20):
            raise LayoutError("the graphics card's RAM is not in blocks of 4 MiB below 4 GiB")
        if len(self.bridges) > 4:
            raise LayoutError("there are too many PCI bridges above the graphics card")

    def place(self) -> bytes:
        """struct Place of card_altra.hpp"""
        ranges = (value for one in (*self.bars, self.rom, self.ram) for value in one)
        return struct.pack("<26Q", self.ecam, self.smmu, config_offset(self.root_port), self.root_port_id, config_offset(self.card), self.card_id, *ranges,
                           *(config_offset(one) for one in self.bridges), *[0] * (4 - len(self.bridges)))


@dataclass(frozen=True)
class Machine:
    uart: int
    gicd: int
    gicr: int
    gicr_bytes: int
    boot_mpidr: int
    boot_frame: int  # the number of the boot CPU's redistributor
    frames: tuple[int, ...]  # those that have a CPU
    timer_hz: int
    ram: int  # the largest block
    ram_bytes: int
    nvme: Nvme | None = None
    usb: Usb | None = None
    i210: I210 | None = None
    sfp: Sfp | None = None
    card: Card | None = None

    def __post_init__(self) -> None:
        frames = self.frames
        if not frames or list(frames) != sorted(set(frames)) or self.boot_frame not in frames or frames[0] < 0:
            raise LayoutError("the machine's list of redistributors is damaged")
        if frames[-1] >= min(self.gicr_bytes // GICR_FRAME, MOST_FRAMES):
            raise LayoutError(f"a CPU's redistributor is not among the first {MOST_FRAMES}")
        if self.ram % (32 << 20):
            raise LayoutError("the largest block of RAM does not start at a multiple of 32 MiB")
        if max(self.uart + 0x1000, self.gicd + 0x1_0000, self.gicr + self.gicr_bytes) > self.io + WINDOW:
            raise LayoutError(f"the UART and the GIC are not in one window of {WINDOW:#x} bytes")

        if self.i210:
            if not self.usb:
                raise LayoutError("the I210 is only possible together with a USB controller")
            if abs(self.i210.bar - self.usb.bar) != USB_BAR_BYTES:
                raise LayoutError("the registers of the I210 and the USB controller are not next to each other")
            if self.i210.intid == self.usb.intid:
                raise LayoutError("the I210 and the USB controller have the same interrupt")

    @property
    def io(self) -> int:
        return min(self.uart, self.gicd, self.gicr) // WINDOW * WINDOW

    def cpus(self, count: int) -> tuple[int, ...]:
        """The redistributors of the first CPUs that the kernel gets: the boot CPU, then those after it."""
        if not 1 <= count <= min(MOST_CPUS, len(self.frames)):
            raise LayoutError(f"{count} CPUs; from 1 to {min(MOST_CPUS, len(self.frames))} are possible")
        boot = self.frames.index(self.boot_frame)
        return (self.frames[boot:] + self.frames[:boot])[:count]

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2) + "\n"

    @classmethod
    def from_json(cls, text: str) -> Machine:
        try:
            values = json.loads(text)
            if set(values) != {f.name for f in fields(cls)}:
                raise ValueError("other fields than altra_machine.py writes")
            nvme = Nvme(**values.pop("nvme")) if values["nvme"] else values.pop("nvme")
            usb = Usb(**values.pop("usb")) if values["usb"] else values.pop("usb")
            i210 = I210(**values.pop("i210")) if values["i210"] else values.pop("i210")
            sfp = values.pop("sfp")
            sfp = Sfp(**sfp | {name: tuple(sfp[name]) for name in ("ports", "regs", "bells")}) if sfp else sfp
            card = values.pop("card")
            card = Card(**card | {"bars": tuple(map(tuple, card["bars"])), "rom": tuple(card["rom"]), "ram": tuple(card["ram"]), "bridges": tuple(card["bridges"])}) if card else card
            return cls(**values | {"frames": tuple(values["frames"])}, nvme=nvme, usb=usb, i210=i210, sfp=sfp, card=card)
        except (TypeError, ValueError, KeyError, AttributeError) as error:
            raise LayoutError(f"not a file from altra_machine.py: {error}") from None


@dataclass(frozen=True)
class Layout:
    """Everything from the start of a block of RAM. XNU maps itself with blocks of 32 MiB, so its physical and virtual addresses
    have to agree in the lower 25 bits."""
    start: int
    kernel_bytes: int  # all that the kernel gets
    ramdisk_bytes: int = 0

    rtc = property(lambda s: s.start + 0x6_0000)
    el2 = property(lambda s: s.start + 0x8_0000)
    phys_base = property(lambda s: s.start + 0x2F0_4000)
    trustcache = phys_base
    kernel = property(lambda s: s.phys_base + KERNEL_BASE_VA - VIRT_BASE)
    entry = property(lambda s: s.phys_base + KERNEL_ENTRY_VA - VIRT_BASE)
    device_tree = property(lambda s: s.start + 0x820_0000)
    boot_args = property(lambda s: s.start + 0x828_0000)
    ramdisk = property(lambda s: s.start + 0x840_0000)
    end = property(lambda s: s.phys_base + s.kernel_bytes)

    @property
    def free(self) -> int:
        """From here on the kernel takes memory, first for its page tables."""
        return (self.ramdisk + self.ramdisk_bytes + 0x3F_FFFF) & ~0x3F_FFFF

    @classmethod
    def of(cls, machine: Machine, gib: int, ramdisk_bytes: int = 0) -> Layout:
        most = machine.ram_bytes // GIB
        if not 8 <= gib <= most:
            raise LayoutError(f"{gib} GiB of RAM; from 8 to {most} are possible")
        start = machine.ram
        return cls(start, min(gib * GIB, machine.ram_bytes - 0x2F0_4000) & ~0x3FFF, ramdisk_bytes)


def _remove(dt: DeviceTree, path: str) -> None:
    dt.children[path.rsplit("/", 1)[0]].remove(path)
    del dt.nodes[path], dt.children[path]


def _cpus(dt: DeviceTree, frames: tuple[int, ...], timer_hz: int) -> None:
    """One node for each CPU. Apple's tree has fewer than an Altra: the last one is the model for the others."""
    parent = "/device-tree/cpus"
    for path in dt.children[parent][len(frames):]:
        _remove(dt, path)
    model = dt.children[parent][-1]
    handle = max(struct.unpack("<I", node["AAPL,phandle"].value)[0] for node in dt.nodes.values() if "AAPL,phandle" in node)
    for number in range(len(dt.children[parent]), len(frames)):
        path, handle = f"{parent}/cpu{number}", handle + 1
        dt.nodes[path] = {name: Property(name, p.value) for name, p in dt.nodes[model].items()}
        dt.children[path] = []
        dt.children[parent].append(path)
        dt.set(path, "name", f"cpu{number}".encode() + b"\0")
        dt.set_u32(path, "cpu-id", number)
        dt.set_u32(path, "AAPL,phandle", handle)
    for path, frame in zip(dt.children[parent], frames, strict=True):
        dt.set_u32(path, "reg", frame)
        for name in ("timebase-frequency", "fixed-frequency"):
            dt.put_u64(path, name, timer_hz)


def _usb(dt: DeviceTree, machine: Machine, msi_frame: int) -> None:
    """Makes the virtual machine's PCI bridge lead to the USB controller, and the I210. usb_altra.cpp answers for its configuration space."""
    io, pcie, gic = "/device-tree/arm-io", "/device-tree/arm-io/pcie", "/device-tree/arm-io/gic"
    if msi_frame % 0x4000:
        raise LayoutError(f"the MSI frame at {msi_frame:#x} is not at the start of a page")
    # The two fill the bridge's window, so that macOS has no room to move them.
    bar, size = machine.usb.bar, USB_BAR_BYTES
    if machine.i210:
        bar, size = min(bar, machine.i210.bar), 2 * size
    dt.set(io, "ranges", dt.get(io, "ranges") + struct.pack("<6Q", MSI_FRAME, msi_frame, 0x4000, USB_BAR, bar, size))
    dt.set(gic, "reg", dt.get(gic, "reg") + struct.pack("<QQ", MSI_FRAME, 0x1000))
    dt.set(pcie, "reg", struct.pack("<QQ", MSI_FRAME, 0x1000))  # for configuration space, but nobody reads it there
    dt.set(pcie, "ranges", struct.pack("<I3Q", 0x0200_0000, bar, USB_BAR, size))
    dt.set(pcie, "bus-range", struct.pack("<II", 0, 8))
    dt.set(pcie, "dev-range", struct.pack("<II", 0, 0xFF))
    dt.set_u32(pcie, "msi-frame-index", 2)
    dt.set(pcie, "device-interrupt-parent", dt.get(gic, "AAPL,phandle"))
    dt.put("/device-tree/defaults", "malum-altra-usb", machine.usb.place(machine.gicd, machine.boot_mpidr))
    if machine.i210:
        dt.put("/device-tree/defaults", "malum-altra-i210", machine.i210.place(machine.gicd, machine.boot_mpidr))


def device_tree(stock: bytes, name: str, machine: Machine, at: Layout, cpus: int, trustcache_bytes: int,
                from_drive: bool = False, volume: str = "", msi_frame: int = 0) -> bytes:
    """msi_frame: where the page is that usb_altra.cpp has for Apple's PCI bridge; 0 without USB"""
    if from_drive and not machine.nvme:
        raise LayoutError("the machine's file names no NVMe drive")
    dt = DeviceTree(stock)
    dt.resolve_placeholders()
    chosen = "/device-tree/chosen"
    dt.set_u32("/device-tree", "clock-frequency", machine.timer_hz)
    dt.set("/device-tree", "platform-name", b"vma2macos\0")
    dt.put_u64(chosen, "dram-base", at.phys_base)
    dt.put_u64(chosen, "dram-size", at.kernel_bytes)
    dt.put(chosen, "random-seed", os.urandom(256))
    dt.put(chosen, "protected-data-access", bytes(4))
    dt.put(chosen, "sepfw-load-at-boot", bytes(4))
    # Neither a Secure Enclave nor iBoot's own partition. These have to be absent; 0 is not enough.
    for node, prop in (("defaults", "has-xart"), ("defaults", "force-sep-nonce"), ("filesystems-props", "isc_size")):
        dt.nodes[f"/device-tree/{node}"].pop(prop, None)
    bank = 0x4000
    dt.put(chosen, "nvram-proxy-data",
           empty_bank(NVRAMBootSpec(format="chrp-v2", bank_size=bank, bank_count=1, common_end=0x2000)))
    for prop, value in (("nvram-bank-size", bank), ("nvram-bank-count", 1), ("nvram-current-bank", 0), ("nvram-total-size", bank)):
        dt.set_u32(chosen, prop, value)
    dt.set("/device-tree/memory", "reg", struct.pack("<QQ", at.phys_base, at.kernel_bytes))
    dt.put(f"{chosen}/memory-map", "TrustCache", struct.pack("<QQ", at.trustcache, trustcache_bytes))
    if at.ramdisk_bytes:
        dt.put(chosen, "boot-ramdmg-size", struct.pack("<Q", at.ramdisk_bytes))
        dt.put(chosen, "boot-ramdmg-extents", struct.pack("<QQ", at.ramdisk, at.ramdisk_bytes))
        dt.put(chosen, "apfs-preboot-uuid", PREBOOT_UUID)
    if from_drive:
        dt.put(chosen, "root-matching", start_from(volume))
    if machine.nvme:
        dt.put("/device-tree/defaults", "malum-altra-nvme", machine.nvme.place())
        if machine.nvme.writes:
            dt.put("/device-tree/defaults", "malum-altra-nvme-writes", machine.nvme.writes.encode().ljust(SERIAL_BYTES, b"\0"))
    if machine.sfp:
        dt.put("/device-tree/defaults", "malum-altra-sfp", machine.sfp.place())
    if machine.card:
        dt.put("/device-tree/defaults", "malum-altra-card", machine.card.place())
        # Without this the kernel maps RAM that isn't its own as a device's registers.
        dt.put("/device-tree/defaults", "pmap-io-ranges", struct.pack("<QQI4s", *machine.card.ram, WRITE_BACK, b"CARD"))

    product = "/device-tree/product"
    dt.set(product, "product-name", name.encode() + b"\0")
    dt.set(product, "product-description", f"{name} running Project Malum".encode() + b"\0")
    dt.put(product, "product-soc-name", b"Ampere Altra\0")
    _cpus(dt, machine.cpus(cpus), machine.timer_hz)

    # The children of arm-io count from its start. After the devices comes the page for the clock.
    io = "/device-tree/arm-io"
    dt.set(io, "ranges", struct.pack("<6Q", 0, machine.io, WINDOW, WINDOW, at.rtc, RTC_BYTES))
    dt.set(f"{io}/uart0", "reg", struct.pack("<QQ", machine.uart - machine.io, 0x1000))
    dt.set(f"{io}/gic", "reg", struct.pack("<4Q", machine.gicd - machine.io, 0x1_0000, machine.gicr - machine.io, machine.gicr_bytes))
    # The kernel waits a minute for a PL031. The Altra has none, so it gets a page where the loader writes the time.
    dt.set(f"{io}/pl031-rtc", "reg", struct.pack("<QQ", WINDOW, 0x1000))
    if msi_frame:
        _usb(dt, machine, msi_frame)
    for gone in NOT_THERE:
        if gone != "pcie" or not msi_frame:
            _remove(dt, f"{io}/{gone}")
    _remove(dt, "/device-tree/port-virtual-1")
    blob = dt.serialize()
    if len(blob) > at.boot_args - at.device_tree:
        raise LayoutError(f"the device tree has {len(blob)} bytes and would run into boot_args")
    return blob


def boot_args(at: Layout, device_tree_bytes: int, cpus: int, extra: str = "", shell: bool = False) -> bytes:
    """struct boot_args, revision 2, version 2 (xnu, pexpert/pexpert/arm64/boot.h), without a picture on the screen."""
    # -s: launchd starts a shell. Without it, it stops when it can't write to the drive.
    parts = (BOOT_ARGS, f"cpus={cpus}", extra.strip(), "rd=disk1s1 -s" if at.ramdisk_bytes else "-s" if shell else "")
    line = " ".join(p for p in parts if p).encode()
    if len(line) > 1023:
        raise LayoutError(f"{len(line)} bytes of boot-args; there is room for 1023")
    args = bytearray(0x1000)
    struct.pack_into("<HH", args, 0, 2, 2)
    struct.pack_into("<QQQQ", args, 8, VIRT_BASE, at.phys_base, at.kernel_bytes, at.free)
    struct.pack_into("<QI", args, 0x60, VIRT_BASE + at.device_tree - at.phys_base, device_tree_bytes)
    args[0x6C:0x6C + len(line)] = line
    struct.pack_into("<Q", args, 0x478, at.kernel_bytes)
    return bytes(args)
