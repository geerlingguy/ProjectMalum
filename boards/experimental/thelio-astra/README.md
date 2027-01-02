# System76 Thelio Astra

Experimental. macOS 27.2.1's Base System starts to a root shell on the serial console, with up to 128 cores and 256 GiB, from an NVMe drive that stays write-protected. `reboot` works.
With [writing](#writing-to-the-drive) allowed, an installed macOS 27.2.1 starts, too, and its background programs run. The clock is right, 9 seconds slow. [USB](#usb) devices are found, and the [network](#network) port and the [SFP28](#sfp28) ports work. There is no picture yet. Most setups were started only once, on 2026-12-31;
two starts before them, set up differently, didn't get to a shell ([below](#what-it-looks-like)).

The loader, the EL2 stub and the packer are made from the parts that start macOS on this machine in [macos-on-ampere](https://github.com/geerlingguy/macos-on-ampere). What this board shares with others
that have an Ampere Altra is in [`drivers/experimental/altra/`](../../../drivers/experimental/altra/README.md).

| | |
|---|---|
| For | Thelio Astra with an Ampere Altra Max with 128 cores, all of which macOS gets, and 512 GB |
| Serial console | The BMC's serial over LAN, 115,200 baud 8N1 |
| Needs | Linux on another drive, for the steps below and as the way back |

**Nothing on the macOS drive is changed.** macOS sees a write-protected drive, and besides that the driver only sends commands on a short list to it
([`nvme_read_only.hpp`](../../../core/kext/nvme_read_only.hpp)). Other drives are left alone. [Writing](#writing-to-the-drive) can be allowed for one drive.

## Build

Describe the machine first, on it, in Linux, in a copy of this repository. `lspci -D | grep -i nvme` lists the drives; take the one with the Base System on it:

```bash
sudo python3 drivers/experimental/altra/boot/altra_machine.py --nvme 0000:01:00.0 > machine.json
```

Without `--nvme` the kernel starts and waits for a disk. Do this again if a card or the firmware changes. The loader refuses a payload that doesn't fit the machine, and the driver a
root port that isn't the one in the file.

The rest can be done anywhere. Apple's files first, as in [core/kernel/README.md](../../../core/kernel/README.md): `build/work/vma2_arm64_e.img`, the translated kernel with the EL1
shim, and `DeviceTree.vma2macosap.bin`. Then, in the top folder:

```bash
mkdir -p build/work/thelio-astra
mv machine.json build/work/thelio-astra/
python3 core/kext/build_malum_kext.py --board thelio-astra --experimental \
    --kc-out build/work/thelio-astra/kernel.img
python3 core/kernel/fetch_macos27_rootfs.py --groups trustcaches basesystem --out build/work/thelio-astra
python3 boards/experimental/thelio-astra/boot/pack_thelio_astra.py --volume F8F791DE-D5B6-45E2-8E34-CA058F274722 \
    --trustcache build/work/thelio-astra/022-22150-178.dmg.aea.trustcache
boards/experimental/thelio-astra/boot/build_loader.sh
```

The Base System is what Apple's installer runs in. `022-22150-178.dmg`, which `fetch_macos27_rootfs.py` gets, is a disk image with one APFS partition; copy that partition's content to a
partition of the same type on the NVMe drive. `--volume` is the UUID of its volume, and `--trustcache` its list of programs that may run. Without
`--volume` the kernel takes the first volume with the role System.

That makes `payload.bin` and `MalumAltra.efi` in `build/work/thelio-astra/`. Apple's kernel is in the payload, so don't give it to others.

## Start

Copy both files to `EFI/malum/` on the EFI partition of the Linux drive, and add the loader to UEFI's list once, without changing the order (here the partition is
`/dev/nvme1n1p1`):

```bash
sudo efibootmgr --create-only --disk /dev/nvme1n1 --part 1 --label Malum --loader '\EFI\malum\MalumAltra.efi'
```

`sudo efibootmgr --bootnext` with the number that this shows starts it at the next restart only. After that, or if the machine is switched off and on, Linux is back.

## USB

macOS found all 13 devices and hubs that Linux shows, in one start on 2026-12-31, within about 28 seconds: two hubs at 5 Gb/s, a USB Ethernet adapter, a keyboard and a mouse
receiver among them. The drivers for keyboard and receiver started, but nobody typed. The Base System has no network interface for the Ethernet adapter.

Describe the machine with the USB controller, too (`lspci -D | grep -i xhci`), and make the kernel and the payload for it:

```bash
sudo python3 drivers/experimental/altra/boot/altra_machine.py --nvme 0000:01:00.0 --usb 0003:04:00.0 > machine.json
```

Add `--apple-usb-coherent --build-dir build/work/thelio-astra/kext` to `build_malum_kext.py`, and `--usb-layout build/work/thelio-astra/kext/apple_usb.json` to
`pack_thelio_astra.py`. Apple's driver then has the controller to itself:

```text
[MALUM-AUSB] xHCI 1.1, id=0x30421b21
```

## Network

The built-in Intel I210 works with Apple's driver, in one start of an installed macOS with 128 cores on 2027-01-01, for about 12 minutes. It got its address by DHCP, at 1 Gb/s.

| Test, with another computer | Result |
|---|---|
| 100 pings | none lost, 0.86 ms on average |
| 10 GB in, to the drive | 711 Mb/s, checksum right |
| 10 GB out, from the drive | 738 Mb/s, checksum right |
| 3 GB from memory to memory | 936 Mb/s in, 723 Mb/s out |
| The same in both directions at once | 915 Mb/s in, 676 Mb/s out |

Why sending is slower isn't known. Receiving takes about one and a half cores. Sleep and pulling the cable weren't tried. `configd` and `audiomxd` stayed busy during the whole test, and the
reason isn't known; WindowServer crashed again and again, probably because there is no picture.

It needs USB as above, and an installed macOS with [writing](#writing-to-the-drive) allowed: the driver runs in user space and needs macOS's background programs, which a shell with `-s` doesn't start. Add the port to the machine's file (`lspci -D | grep I210`):

```bash
sudo python3 drivers/experimental/altra/boot/altra_machine.py --nvme 0000:01:00.0 --usb 0003:04:00.0 --i210 0003:05:00.0 > machine.json
```

The packer does the rest. The driver says so once macOS has found the port:

```text
[MALUM-I210] ready for Apple's driver
```

## SFP28

Both SFP28 ports work in an installed macOS 27.2.1 with 128 cores, tried in one start on 2027-01-01. The one with a cable got its address by DHCP over a 10 Gb/s switch; the other one, without a cable, shows as inactive.

| `iperf3`, 10 seconds, MTU 1500, two rounds | Sending | Receiving |
|---|---|---|
| One direction at a time | 9.40 and 9.36 Gb/s | 9.41 and 9.33 Gb/s |
| Both at once | 9.03 and 7.76 Gb/s | 8.88 and 9.23 Gb/s |
| Both at once, 4 streams each | 8.98 and 9.05 Gb/s | 8.76 and 9.01 Gb/s |

10 GB each way, to and from a computer with 1 Gb/s, arrived with the right SHA-256. With 4 streams, 4 frames were dropped because the transmit ring was full. Why sending fell to 7.76 Gb/s once is unknown. 25 Gb/s hasn't been tried.

Add one or both ports to the machine's file (`lspci -D | grep BCM57414`). Linux's log since its start has to be there, as it says where UEFI put their registers:

```bash
sudo python3 drivers/experimental/altra/boot/altra_machine.py --nvme 0000:01:00.0 --sfp 0002:03:00.0,0002:03:00.1 > machine.json
```

macOS then has the interfaces `bnxt0` and `bnxt1`. The boot-arg `malum_sfp=0` leaves the ports alone. Don't reset the PCI bus of the ports in Linux: the chip was gone until the next power cycle.

## Graphics card

Not tried on the machine yet, and there is no display to draw on. The driver of a card comes as an add-on in the kernel's [add-on slot](../../../core/kext/addon_slot.h). Add the card to the machine's file
(`lspci -D | grep -i vga`), while Linux's log since its start is still there:

```bash
sudo python3 drivers/experimental/altra/boot/altra_machine.py --nvme 0000:01:00.0 --card 0004:03:00.0 > machine.json
```

With an add-on in the slot, the kernel says `[MALUM-CARD] starting the add-on with a card`. [What the add-on gets](../../../drivers/experimental/altra/README.md) is the same for every card.

## What it looks like

After about two minutes (shortened, from a start with `--cpus 32`):

```text
Malum for Ampere Altra
leaving UEFI
[ALTRA-EL2] macOS 27.2.1 (26B131) midr=0x00000000413fd0c1 mpidr=0x0000000081120000 cntfrq=0x00000000017d7840
[ALTRA-EL2] interrupt controller redistributors=0x0000000000000080 ours=0x0000000000000024
[ALTRA-EL2] caches on tables=0x000000000000000d
[ALTRA-EL2] kernel entry=0x0000080105ed0480 ram=0x0000080102f04000 end=0x0000084102f04000
Darwin Kernel Version 27.2.0: Wed Oct 14 23:44:09 PDT 2026; root:xnu-13432.41.4~25/RELEASE_ARM64_VMAPPLE
[MALUM-ALTRA] System76 Thelio Astra
[MALUM-NVME] Online! PCIe1 Gen3 x1 1179:011a 'KXG60ZNV1T02 TOSHIBA' fw=AGGA4104 2000409264 blks x 512B (976762 MiB) TRIM=0 HMB=0/0 SMART=1 temp=34C
BSD root: disk4s1, major 1, minor 14
*** Single-user boot ***
Root device is mounted read-only
-sh-3.2# mount
/dev/disk4s1 on / (apfs, sealed, local, read-only, journaled)
devfs on /dev (devfs, local, nobrowse)
-sh-3.2# sysctl hw.ncpu hw.activecpu hw.memsize
hw.ncpu: 32
hw.activecpu: 32
hw.memsize: 274877906944
-sh-3.2# reboot
[MALUM-NVME] shutdown notification complete in 9 ms (CSTS=0x00000009 RTD3E=500000 us limit=1000 ms)
[ALTRA-EL2] restart
```

## More than 32 cores

Apple's kernel is built for 32. For more, the packer changes it ([`altra_cpus.py`](../../../drivers/experimental/altra/boot/altra_cpus.py), and [`altra_psets.py`](../../../drivers/experimental/altra/boot/altra_psets.py) above 64,
and [`altra_tickets.py`](../../../drivers/experimental/altra/boot/altra_tickets.py) above 126). Without `--cpus` macOS gets all 128;
`--cpus 32` leaves the kernel as it is.

Tested with the Base System and a write-protected drive, on 2026-12-31:

| Cores | Starts | Busy loops for 30 s, one for each core | Checksums, two jobs for each core |
|---|---|---|---|
| 64 | 1 | 63.9 cores' worth of time | 51 GB in memory: right |
| 96 | 1 | 93.3 | 77 GB in memory and 34,276 files: right |
| 126 | 3 | 121.2, 125.2 and 125.1 | 101 GB in memory and 34,276 files: right |
| 128 | 1 | about 123 | 102 GB in memory and 34,276 files: right |

More cores don't make everything faster: the jobs in memory got through about 5 GB/s with 64 cores and 1.4 GB/s with 126.

An installed macOS has been started once with 126 cores and once with 128, with [writing](#writing-to-the-drive) on, for about five minutes each. It did the test described there, and one process
for each core, all at once, wrote 32 MiB and 20 small files. All checksums were right, also under another kernel, and all volumes were without errors.

## Writing to the drive

An installed macOS needs it. **It has worked in four starts of 5 to 12 minutes, with 32, 126 and 128 cores.** A mistake in the driver could damage everything on that drive, so have a copy of what's on it.

`lsblk -d -o NAME,SERIAL,MODEL` shows the serial numbers. Describe the machine again with the drive's own, and make the payload again:

```bash
sudo python3 drivers/experimental/altra/boot/altra_machine.py --nvme 0000:01:00.0 --allow-writes SERIAL > machine.json
```

The kernel asks the drive for its serial number, too, and only writes if it's the same. The number is then in `machine.json` and `payload.bin`. The packer leaves
`-s` out, so `launchd` starts all of macOS.

In the first start a program on the installed macOS wrote 1 GiB and 2,000 small files, emptied the file cache and read them back. All checksums were right, and again
later under another kernel. A read-only check of all volumes found no errors before or after. From the serial console (shortened):

```text
[MALUM-NVME] writing is on: this is the drive that may change
[MALUM-NVME] Online! PCIe1 Gen3 x1 1179:011a 'KXG60ZNV1T02 TOSHIBA' fw=AGGA4104 2000409264 blks x 512B (976762 MiB) TRIM=1 HMB=0/0 SMART=1 temp=36C
[WRITE-TEST] ProductVersion:		27.2.1
[WRITE-TEST] hw.ncpu: 32
[WRITE-TEST] PASS: 1 GiB and 2000 small files, all 2001 checksums right after sync and purge
[WRITE-TEST] 305 s after the start: shutdown -r now
[MALUM-NVME] shutdown notification complete in 13 ms (CSTS=0x00000009 RTD3E=500000 us limit=1000 ms)
[ALTRA-EL2] restart
```

What doesn't work from a write-protected drive:

| Started from | `launchd` stopped because |
|---|---|
| The Base System without `-s` in the boot-args (the packer adds it) | it couldn't add a volume for swap |
| An installed macOS | it couldn't mount the Preboot volume (error 13), and there was no shell |
