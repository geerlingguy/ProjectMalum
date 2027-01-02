/* SPDX-License-Identifier: MIT */
/* The add-on slot: how a Pi 5 macOS host (Pectin, Malum) runs a kernel driver that it was not built with.
 *
 * The host reserves ADDON_SLOT_BYTES in its driver image, page aligned and executable, that start with a
 * struct addon_slot whose entry is 0. A tool finds the slot in the installed kernel_2712.img by its magic,
 * writes a driver behind the header and sets entry. At boot, once PCIe1 is up and before the display starts,
 * the host calls the entry if there is one:
 *
 *     if (slot.entry) ((addon_entry_t)((uintptr_t)&slot + slot.entry))(&host);
 *
 * The driver links against the kernel's own symbols; struct addon_host carries only what has none.
 *
 * The host also puts ADDON_TRUST_SPARES entries in its trust cache whose code hash is ADDON_TRUST_PREFIX and a
 * big-endian index. No program has such a hash. The tool swaps them for the hashes of the add-on's programs, so
 * the trust cache keeps its size and place.
 *
 * This header is all the two sides share; it names no add-on. Copy it into the host unchanged.
 */
#ifndef ADDON_SLOT_H
#define ADDON_SLOT_H

#include <stdint.h>

/* 16 bytes, no terminator; the digit is the version of all of this */
#define ADDON_SLOT_MAGIC "PI5 ADDON SLOT 1"
#define ADDON_SLOT_BYTES 0x10000u

struct addon_slot {
    char magic[16];
    uint32_t bytes;       /* of the whole slot, this header included */
    uint32_t entry;       /* offset of the entry from the slot's start; 0: empty */
    uint32_t reserved[2]; /* 0 */
}; /* the rest is 0 in an empty slot and belongs to the tool */

/* One screen's picture in RAM, as the display controller reads it, and its cursor.
 * Ask again for every picture and don't keep the address: a mode change or scanout_release moves the picture, and the
 * old buffer is freed later. A picture is new if phys, flip, generation or swap changed. */
struct addon_scanout {
    uint64_t phys; /* 32-bit XRGB */
    uint32_t width, height, pitch;
    uint32_t flip;   /* counts the host's flips; for scanout_target, the buffer's index */
    uint64_t cursor; /* 0: none */
    int32_t cursor_x, cursor_y;
    uint32_t cursor_w, cursor_h, cursor_pitch;
    uint32_t generation; /* changes when the buffers move or change size; 0: the host does not say */
    uint64_t swap; /* IOSurface ID of WindowServer's newest swap | swap count << 32; 0: unknown */
};

/* A monitor's timing */
struct addon_mode {
    uint32_t clock; /* kHz */
    uint16_t hdisplay, hsync_start, hsync_end, htotal;
    uint16_t vdisplay, vsync_start, vsync_end, vtotal;
    uint32_t negative; /* sync pulses: 1 horizontal, 2 vertical */
};

struct addon_range {
    uint64_t address, bytes; /* 0: none */
};

/* A PCI Express graphics card that the host found, checked and leaves to the driver. Every address is the same for the
 * processor and the card. */
struct addon_card {
    uint32_t bytes; /* sizeof(struct addon_card) in the host's build; new members go at the end here, too */
    uint32_t reserved;
    /* The configuration space of the card's first function; the next ones follow, 4 KiB each. The first one decodes
     * memory. No function masters the bus before the driver allows it, and none raises a wired interrupt. */
    uint64_t config;
    /* As the firmware left them, without I/O. A 64-bit BAR counts for the first of its two numbers. */
    struct addon_range bars[6];
    struct addon_range rom; /* its decoding is off */
    /* Set aside for the card and the driver: cached, and not cleared. The card snoops the caches. */
    struct addon_range ram;
};

/* What the host offers, in static storage: the driver keeps the pointer. New members go at the end; read one only if bytes covers it. */
struct addon_host {
    uint32_t bytes; /* sizeof(struct addon_host) in the host's build */
    uint32_t reserved;
    const char *name;       /* "pectin", "malum" */
    void *const *kext_lock; /* OSKext::sKextLock, to hold while classes register */

    /* The host's display, for a driver that mirrors it. All four or none (null). */
    int (*scanout_view)(struct addon_scanout *out); /* the newest picture, also without a monitor; 0: none */
    /* The hidden buffer, to write a picture back; owner identifies the caller and is not 0. Returns an IOReturn.
     * The host may take the display back at any time: the flip is then refused. */
    int32_t (*scanout_target)(uintptr_t owner, struct addon_scanout *out);
    int (*scanout_flip)(uintptr_t owner, uint32_t index); /* show the last target; 0: refused */
    void (*scanout_release)(uintptr_t owner);

    /* The monitor on the driver's card, for a host without one of its own. While the driver keeps calling scanout_view,
     * the desktop takes the size of the first detailed timing. edid: the first block (128 bytes), which is copied, or
     * null for no monitor. A new size needs another identity (bytes 8 to 17), or it counts as the same monitor.
     * May wait for a mode change. */
    void (*monitor)(const uint8_t *edid);

    /* The same for each of the host's displays, for a card with several monitors. Display 0 is the one above. Another
     * exists only while display_monitor() has an EDID for it, or a monitor is on its own port. Both or none (null). */
    int (*display_view)(uint32_t display,
                        struct addon_scanout *out); /* 0: nothing, also for a display that isn't there */
    /* As monitor(), and null says that the display's monitor was unplugged: the display goes away after a few seconds,
     * number 0 as well, although display_view is still called. modes: for a display without a picture in RAM, all that the
     * monitor and the card can do, copied; it starts with the first. */
    void (*display_monitor)(uint32_t display, const uint8_t *edid, const struct addon_mode *modes,
                            uint32_t count);
    /* As scanout_target() and scanout_flip(), for each display with a picture in RAM, for a driver whose card draws the desktop
     * and copies it to monitors on the host's own ports. target also gives `swap`. scanout_release() covers all of them. */
    int32_t (*display_target)(uint32_t display, uintptr_t owner, struct addon_scanout *out);
    int (*display_flip)(uint32_t display, uintptr_t owner, uint32_t index);
    uint32_t displays; /* how many there can be */
    uint32_t
        displays_in_ram; /* of them, the first ones, which have a picture in RAM. The others are only for monitors on the
                               * driver's card, and only it draws them */
    /* Whether macOS has turned a display off, to save power or for sleep: its monitor on the card gets no signal then. May be null */
    int (*display_off)(uint32_t display);

    /* The card, for a host that finds it. null: the host has none, or the driver looks for it itself, as on a Pi 5 */
    const struct addon_card *card;
};

typedef void (*addon_entry_t)(const struct addon_host *host);

#define ADDON_TRUST_PREFIX "ADDON SPARE HASH" /* 16 bytes, then the index: a 20-byte code hash */
#define ADDON_TRUST_SPARES 32u

/* WindowServer's Metal plug-in asks this bundle, if installed, for a device before it makes its own:
 *     id addon_desktop_device(uint32_t accelerator_port)   (0 or nil: the host uses its own)
 * The device comes back retained: the reference is the host's, which hands it to WindowServer without another retain.
 * Don't create the host's own device in WindowServer, directly or by asking Metal for one: the host would ask the
 * add-on again, without end. */
#define ADDON_DESKTOP_BUNDLE "/Library/GPUBundles/AddonDesktop.bundle/Contents/MacOS/AddonDesktop"
#define ADDON_DESKTOP_SYMBOL "addon_desktop_device"

/* In every other program the plug-in may ask the same bundle, if ADDON_APPS_LIST exists:
 *     id addon_app_device(uint32_t accelerator_port)   (0 or nil: the host uses its own)
 * with the same rules. The list is the add-on's: it names the programs that get its device, one per line, "*" for all.
 * The host only looks whether it is there, so that programs don't load the bundle for nothing. */
#define ADDON_APPS_LIST "/Library/GPUBundles/addon-apps"
#define ADDON_APP_SYMBOL "addon_app_device"

#endif
