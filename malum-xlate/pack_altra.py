#!/usr/bin/env python3
"""Pack a translated macOS 27.2.1 (26B131) vma2 kernelcache for an Ampere Altra booted through UEFI.

Writes the payload described in malum_handoff.h: EL2 stub, handoff, TrustCache, kernelcache, DeviceTree
and boot_args, each at a fixed physical address. The UEFI loader reserves the region, copies the segments
and enters the stub.

The board values below are from the System76 Thelio Astra's ACPI tables (MADT, SPCR) and CPU registers.
They are repeated in the payload header so the loader can refuse to boot on a machine where they differ.

One CPU only: XNU matches CPUs and GIC redistributors on MPIDR_EL1[15:0], which repeats across Altra cores.
"""
from __future__ import annotations

import argparse
import os
import struct
import subprocess
from pathlib import Path

from appledt import DeviceTree
from extract_ipsw import unwrap_im4p
from malum_xlate import VMA2_VIRT_BASE
from nvram import NVRAMBootSpec, empty_bank

SRC = Path(__file__).resolve().parent
WORK = Path(os.environ.get("MALUM_WORK_DIR", "build/work"))
DOWNLOADS = Path(os.environ.get("MALUM_DOWNLOADS_DIR", "build/downloads/macos27-27.2.1-26B131"))

UART_PA = 0x100002600000
GICD_PA = 0x100100000000
GICR_FRAME_SIZE = 0x20000
BOOT_MPIDR = 0x120000
# The boot CPU's own frame: affinity 0x120000 is the 37th of the 128 in the MADT's GICR range.
GICR_PA = 0x100100140000 + 36 * GICR_FRAME_SIZE
CNTFRQ_HZ = 25_000_000
ARM_IO_BASE, ARM_IO_SIZE = 0x100000000000, 0x1000000000

# Same offsets as malum_pack.py's Pi layout, moved to the start of Altra's largest DRAM range. XNU maps
# itself with 32 MiB blocks, so PHYS_BASE and VIRT_BASE must agree modulo 32 MiB.
REGION_PA = 0x80100000000
RTC_PA = REGION_PA + 0x60000
HANDOFF_PA = REGION_PA + 0x70000
EL2_PA = REGION_PA + 0x80000
PHYS_BASE = REGION_PA + 0x2F04000
VIRT_BASE = 0xFFFFFE0006F04000
KC_PA = PHYS_BASE + (VMA2_VIRT_BASE - VIRT_BASE)
DT_PA = REGION_PA + 0x8200000
BA_PA = REGION_PA + 0x8280000
TOP_KD = REGION_PA + 0x8400000
# XNU writes its first page tables just above TOP_KD with the MMU off, so no dirty cache line may remain there.
CLEAN_SIZE = TOP_KD - REGION_PA + 0x400000
MEM_SIZE = 0x1BC000000
FB_SIZE = 4 * 1024 * 1024
KERNEL_ENTRY_VA = 0xFFFFFE0009ED0480

RTC_IO_OFFSET = ARM_IO_SIZE  # child address of the RTC page, just past the device window
RTC_SIZE = 0x4000

PAYLOAD_MAGIC = 0x444C59504D4C414D
HANDOFF_MAGIC = 0x46444E484D4C414D
FORMAT_VERSION = 1
MAX_SEGMENTS = 8
HEADER = struct.Struct("<QII10Q")
SEGMENT = struct.Struct("<3Q")
HEADER_SIZE = HEADER.size + MAX_SEGMENTS * SEGMENT.size
ALIGN = 4096

# XNU programs TCR_EL1.IPS = 0b010 (40-bit physical addresses). Altra DRAM and MMIO need up to 46 bits, and
# Neoverse N1 supports 48 (IPS = 0b101). The kernel compares TCR_EL1 with the two stored copies.
PA48_PATCHES = (
    (0xFFFFFE0009ED4290, "<I", 0xF2C00441, 0xF2C004A1),  # movk x1, #0x22 -> #0x25, lsl #32
    (0xFFFFFE00078A4700, "<Q", 0x000800226511A511, 0x000800256511A511),
    (0xFFFFFE00078A4778, "<Q", 0x000800226511A511, 0x000800256511A511),
)


def patch_pa48(kc: bytes) -> bytes:
    """Return kc with 48-bit physical addresses enabled. Raises without a partial result on a mismatch."""
    out = bytearray(kc)
    for va, fmt, old, new in PA48_PATCHES:
        off = va - VMA2_VIRT_BASE
        if off + struct.calcsize(fmt) > len(kc):
            raise ValueError(f"kernelcache too small for the patch at {va:#x}")
        (got,) = struct.unpack_from(fmt, kc, off)
        if got != old:
            raise ValueError(f"unexpected value at {va:#x}: {got:#x} != {old:#x}")
        struct.pack_into(fmt, out, off, new)
    return bytes(out)


def build_stub(work: Path) -> bytes:
    elf, binf = work / "malum_el2_altra.elf", work / "malum_el2_altra.bin"
    subprocess.run(
        ["aarch64-linux-gnu-gcc", "-ffreestanding", "-nostdlib", "-static", "-no-pie", "-Os", "-Wall", "-Wextra",
         "-Werror", "-mcpu=cortex-a76", "-DTARGET_ALTRA", "-Wl,--build-id=none",
         "-Wl,-T," + str(SRC / "malum_el2.ld"), str(SRC / "malum_el2.S"), str(SRC / "malum_el2.c"), "-o", str(elf)],
        check=True)
    subprocess.run(["aarch64-linux-gnu-objcopy", "-O", "binary", str(elf), str(binf)], check=True)
    return binf.read_bytes()


def external_trustcache(raw: bytes) -> bytes:
    """Wrap one raw or IM4P TrustCache (v1 or v2) as the single-module external TrustCache XNU expects."""
    tc = unwrap_im4p(raw) if raw[:1] == b"\x30" else raw
    if len(tc) < 24 or struct.unpack_from("<I", tc)[0] not in (1, 2):
        raise ValueError("not a version 1 or 2 TrustCache")
    return struct.pack("<II", 1, 8) + tc


def build_devicetree(stock: bytes, tc_size: int) -> bytes:
    dt = DeviceTree(stock)
    dt.resolve_placeholders()
    managed = MEM_SIZE - FB_SIZE
    chosen, arm_io = "/device-tree/chosen", "/device-tree/arm-io"

    dt.set_u32("/device-tree", "clock-frequency", CNTFRQ_HZ)
    dt.set("/device-tree", "platform-name", b"vma2macos\0")
    dt.put_u64(chosen, "dram-base", PHYS_BASE)
    dt.put_u64(chosen, "dram-size", managed)
    dt.put(chosen, "random-seed", os.urandom(256))
    dt.put(chosen, "protected-data-access", bytes(4))
    dt.put(chosen, "sepfw-load-at-boot", bytes(4))
    # No SEP or iSC container here. IOKit treats a present property as true even when it is zero.
    dt.nodes["/device-tree/defaults"].pop("has-xart", None)
    dt.nodes["/device-tree/defaults"].pop("force-sep-nonce", None)
    dt.nodes["/device-tree/filesystems-props"].pop("isc_size", None)
    dt.put(chosen, "nvram-proxy-data",
           empty_bank(NVRAMBootSpec(format="chrp-v2", bank_size=0x4000, bank_count=1, common_end=0x2000)))
    for name, value in (("nvram-bank-size", 0x4000), ("nvram-bank-count", 1), ("nvram-current-bank", 0),
                        ("nvram-total-size", 0x4000)):
        dt.set_u32(chosen, name, value)
    dt.set("/device-tree/memory", "reg", struct.pack("<QQ", PHYS_BASE, managed))
    dt.put(chosen + "/memory-map", "TrustCache", struct.pack("<QQ", PHYS_BASE, tc_size))
    dt.put(chosen + "/memory-map", "Framebuffer", struct.pack("<QQ", PHYS_BASE + managed, FB_SIZE))

    for path in [p for p in dt.children["/device-tree/cpus"] if not p.endswith("/cpu0")]:
        dt.children["/device-tree/cpus"].remove(path)
        del dt.nodes[path]
    for name in ("timebase-frequency", "fixed-frequency"):
        dt.put_u64("/device-tree/cpus/cpu0", name, CNTFRQ_HZ)

    dt.set(arm_io, "ranges", struct.pack("<6Q", 0, ARM_IO_BASE, ARM_IO_SIZE, RTC_IO_OFFSET, RTC_PA, RTC_SIZE))
    dt.set(arm_io + "/uart0", "reg", struct.pack("<QQ", UART_PA - ARM_IO_BASE, 0x1000))
    # Only the boot CPU's redistributor, so XNU's 16-bit affinity match cannot pick another core's.
    dt.set(arm_io + "/gic", "reg", struct.pack("<4Q", GICD_PA - ARM_IO_BASE, 0x10000,
                                             GICR_PA - ARM_IO_BASE, GICR_FRAME_SIZE))
    # bsd_init needs a pl031; Altra has none, so this is a zeroed RAM page outside XNU's memory. It reads as 1970.
    dt.set(arm_io + "/pl031-rtc", "reg", struct.pack("<QQ", RTC_IO_OFFSET, 0x1000))
    for name in ("pcie", "aes", "avp-ctrr", "avp-rtc", "avp-sealed-registers", "gfx", "pl061-buttons", "pvpanic",
                 "iosurface-mapper"):
        dt.children[arm_io].remove(f"{arm_io}/{name}")
        del dt.nodes[f"{arm_io}/{name}"]
    dt.children["/device-tree"].remove("/device-tree/port-virtual-1")
    del dt.nodes["/device-tree/port-virtual-1"]
    return dt.serialize()


def build_boot_args(dt_size: int, extra_args: str) -> bytes:
    managed = MEM_SIZE - FB_SIZE
    ba = bytearray(0x1000)
    struct.pack_into("<HH", ba, 0, 2, 2)
    struct.pack_into("<4Q", ba, 8, VIRT_BASE, PHYS_BASE, managed, TOP_KD)
    struct.pack_into("<6Q", ba, 40, PHYS_BASE + managed, 1, 4096, 1024, 768, 32)  # RAM framebuffer, not displayed
    struct.pack_into("<QI", ba, 0x60, VIRT_BASE + (DT_PA - PHYS_BASE), dt_size)
    cmdline = f"debug=0x14e serial=3 -v -noprogressonce keepsyms=1 -vm_compressor_wk_sw cpus=1 {extra_args}".strip()
    encoded = cmdline.encode("ascii")
    if len(encoded) > 1023:
        raise ValueError(f"boot-args are {len(encoded)} bytes; XNU's CommandLine holds at most 1023 + NUL")
    ba[0x6C:0x6C + len(encoded)] = encoded
    struct.pack_into("<Q", ba, 0x478, managed)
    return bytes(ba)


def pack_payload(segments: list[tuple[int, bytes]]) -> bytes:
    """Serialize header and segments. segments holds (physical address, data)."""
    region_size = PHYS_BASE + MEM_SIZE - REGION_PA
    if not 0 < len(segments) <= MAX_SEGMENTS:
        raise ValueError(f"{len(segments)} segments; the format holds 1 to {MAX_SEGMENTS}")
    end = REGION_PA
    for pa, data in sorted(segments):
        if pa < end or pa + len(data) > TOP_KD:
            raise ValueError(f"segment at {pa:#x} (+{len(data):#x}) overlaps its neighbor or the region end")
        end = pa + len(data)
    header = HEADER.pack(PAYLOAD_MAGIC, FORMAT_VERSION, len(segments), REGION_PA, region_size, CLEAN_SIZE,
                         EL2_PA, HANDOFF_PA, UART_PA, GICD_PA, GICR_PA, BOOT_MPIDR, CNTFRQ_HZ)
    table, body = bytearray(), bytearray()
    for pa, data in segments:
        body += bytes(-len(body) % ALIGN)
        table += SEGMENT.pack(ALIGN + len(body), pa, len(data))
        body += data
    return (header + table).ljust(ALIGN, b"\0") + bytes(body)


def build_handoff() -> bytes:
    entry_pa = KC_PA + (KERNEL_ENTRY_VA - VMA2_VIRT_BASE)
    return struct.pack("<QIIQQQ", HANDOFF_MAGIC, FORMAT_VERSION, 0, UART_PA, entry_pa, BA_PA)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--kernelcache", type=Path, default=WORK / "vma2_arm64_e.img",
                    help="output of inject_el1_shim.py, without the Pi 5 kexts")
    ap.add_argument("--devicetree", type=Path, default=DOWNLOADS / "DeviceTree.vma2macosap.bin")
    ap.add_argument("--trustcache", type=Path, required=True, help="raw or IM4P TrustCache")
    ap.add_argument("--extra-args", default="", help="extra XNU boot-args")
    ap.add_argument("--out", type=Path, default=WORK / "payload.bin")
    args = ap.parse_args()

    tc = external_trustcache(args.trustcache.read_bytes())
    dt = build_devicetree(args.devicetree.read_bytes(), len(tc))
    payload = pack_payload([
        (RTC_PA, bytes(RTC_SIZE)),
        (HANDOFF_PA, build_handoff()),
        (EL2_PA, build_stub(args.out.parent)),
        (PHYS_BASE, tc),
        (KC_PA, patch_pa48(args.kernelcache.read_bytes())),
        (DT_PA, dt),
        (BA_PA, build_boot_args(len(dt), args.extra_args)),
    ])
    tmp = args.out.with_name(args.out.name + ".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, args.out)
    print(f"[ALTRA] {args.out}: {len(payload):,} B, XNU memory {PHYS_BASE:#x} +{MEM_SIZE - FB_SIZE:#x}")


if __name__ == "__main__":
    main()
