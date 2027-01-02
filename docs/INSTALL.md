# Installing Malum

`malum-install` puts macOS 27.2.1 (26B131) for a Raspberry Pi 5 on an SD card or into an image file. A Mac
(Apple silicon or Intel) or a Linux computer does all of it: it downloads macOS from Apple, builds the kernel and the
disk, and writes the card.

**Use an SD card or an NVMe drive.** That's what we test macOS with. The installer can write an NVMe drive in a USB
enclosure before you move it to the Pi. It can also write a USB drive and warns you before erasing it.
In [one community test](#first-boot-over-ssh), a Pi 5 booted a customized image from a Crucial MX300 SATA SSD
connected over USB. That test used a separate program to write the drive.

The installer follows Pectin's guided installer (github.com/Cosmo/pectin) and is used with its
author's permission.

Sven Guenther's macOS-host image builder (PR #33) contributed the offline APFS role tagger
`apfs_isc.py`, the account's still-image wallpaper and SEP-less launchd overrides in
`macos_account.py`, the measured CPU numbers behind the idle daemon list, and tests for the disk and
partition checks.

This is an experimental port. Use a spare drive and a Pi with nothing on it you need. Read the
[security notes](../README.md#security) first.

## Quick start

On a Mac or on Linux, paste this line into Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/Cam396/ProjectMalum/main/install.sh | bash
```

**The installer is new.** We've used it for one real SD card so far. It ran on the Pi itself, and the Pi then started
from that card alone. Nobody has told us yet how it goes with a card made on a Mac, so please
[tell us](https://github.com/Cam396/ProjectMalum/issues/new) how it goes, good or bad.

**On Linux it's newer still, so treat it as experimental.** Two people have told us that their Pi starts from what it made:
[one](https://github.com/Cam396/ProjectMalum/issues/109) ran v0.3.5 in Raspberry Pi OS on an 8 GB Pi 5, which took about an hour, and [one](https://github.com/Cam396/ProjectMalum/issues/54) on a Linux PC,
which took 30 minutes. We have only started such an image with the kernel coming over the network. It needs Debian 13,
Raspberry Pi OS based on it, or another Linux with `clang`, `liblzfse` and `openssl`. The drive that Linux runs from can't be used: on a Pi that runs Raspberry Pi OS
from its card, give the installer a second card in a USB reader and swap the cards afterwards.

It downloads the current release into `~/Malum`, checks its SHA-256 and starts `malum-install`. That checks your
computer, asks for the drive, a name and an account, shows the whole plan and starts only after you've confirmed it.

- Read the script first: `curl -fsSL https://raw.githubusercontent.com/Cam396/ProjectMalum/main/install.sh | less`
- Pass options to `malum-install`: put them after `bash -s --`, for example `... | bash -s -- --dry-run`.
- Stop with Ctrl-C whenever you like, or lose the network. The same line goes on with what is finished.
- If Apple's command line tools are missing, macOS opens a window to install them. It can be hidden behind the Terminal
  window; its icon in the Dock is a white arrow on blue.
- With a card or a USB drive connected, macOS asks whether Terminal may access files on a removable volume. That's Malum
  looking at the drive, so click Allow. If you clicked "Don't Allow", see [When something fails](#when-something-fails).
- Your computer's password is asked for once: on a Mac right before the disk image is built, on Linux right before macOS
  goes onto the drive, and before that if packages have to be installed. The question waits for you. The Terminal bell,
  on a Mac also a notification, calls you when it's time, and again at the end or after an error.
- The Mac doesn't go to sleep by itself while the installer works. A closed lid still puts it to sleep.
  On Linux the installer doesn't change the sleep settings, so check them first.
- Remove everything: `rm -rf ~/Malum`. That's the downloads and the finished image too, about 60 GB.
  On Linux it's less than 1 GB if you wrote a drive, because macOS goes straight onto it.
  If an install of v0.3.3 or older was stopped while it built the image, use `sudo rm -rf ~/Malum`.
- If the installer was stopped by a power failure or a forced quit, delete `~/Malum` or build a new image: a folder
  with your new account's password or its hash can be left there.
- Don't pass on an image or a drive with your account in it. It holds your password as a hash that can be guessed at, your
  public SSH key and Apple's macOS.

Or use a checkout, which builds from what you have there:

```bash
git clone https://github.com/Cam396/ProjectMalum.git && cd ProjectMalum
./malum-install
```

The answers can also be options:

```bash
./malum-install doctor
./malum-install list-drives
./malum-install --disk disk4 --account cam --ssh-key ~/.ssh/id_ed25519.pub --hostname malum
```

That's the whole install. The Mac needs only the Xcode command line tools, no other computer and nothing from
Homebrew. The first run downloads 25.6 GB from Apple; building the kernel and the image took two minutes on
an M1 with everything downloaded. The Pi's first start is slow, because macOS sets itself up: in our test over the
network it took seven minutes to the desktop. Give it 20 minutes before you call it stuck.

On Linux it's the same, with that computer's own names for the drives (`sdb`, `mmcblk0`). There the download is 13.8 GB
and goes straight to the drive, so the computer itself needs only about 1.5 GB of free space. At 100 Mbit/s that's about 20 minutes, and writing and
checking the card comes on top. The plan shows an estimate; we haven't timed a whole run with a real card yet. `--out` makes an image file
of 28 GiB instead, which any program for writing cards can put on a card of 32 GB or more. On a bigger card the rest
stays empty.

You can also build one base image and write it to several drives, on a Mac or on Linux. Copy it over together with its
`.json` manifest:

```bash
# on the Mac
./malum-install --out ~/malum-base.img --size 28g --account cam --ssh-key ~/.ssh/id_ed25519.pub --hostname malum
gzip -1 -k ~/malum-base.img          # optional; the installer unpacks .gz and .xz

# on Linux
./malum-install doctor --base-image ~/malum-base.img.gz --boot-from-base
./malum-install list-drives
./malum-install --base-image ~/malum-base.img.gz --disk sdb --boot-from-base
```

`--boot-from-base` takes the kernel, armstub and `config.txt` that the Mac put on the base image. Without it
Linux uses its own (section 1). `--base-image` also takes an `http://`, `https://` or `file://` URL. The manifest is looked up next
to it (`<image>.json`, without the `.gz`/`.xz`), or pass `--base-manifest`.

In a terminal, `malum-install` shows its steps with a picture. `--plain` or `NO_COLOR` gives plain text, and scripts
always get that. With VoiceOver on or in a small window there's no picture. Every run in a terminal also writes
everything to `<cache>/logs/<time>-install.log`.

Add `--dry-run` to any command to see every step and every disk it would touch.

**Old Intel (x86_64) apps don't run after the install.** The kernel is ready for Apple's Rosetta 2, but the installer
doesn't add Apple's Rosetta files yet. By hand you copy the Rosetta runtime from your own Mac and the Intel system
libraries out of the macOS download onto the Pi. For correct floating-point results you also patch the translator,
start a kernel that trusts it and translate the system libraries again on a Mac. [ROSETTA.md](ROSETTA.md) has the
steps, what has been tested and how slow it is. Apps for Apple silicon don't need any of this.

## What runs where

| Step | Mac | Linux |
|---|---|---|
| Download macOS and check it, decrypt the images | yes, the whole IPSW | yes, only the parts it needs |
| Build the APFS volumes: System, Data, Preboot, VM, the iSC container, xART role, System+Data group | yes | yes |
| Account, SSH keys, host name, time zone, static IP, the release's Metal bundle | yes | yes |
| Your own Metal bundle (`--metal-bundle`) | yes | no, checking its signature needs a Mac |
| Build the kernel | yes | yes |
| Compose a drive image from a base: new GUIDs, iSC moved to the end, fresh BOOT | yes | yes |
| BOOT with this machine's kernel, armstub, `config.txt`, device trees and `cmdline.txt` | yes | yes |
| Write a drive and read it back | yes | yes |

### How Linux makes the volumes

Linux has no tool of Apple's for this, so Malum brings its own. It was written from Apple's public
"Apple File System Reference" and from what macOS itself writes, without code from other APFS projects:

- `ipsw_stream.py` takes only the parts Malum needs out of the IPSW, 13.8 of 25.6 GB, with range requests. It can't
  check the whole IPSW's SHA-256 that way. Instead it checks every part: the BuildManifest and the decrypted OS and
  SystemOS images against pinned SHA-256 values, everything else against the SHA-384 in that manifest.
- `aea.py` decrypts the images while they arrive, in pieces of 256 MB that are each authenticated.
- `linux_build.py` writes the three images behind one another into the APFS partition and reads them back. Then
  `apfs_write.py` makes the container around them. System stays where it is, and Preboot's cryptex files point into the
  other two images, so nothing is stored twice.
- The partition table is written last. If the network or the power goes before that, the drive has no table and the Pi
  doesn't start from it. The same command goes on with the last finished piece; it reads back what was there first.

On a drive over 1.3 TB, macOS gets the first 1.3 TB and the rest stays empty.

### What composing does

`install_compose.py` turns a base image into an image for one drive:

- copies the APFS container to the same offset and moves the 2 GiB iSC container to the end of the
  drive. APFS addresses are relative to the container, so the bytes don't change;
- gives the disk and all three partitions new GUIDs, so two drives from one base don't share a
  `root=PARTUUID=`. `--keep-guids` keeps the base's;
- writes BOOT as FAT32 in Python (`fat32.py`, no mounting, no root) with the kernel, armstub,
  `config.txt`, device trees, a `cmdline.txt` naming the new APFS partition, the receipt and
  `.metadata_never_index`, which keeps Spotlight from indexing BOOT when it is mounted.
  `--boot-from-base` reuses the base image's boot files instead of `--kernel`/`--armstub`/`--config`;
- reads it all back: GPT, BOOT contents, both containers and the xART role.

The APFS container keeps the base image's size. On a bigger drive the rest is free space between it
and the iSC container. Growing the container on the Pi hasn't been tried. A 28g base (30.1 GB)
fits every drive the installer accepts and leaves about 10 GB free inside APFS. The base must be
no bigger than the drive.

## What you need

On the Mac:

- The Xcode command line tools (`xcode-select --install`). The installer uses the system
  `/usr/bin/python3`, `aea`, `openssl`, `curl`, `hdiutil`, `diskutil`, `newfs_msdos` and `clang`, and
  stops if one is missing. It links the kernel's own parts with `core/kernel/elflink.py`, because Apple's
  linker can't write ELF. Nothing from Homebrew or pip.
- macOS 26.6.2 or 27.4 beta, to be on the safe side. The installer has run completely on 27.4 beta (a real Mac, onto a
  disk image) and on 26.6.2 (a virtual Mac, onto a virtual USB drive, with every question answered in Terminal). Older
  versions haven't been tried yet. A real SD card has been written once, by macOS 27.2.1 on a Pi that runs Malum. The Pi
  then started from that card alone and reached the desktop. Its NVMe drive has Malum on it too, so we switched that off
  in software first ([why](STATUS.md#known-problems)).
- Apple silicon or an Intel processor. Everything for the Pi is compiled for the Pi's processor, so the steps are the
  same on both; an Intel Mac only gets its own copy of the small program that groups System and Data. On an Intel
  laptop with macOS 26.7.3 (not one of Apple's) the installer ran completely, onto a disk image. **No Pi has started from
  an image made on Intel yet, and nobody has tried one of Apple's Intel Macs.** If its built-in card slot isn't offered,
  use a USB card reader.
- About 100 GB free: 25.6 GB for the IPSW, up to 40 GB while the images are decrypted (17 GB stay) and up to
  30 GB for the built disk.
- Network access. Apple's key server provides the image keys even if you already have the IPSW.
- `sudo`. The build mounts and edits disk images as root.

On Linux:

- python3 3.9 or newer, standard library only, with `clang`, `liblzfse1`, `openssl` and `util-linux` (Debian's names).
  `install.sh` installs them; `./malum-install doctor` names what is missing. `sudo` to write a drive.
  The oldest `clang` we've built the kernel with is 14, the one in Debian 12 and the Raspberry Pi OS based on it
  (`./malum-install doctor` checks yours).
- About 1.5 GB of free space for a drive, about 20 GB more for an image file.
- Network access: 13.8 GB from Apple, and Apple's key server.
- With `--base-image`: free space for one composed image's data, about 18 GB, plus the unpacked base if it came packed
  or by URL, and a kernel and armstub (next section) unless you use `--boot-from-base`. It needs no `clang` or `liblzfse1`.

Both:

- A Raspberry Pi 5 with 8 GB of memory. [Other sizes](STATUS.md#raspberry-pi-hardware)
- For a drive install, a drive sold as 32 GB or more, with 512-byte sectors. Such cards often hold a little less;
  the exact limit is 28 GiB (30.1 GB).

## 1. Building the kernel by hand

**You can skip this section.** Without `--base-image`, `malum-install` builds the kernel from its own checkout and the IPSW, and
uses the armstub that comes with the checkout (`boards/raspberry-pi-5/boot/rpi5/`, with its source revision, SHA-256 and
licences; a test rebuilds it and compares). It takes:

- `--console debug` for a serial console on the 3-pin debug connector instead of GPIO14/15.
- `--mem-gb 3|7|15` gives macOS a fixed amount of RAM, for 4, 8 or 16 GB boards. Without it the Pi finds the
  amount at startup. It uses 7 GiB if the firmware's information isn't clear, or if the firmware keeps something in
  memory that another size needs. A 4 GB board can't start with 7 GiB, so try `--mem-gb 3` there if it doesn't
  start. [Which boards were tested](STATUS.md#raspberry-pi-hardware)
- `--boot-args "..."` for more XNU boot-args. They're added to `malum_pi5=1 malum_sdhci_rw=1 fips_mode=4`; a word
  with the same name replaces the default.
- `--kernel PATH` and `--armstub PATH` for your own kernel instead.

For your own kernel, or on Linux with `--base-image`, you need an `aarch64-linux-gnu` toolchain (a Raspberry Pi running Raspberry
Pi OS works). Follow
[core/kernel/README.md](../core/kernel/README.md#preparing-the-kernelcache-from-a-local-ipsw), steps
1 to 3 and 5. Then pack the kernel without `--root-dev` and without `-s`:

```bash
python3 boards/raspberry-pi-5/boot/malum_pack.py --trustcaches "$(ls build/macos27-rootfs/*.trustcache | paste -sd, -)" \
  --extra-args "malum_pi5=1 malum_sdhci_rw=1 fips_mode=4"
```

`malum_sdhci_rw=1` lets macOS write to an SD card. The SD driver is read-only without it, and `cmdline.txt` can't turn it
on later, so an install on an SD card needs it packed in. `fips_mode=4` skips the self-test of Apple's crypto library in
every program that starts. Add `malum_hdmi_audio=1` if you want HDMI sound.

An NVMe drive runs at PCIe Gen 2. For Gen 3, which Raspberry Pi doesn't certify, add `dtparam=pciex1_gen=3` to
`config.txt` or `pi5_pcie_gen=3` to `--extra-args`. For the graphics desktop, add the Metal
plug-in to the trust cache as described in step 4 there, and pass the bundle to the Mac build with
`--metal-bundle`.

The kernel finds its root volume from `root=PARTUUID=` in `cmdline.txt` on the BOOT partition. A
kernel packed with `--root-dev system` ignores that line and picks the first System volume it sees.
The installer warns about this.

The installer looks for these in `build/work/` (or pass `--kernel` and `--armstub`):

- `kernel_2712_macos27.img`
- `malum-24mhz.bin`
- `malum-24mhz-notices.txt`

Build them from the same commit as the checkout that runs the installer: it refuses an armstub whose notices
file differs from the checkout's.

`python3 boards/raspberry-pi-5/installer/metal_plugin.py fetch` downloads the released Metal plug-in, checks it and prints its path.
It's the one the installer uses, so a kernel for a base image has to trust the same file.

## 2. What a run does

On the Mac without `--base-image`:

1. Downloads the 26B131 IPSW into the cache (`build/install` by default; change it with `--cache`)
   and checks its SHA-256 and its BuildManifest. An interrupted download resumes. `--ipsw PATH` uses
   an IPSW you already have.
2. Decrypts the OS, SystemOS and AppOS images with `/usr/bin/aea` and checks each against a pinned
   SHA-256.
3. Downloads the Metal plug-in, which draws the desktop on the Pi's GPU, from this project's release (20 MB) and
   checks its SHA-256. `--metal-bundle PATH` uses one you built (see [malum-metal](../drivers/v3d71/metal/README.md)),
   `--no-metal-bundle` leaves it out. The installer then turns off WindowServer, the part of macOS that draws the
   desktop, on the new drive.
4. Builds the kernel: translates the kernelcache from the IPSW, adds the shim and drivers from this checkout and
   packs it with the trust caches and the plug-in's code hashes (log in `<cache>/logs/`).
5. Fetches the five Pi 5 device trees from raspberrypi/firmware at a pinned commit and checks
   their SHA-256.
6. Stages BOOT: the kernel as `kernel_2712.img`, the armstub and its notices, `config.txt` from
   `boards/raspberry-pi-5/config/pi5-usb.txt` (change it with `--config`) and the device trees. It downloads the Wi-Fi and
   Bluetooth firmware that Raspberry Pi OS uses (0.7 MB, pinned commits and SHA-256s) and writes it
   into the staged kernel. See [Wi-Fi and Bluetooth](#wi-fi-and-bluetooth).
7. Builds the disk image with `sudo` and `boards/raspberry-pi-5/installer/build_nvme_image.py` (log in
   `<cache>/logs/`). This sets the xART volume role and the System+Data volume group on the Mac, so
   the Pi needs no single-user pass. It writes the first partition as FAT32 `BOOT` (`fat32.py`) with the
   staged files and writes `cmdline.txt` with `root=PARTUUID=` set to the new APFS partition.
8. For `--out`, hashes the image and writes `<image>.json`, the manifest that `--base-image` needs.
9. For a drive, writes the image, reads it back and ejects the drive.
10. Writes a receipt to `<cache>/receipts/` and to `BOOT/malum-install.json`.

On Linux without `--base-image`, steps 1, 2, 7 and 9 are different: `install_linux.py` first takes the kernelcache,
DeviceTree and trust caches out of the IPSW on Apple's server, then does steps 3 to 6, and `linux_build.py` puts macOS
straight onto the drive or into the image file ([how](#how-linux-makes-the-volumes)). `sudo` is only used to open the
drive.

With `--base-image`, on a Mac or on Linux: check the base (size, SHA-256 once,
layout, xART role, System+Data group), fetch the device trees, stage BOOT, compose, then steps 8 to 10.

## Wi-Fi and Bluetooth

Both work from macOS itself: join a network from the Wi-Fi menu or System Settings, pair a device in
Bluetooth settings. They need firmware that isn't part of this project, so the installer fetches it:

- By default from Raspberry Pi's `firmware-nonfree` and `bluez-firmware` repositories. If that fails,
  the installer says so and goes on. The Pi then starts normally with Wi-Fi and Bluetooth off, and
  running the same command again adds them.
- `--radio-firmware DIR` takes the files from a directory: `brcmfmac43455-sdio.bin`, `.txt`,
  `.clm_blob` and `BCM4345C0.hcd`. They must be the same versions.
- `--no-radio-firmware` leaves them out.

With `--boot-from-base` the kernel comes from the base image, with the firmware that was put in when it was
built. The files keep their vendor's licence, see [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## Accounts and SSH

With `--base-image` these options are an error (exit 2): they change what's
inside APFS, so pass them when you build the base.

`--account NAME` creates an administrator (uid 501) and skips Setup Assistant. Without it, the installer
asks for a name. It asks for the password twice and never prints it. For scripts, `--password-file PATH` reads the first line
of a file, and `--password-file -` reads it from stdin. The password is never stored in the receipt,
the manifest, the logs or the JSON output. The installer stages a salted hash in a private directory under
the cache and removes it when the build ends.

`--auto-login` signs the account in at startup. This stores a recoverable copy of the password on
the drive (`/etc/kcpassword`), so anyone with the drive can sign in. Leave it off unless the Pi is
yours alone. It only matters with the graphics desktop.

`--ssh-key PATH` adds an OpenSSH public key for the account and turns on Remote Login. `--root-ssh-key
PATH` does the same for root. Without either, SSH stays off.

`--hostname`, `--timezone`, `--ip`, `--ntp-server` and `--no-ntp` are passed to
`build_nvme_image.py`. See [core/kernel/README.md](../core/kernel/README.md#full-macos-on-the-nvme-ssd)
for what they do and for the other changes the build makes to the system.

## Which drives can be written

`list-drives` shows the drives the installer accepts and why it refuses the others. Every platform
needs a whole disk that's writable, uses 512-byte sectors, holds at least 28 GiB (sold as 32 GB), and doesn't hold the
running system, the cache, the IPSW or the base image.

On macOS it also has to be a physical disk, not a disk image or APFS container, and external or the
Mac's built-in SD card reader.

On Linux (from `lsblk -J -b` and `/sys/block`) it also has to be:

- on a USB bus (sticks, card readers, NVMe enclosures), or an SD card in a built-in reader
  (`mmcblkN` whose `device/type` is `SD`). Internal NVMe, SATA, eMMC and virtual disks are refused.
- not in use as swap, LVM, RAID or dm-crypt, and not mounted, except below `/media` or `/run/media`, where desktops
  mount a drive by themselves. The installer unmounts those after you confirmed the erasing. Anything else you unmount
  yourself.

Before erasing, the installer shows the model, size and current partitions and waits for you to
type `ERASE <disk>`. Scripts pass `--confirm-erase <disk>` (the older `--confirm "ERASE diskN"` still
works). `--yes` never confirms an erase.

The write runs as root through `sudo` and drops back to your user right after opening the disk. It
checks that the disk is still the same one (size and a fingerprint of model, serial, bus and more)
before and after unmounting and again after opening it. On Linux it also opens the disk with
`O_EXCL`, which fails if anything has it mounted, and checks that `/dev/<disk>` is the device
`lsblk` described. It writes only the parts of the image that hold data, plus both partition tables,
the whole BOOT partition and the APFS checkpoint areas. A block that APFS uses may be all zeros and
so a hole in the image; the installer reads APFS's free-space bitmaps and writes those blocks too, so
that old data doesn't show up inside a file. If it can't read a container's bitmaps, it says so and
writes that whole partition. It writes the primary partition table last,
so a drive whose write was interrupted has no valid primary table and won't boot. On Linux it
drops the page cache before reading back, so the check reads the drive. If the read-back fails, both
partition tables are cleared again. `--skip-verify` skips the
read-back. `--keep-image` keeps the work image in the cache after writing.

A local packed base goes straight into the `--out` image, and its SHA-256 is known only at the end; if
it's wrong the image is deleted. With `--disk` or `--boot-from-base` the base is unpacked into the cache
and checked first, and stays there for the next run.

## Resuming and cleaning up

Every finished download and decrypted image gets a `.verified` stamp (size, mtime, inode, digest),
so a rerun doesn't hash it again. A built or composed image gets a manifest with the inputs it was
made from: kernel, armstub, config, device trees, options, base image, installer code. Running the
same command again reuses an image whose inputs match and only does what's left, such as writing the
drive. `--rebuild` builds it again. An unfinished `<out>.malum-partial` from a crash is removed and
started over.

`--out` never replaces a file it didn't build from the same inputs (exit 10). Remove it or pick
another path.

`--clean` removes `<cache>/work`, `<cache>/logs` and partial downloads before the run.
`--clean all` also removes the IPSW, the images, the device trees and unpacked base images. Receipts
stay. Without a target, `--clean` (or `malum-install clean`) cleans and stops. It honours
`--dry-run`.

## For scripts and agents

Run `doctor` first, then the install with `--json --non-interactive`:

```bash
./malum-install doctor --json --base-image base.img.gz --boot-from-base
./malum-install --json --non-interactive --base-image base.img.gz --disk sdb --boot-from-base --dry-run
./malum-install --json --non-interactive --base-image base.img.gz --disk sdb --boot-from-base --confirm-erase sdb
```

- `--non-interactive` never prompts. It's implied by `--json` and when stdin isn't a terminal. A
  missing input stops the run with exit 2 and the flag to pass in `hint`: `--out FILE or --disk
  DISK`, `--confirm-erase sdb`, `--password-file PATH`, `--base-image PATH|URL`.
- `--dry-run` runs every check, then lists the plan, the disks it would touch and, under `requires`,
  the flags the real run still needs.
- Non-interactive runs use `sudo -n`. If sudo would ask for a password, the run stops before doing
  anything (exit 3). Run `sudo -v` in a terminal first or allow sudo without a password.
- `--yes` only skips the "Continue?" question a terminal run asks.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | done, or nothing left to do |
| 1 | unexpected error (a bug); the traceback goes to stderr |
| 2 | usage: a bad or missing option; `hint` names the flag |
| 3 | preflight: host, tools, free space, sudo, kernel or armstub, cache busy |
| 4 | download or verification: IPSW, images, device trees, base image |
| 5 | building or composing the image |
| 6 | writing the drive or reading it back |
| 10 | refused for safety: drive not allowed, confirmation mismatch, drive changed, `--out` exists |
| 130 | interrupted |

`doctor` exits 0 when nothing failed (warnings are fine) and 3 otherwise.

### JSON events

With `--json`, stdout carries only JSON objects, one per line. Human text and tracebacks go to
stderr. Every object has:

| Field | Type | |
|---|---|---|
| `v` | int | schema version, 1 |
| `t` | float | Unix time |
| `step` | string | `ipsw`, `images`, `boot`, `build`, `hash`, `base`, `compose`, `write`, `verify`, `eject`, `clean`, `doctor.<check>`, `result`, ... |
| `status` | string | `planned`, `start`, `progress`, `info`, `warning`, `done`, `skipped`, `failed`; `ok` or `failed` on the result |
| `pct` | int or null | 0 to 100 |
| `message` | string | one line for a human |

`progress` events add `done` and `total` (bytes). Some events add a `data` object. The last line is
always the result, also after a usage error or an interrupt:

```json
{"v": 1, "t": 1797574213.99, "step": "result", "status": "ok", "pct": 100, "exit_code": 0, "kind": "ok",
 "message": "Done. disk4 is ready: put it in the Pi and power it on. Receipt: ...",
 "data": {"target": "disk4", "root_partuuid": "8984894F-5D52-412A-8D0D-5A2F19154D88", "receipt": "...",
          "reused": false, "manifest": null}}
```

On failure `status` is `failed`, `kind` is the name from the exit code table (`usage`, `preflight`,
`media`, `build`, `write`, `refused`, `interrupted`, `error`) and `hint` says what to pass or run next.
Results carry this `data`:

- install: `target`, `root_partuuid`, `receipt`, `manifest`, `reused`.
- `--dry-run`: `dry_run`, `plan` (step and message), `touches`, `drive`, `requires`, `reuse`, and
  on a Mac build `build_command`.
- `list-drives`: `drives` (name, device, model, bus, size, partitions, fingerprint) and `refused`
  (name, reason).
- `doctor`: `checks` (name, status `ok`/`warn`/`fail`/`skip`, message, data), `capabilities`
  (`build`, `compose`, `write_drives`), `drives`, `refused`.
- `clean`: `removed`.

## First boot

If you won't have a screen or keyboard, [set up SSH and a way back](#first-boot-over-ssh) before writing the drive.

Put the drive in the Pi, connect the monitor, a keyboard and a mouse, and then the power. White text runs over the
screen, then the sign-in window or the desktop appears. The first start is the slow one, because macOS sets itself up.
Give it 20 minutes and don't switch the Pi off before that. Later starts are quicker.

If it doesn't get that far:

- **Black from the start, no text at all:** the Pi isn't starting from the drive, or the monitor gets no picture. Unplug
  the power, push the card in again, connect the monitor to the HDMI port next to the power socket and switch it on
  first. Take out other cards, sticks and SSDs. The Pi's own start screen, with a raspberry on it, means that it found
  nothing it can start from.
- **The text stops, or the screen goes black after it:** wait until the 20 minutes are over. Then unplug the HDMI cable
  and plug it in again, which has brought a picture back before. If that doesn't help, unplug the power and start once more.
- **It still doesn't start:** write the drive again (the installer keeps its downloads), and if that's no better,
  [tell us](https://github.com/Cam396/ProjectMalum/issues/new) what you see. A photo of the last text helps most.

**If the installer stopped halfway:** the drive has no partition table yet, so the Pi doesn't start from it. Run the same
command again, or put your old card in; that one was never touched.

**Going back:** choose Shut Down in the Apple menu, take the drive out and put your old card in. Malum only lives on its
drive and changes nothing on the Pi itself. To use the drive for something else, erase it with Disk Utility or
Raspberry Pi Imager.

The Pi 5 firmware loads `kernel_2712.img` from BOOT. If more than one drive is connected, the
[boot order](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#BOOT_ORDER)
in the bootloader configuration decides which one starts. The installer does not change it.

### First boot over SSH

For a headless first start, use Ethernet on a network with DHCP. The installer can turn on Remote Login.
Including the [Wi-Fi firmware](#wi-fi-and-bluetooth) doesn't tell macOS which network to join.

1. **Arrange a way back.** If you're connected through Linux on the Pi, that connection will drop when
   the Pi restarts. Make sure you can reach a second computer on the same network independently. Check
   [which drive will boot](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#BOOT_ORDER)
   and have someone on site or a separate way to recover the Pi if it never reaches the network.
2. **Build with a login key.** Copy only the SSH public key from the second computer to the builder.
   For example, with that file in the current directory, this makes an image and asks for a new password:

   ```bash
   ./malum-install --out ~/malum-ssh.img --size 28g --account tester --ssh-key ./tester.pub --hostname malum
   ```

   Use a fresh output path. Keep the private key on the second computer. You don't need automatic login
   or a root key. Set the [account and key](#accounts-and-ssh) when building the image. You can't add
   them later with `--base-image`.
3. **Write the image to a spare drive** as described above. Connect the Ethernet cable before starting
   the Pi. From the second computer, check the router's DHCP leases for the new address. Allow up to
   20 minutes for the first start. The Pi's usual Linux address may now belong to a different host.
4. **Check the host key and sign in.** Replace `ADDRESS` with the new address and use the matching
   private key. Give this installation its own host key alias so it won't share Linux's entry.

   ```sh
   ssh -o HostKeyAlias=malum-test -o IdentitiesOnly=yes -i ~/.ssh/tester tester@ADDRESS
   ```

   Before accepting the host key, check its fingerprint through a trusted, independent channel.
   For example, for ED25519, someone with local shell access on the Pi can run
   `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` in macOS. If you can't verify the key or it
   has changed, stop. Keep the Linux entry and leave host key checking on.

   Once signed in, run `uname -s`, `uname -m` and `sw_vers`.
   Look for `Darwin`, `arm64` and the macOS version. An open SSH port alone can't tell you which OS booted.

In [one Pi 5 test with a USB SATA SSD](https://github.com/Cam396/ProjectMalum/issues/149#issuecomment-8286747970),
a Windows computer provided a temporary WPA2 hotspot and the SSH client. That image had two extra
`launchd` jobs. One tried to join the hotspot. The other requested a restart 15 minutes after its first
launch, returning the Pi to Linux because USB had been selected for one boot only. **The installer adds
neither job.** A timer like this can't help if the Pi hangs before the job starts.

### Serial console

For a serial console, connect a 3.3 V adapter at 115200 8N1. The UART is chosen when the kernel is
packed: `--console rp1` (default) uses GPIO14/15 on the 40-pin header, `--console debug` uses the
3-pin debug connector. `malum-install` takes the same option. The wiring is in
[core/kernel/README.md](../core/kernel/README.md#booting-from-raspberry-pi-os-with-tryboot). Changing
the console means repacking the kernel; `cmdline.txt` does not select it, but `quiet` there turns
the macOS serial log off. To capture a boot log,
see [UART debugging](uart.md).

Some older installs also run a root shell on the serial console (`com.ravyn.serialconsole`). It delays every
shutdown by several seconds. On the Pi, `sudo ./scripts/malum-serial-shell.sh` fixes that and keeps the shell;
`--undo` puts the old file back.

## Changing BOOT later

BOOT is a FAT32 partition. Mount it on a Mac or Linux machine to replace the kernel or edit
`config.txt`. Keep `root=PARTUUID=...` in `cmdline.txt` unchanged. `malum-install.json` records the
hashes of the files as they were written. It doesn't hold your account name, computer name, time zone or IP address.

## NVRAM

The Pi has no NVRAM chip for macOS, so variables (`nvram`, startup sound and volume, and what macOS itself
stores there) last until the restart. The kext can keep them in `PI5NVRAM.BIN` on BOOT, a 64 KiB file.
**Saving has been tested on one Pi with an SD card, also through a power cut, but not on an NVMe drive yet**, so
`malum-install` does not create the file.
To try it, back up BOOT, then run `sudo scripts/malum-nvram-store.sh` on the Pi, or
`scripts/malum-nvram-store.sh <BOOT folder>` with the drive in another computer. `--status` shows whether
the running kernel uses it and `--reset` empties it. Without the file the kext writes nothing to BOOT.

- A change is on the drive about five seconds later, and at shutdown. While BOOT is mounted or open in
  another program the kext does not write to it: the change waits until it is unmounted, or for the shutdown.
- `boot-args`, `csr-active-config` and other variables that change security or how macOS starts are never
  restored. They come from the kernel image and `cmdline.txt`.
- The kext only overwrites the blocks of this file. If the file is deleted, moved or replaced while macOS
  runs, it stops saving until the next restart.
- The file must be on the drive macOS runs from. With the kernel loaded over the network that still works;
  with root on the network, variables last until the restart.
- `malum_nvram_store=0` in `cmdline.txt` turns this off.

## When something fails

- `no kernel at ...`: with `--base-image`, pass `--boot-from-base`, or build the kernel (section 1) or pass `--kernel`.
- `... does not match this checkout's notices`: rebuild the armstub from the same commit as the
  checkout.
- `... is single-user`: the kernel was packed with `-s`. Repack without it.
- `the image build failed`: the message ends with the last lines of the build log and its path. Fix
  the cause and run the same command; finished downloads are reused.
- `<disk> can't be used: ...`: the reason is the rule from the drive list above that the drive fails.
- `<disk> is now a different disk`: the drive was swapped or reconnected after you chose it. Nothing
  was written. Run the command again.
- `macOS didn't let Malum open the drive`, `macOS didn't let Terminal open <disk>`, or `Operation not permitted` while
  writing: most likely macOS's question about files on a removable volume was answered with "Don't Allow". macOS doesn't
  ask twice. There are two ways out:
  1. Make it ask again: `tccutil reset SystemPolicyRemovableVolumes com.apple.Terminal`. Then start the installer
     again and click Allow. For another terminal app the installer prints the line with that app's ID.
  2. Or turn on Terminal in System Settings > Privacy & Security > Full Disk Access and start the installer again. This
     opens the whole disk to Terminal, so turn it off again afterwards.

  A locked card or a Mac that a company manages can give the same error.
- `writing <disk> failed`: run the same command again. The composed or built image is reused.
- `the downloaded macOS was damaged`: the installer has removed it, and the same command downloads it again.
- A checksum mismatch on an IPSW you gave it, an image or the base: delete that file and its `.verified` file
  and run again, or copy the base again.
- `sudo needs a password and there's no terminal`: run `sudo -v` first.

## Not covered or not tried

- Starting a Pi from a drive that a real Mac built and wrote, or from an image made on an Intel Mac.
- Starting from a card or drive written on Linux, by us. It has worked for two people ([#54](https://github.com/Cam396/ProjectMalum/issues/54), [#109](https://github.com/Cam396/ProjectMalum/issues/109)). In our own
  tests the kernel came over the network.
- Starting from a USB stick. For the USB SSD boot report, see [First boot over SSH](#first-boot-over-ssh).
- Starting from an NVMe drive alone, by us. In our tests the kernel came over the network and macOS from the drive. It has
  worked for three people, two of them on a Pi 5 ([what we know](STATUS.md#nvme)).
- Writing real drives other than one SD card. Otherwise the drive code ran against attached disk images and a virtual USB
  drive in a virtual Mac (macOS) and file-backed loop devices (Linux) only. Real USB and NVMe-enclosure drives are covered
  by tests with fake `diskutil` and `lsblk` output.
- Growing the APFS container on the Pi, after the drive was written.
- Setup Assistant on the Pi. Use `--account` or `--root-ssh-key` so there is a way to sign in.
