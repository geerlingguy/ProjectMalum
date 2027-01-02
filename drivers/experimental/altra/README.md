# Ampere Altra

What the machines with Ampere's Altra and Altra Max share. So far it is enough for a kernel that prints to the serial console, on up to 128 cores, and
for an NVMe drive.

| File | What it does |
|---|---|
| `malum_platform.hpp` | How devices reach memory. There are no addresses in it: they come from ACPI |
| `altra_entry.cpp`, `altra_board.hpp` | Where our code starts in the kernel. It calls the board's own file in `kext/`, which starts and stops the drivers |
| `nvme_altra.cpp`, `pci_altra.hpp` | The chip's part of core's NVMe driver, read-only unless `altra_machine.py --allow-writes` got the drive's serial number. It uses the link and the addresses as UEFI leaves them, and asks the drive instead of waiting for an interrupt |
| `usb_altra.cpp`, `usb_bridge_altra.hpp` | Gives an xHCI controller to Apple's own USB driver ([how](../../../docs/APPLE-USB-STACK.md)). Only if the kernel and the payload are made for it |
| `i210_altra.cpp`, `i210_altra.hpp`, `i210_function_altra.hpp` | Gives an Intel I210 network port to Apple's own driver, next to the USB controller. Only if the machine's file has the port |
| `sfp_altra.cpp`, `bnxt.hpp`, `tcp_join.hpp` | The driver for the two SFP28 ports of a Broadcom BCM57414, which macOS has none for. Only if the machine's file has the ports |
| `sfp_list_altra.cpp` | Lists those ports in the I/O Registry, so that macOS gives them a place in System Settings and an address |
| `card_altra.cpp`, `card_altra.hpp` | The board's side of a graphics card: checks it, and starts the add-on with its driver. No card's own code is here |
| `boot_device_altra.cpp` | Tells core's driver that the kernel may start from the drive |
| `boot/altra_machine.py` | Runs on the machine and writes down its addresses, from ACPI and Linux |
| `boot/altra_interrupts.py` | Finds an interrupt that no device uses, in ACPI, for the network port |
| `boot/altra_pack.py` | Makes `payload.bin` for the UEFI loader. Each board has a small script that calls it |
| `boot/altra_boot_data.py` | Where everything goes in memory, Apple's device tree and `boot_args` |
| `boot/altra_kernel.py` | The 11 places that are different in the kernel |
| `boot/altra_cpus.py` | Makes room for 64 cores in the kernel, which is built for 32. Used for more than 32 cores |
| `boot/altra_psets.py` | Makes room for 128, with a second processor set for the cores from 64 on. Used for more than 64 cores |
| `boot/altra_tickets.py` | Lets the kernel's ticket locks count to 256 instead of 128. Used for more than 126 cores. The places are from YeetTeamYT |
| `boot/altra_el2.S`, `altra_el2.c` | The EL2 stub: passes interrupts on, gives the cores numbers that Apple's kernel can use, starts cores, and answers what the kernel asks of a hypervisor |
| `boot/altra_payload.h` | The first bytes of `payload.bin`, which the loader reads |

**Interrupts.** The kernel wants to use the GIC's Group 0, and its timer as an FIQ. On the Altra Group 0 belongs to the firmware at EL3. So every interrupt goes to
the EL2 stub as Group 1, and from there to the kernel through the GIC's virtual CPU interface, in the group that the kernel expects.

**The time.** The kernel expects a PL031 clock, which an Altra doesn't have. Its device tree points at a page of RAM instead, and the loader writes UEFI's time there just before it
leaves UEFI. The kernel reads it once and counts on from there, so it's slow by the seconds in between: 9 on a Thelio Astra, most of them in the loader. A UEFI clock without a time zone is taken as UTC.

**Core numbers.** Apple's kernel tells cores apart by the lowest 16 bits of `MPIDR_EL1`. Those repeat on the Altra. The stub shows each core the number of its
GIC redistributor there. The device tree has the same numbers, and three instructions in the kernel find a redistributor by its number instead of its
affinity. The kernel's SGIs name their target by that number, so they stop at the stub, which sends them to the real one.

**Memory.** The RAM and the devices are above what 40 bits can address, so the kernel gets 48. It gets one block: the start of the largest one, 256 GiB of it or what
`--ram` says. The loader checks that UEFI leaves all of it free.

**DMA.** The PCI Express root ports snoop the processor's caches, but not for requests with the No Snoop bit, so the driver turns that off in the drive. The SMMU is off
when UEFI ends. If one isn't, the driver leaves the drive alone.

**USB.** Apple's driver for PCI xHCI controllers is in the kernel, and Apple's bridge for virtual machines leads to it. `usb_altra.cpp` answers for that bridge's configuration
space, with one controller in it. Its interrupt doesn't arrive, and the reason isn't known. So a thread looks every millisecond if the controller has something, and makes the interrupt pending.

**Network.** macOS has a driver for the I210, `AppleEthernetE1000.dext`, which runs in user space. `i210_altra.cpp` shows the port to it on the same bridge as the USB controller, with
only the PCI Express capability, so that the driver takes the wired interrupt. That is made pending by hand, too: every 0.25 ms while frames flow, and otherwise about every 10 ms. It is one that
no device uses, because the port's own may be the USB controller's as well. XNU gives the driver one physical address for each segment of packet buffers; the boot-arg
`skmem_drv_buf_seg_size=16384` makes a segment as long as a page, because without an IOMMU no more than that is contiguous.

**SFP28.** macOS has no driver for the BCM57414, so this one is our own. Commands to the card's firmware set up one receive and one transmit ring for each port. Frames are copied to and from
fixed buffers: 2048 of 10 KB for receiving, and 4 MB for sending. The card does the checksums and cuts large TCP frames up. No interrupt reaches the kernel, so a thread for each port looks for frames: all
the time for 1 ms after the last one, and otherwise every millisecond, or every 20 ms without a link. The firmware brings the link up by the settings in the card's flash, and the driver asks about it once a second.

XNU has one input thread for each interface, which also sends answers, and with fast traffic both ways it is full. So received TCP frames of a connection that follow each other become one packet of up to
16 KB, if nothing in their headers would be lost. And when 16 or more packets are sent in about a millisecond, a thread of the driver's takes over copying them for the card, until nothing was sent for 1 ms. The
boot-args `malum_sfp_join=0` and `malum_sfp_send=0` turn these off. If macOS forwards packets to another network, joined ones may be too large there; that wasn't tested.

**Graphics cards.** A card's driver isn't part of Malum. It comes as an add-on, which a tool writes into the kernel's [add-on slot](../../../core/kext/addon_slot.h), as on the Raspberry Pi 5. With
`altra_machine.py --card` the add-on also gets the card's place: its configuration space, its BARs and option ROM where UEFI put them, and 768 MiB of RAM below 4 GiB, because some cards can't address the RAM where
the kernel is. The loader checks that UEFI leaves that RAM free, and the kernel maps it cached. Before the add-on starts, `card_altra.cpp` checks that it is the same card at the same addresses and that the SMMU is off.
It turns off No Snoop, wired interrupts and bus mastering in all of the card's functions; the add-on turns bus mastering on when the card is ready for it. In the bridges above the card, also those of a switch on the card, it is turned on, as UEFI can leave it off. If something doesn't fit, the add-on starts without a card.
A card that UEFI gives no addresses, because one of its BARs is too large, isn't possible yet. The boot-arg `malum_addon=0` leaves the card and the add-on alone.

There is no display for an add-on to draw on yet: the members of `struct addon_host` for that are null.

## Where the details come from

| What | From |
|---|---|
| Addresses of the UART, the GIC, PCI Express configuration space and the SMMU; which cores there are | The machine's own ACPI tables (SPCR, MADT, MCFG, IORT), read by `altra_machine.py`. None is in the code |
| Which interrupt no device uses | `_PRT` in the machine's DSDT, and Linux's list of interrupts |
| Where the I210 counts its frames | FreeBSD's `e1000_regs.h` (BSD); only the two addresses |
| The BCM57414's commands, rings and doorbells | FreeBSD's `sys/dev/bnxt/bnxt_en` (Broadcom's own driver, BSD-2-Clause); facts only, the code is new |
| The timer's frequency, and which redistributor belongs to which core | The log of the machine's own Linux |
| Layout of the ACPI tables | ACPI 6.5, Microsoft's SPCR specification, Arm DEN0049 (IORT) |
| UEFI's structures and calls | UEFI Specification 2.10 |
| EL2, the GIC's and the SMMU's registers, PSCI, the SBSA UART | Arm DDI 0487, IHI 0069, IHI 0070, DEN0022 and the Base System Architecture |
| PCI Express capabilities | PCI Express Base Specification |
| That memory has the same address for a device as for the processor, and what No Snoop does | Measured on a Thelio Astra, for [macos-on-ampere](https://github.com/geerlingguy/macos-on-ampere) |
| Memory layout, what the kernel asks of the stub, which memory a new core reads with its caches off | Malum, for the Raspberry Pi 5 |
| The places in the kernel | Found in the kernel of 26B131, for macos-on-ampere |
| Which of the kernel's arrays have one entry for each core, and their sizes | The symbols and DWARF of Apple's Kernel Debug Kit for 26B131, for macos-on-ampere. Nothing of it is here but addresses and sizes |

No code, table or order of steps is from Linux or another GPL driver. Most of this was first written by Claude, an AI model, for macos-on-ampere, whose
owner is the owner of this port, and was sorted and partly written again by Claude for Malum.

## Not there yet

- The drive's interrupt
- Turning cores off, when there are more than 64
- Setting the clock from macOS: it's lost at the next start
- The USB controller's own interrupt, and more than one controller
- A display, and so everything with a picture
- Graphics cards that UEFI gives no addresses
- The network ports' own interrupts
- Page-by-page TLB flushes, which the Raspberry Pi's EL2 stub turns on
- Machines with two processors
