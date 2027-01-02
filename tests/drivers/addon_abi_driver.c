/* SPDX-License-Identifier: MIT */
/* Where the members of addon_slot.h are. Add-ons are built apart from the kernel, and Pectin has the same header, so none
 * may move. Compiled as C and as C++. */
#include "addon_slot.h"
#include <stddef.h>

#ifndef __cplusplus
#define static_assert _Static_assert
#endif
#define AT(type, member, offset) static_assert(offsetof(struct type, member) == (offset), #type "." #member)

static_assert(sizeof(void *) == 8, "a 64-bit compiler");

AT(addon_slot, entry, 20);

AT(addon_scanout, cursor, 24);
AT(addon_scanout, generation, 52);
AT(addon_scanout, swap, 56);
static_assert(sizeof(struct addon_scanout) == 64, "addon_scanout");

AT(addon_mode, negative, 20);
static_assert(sizeof(struct addon_mode) == 24, "addon_mode");

AT(addon_card, config, 8);
AT(addon_card, bars, 16);
AT(addon_card, rom, 112);
AT(addon_card, ram, 128);

AT(addon_host, name, 8);
AT(addon_host, kext_lock, 16);
AT(addon_host, scanout_view, 24);
AT(addon_host, scanout_target, 32);
AT(addon_host, scanout_flip, 40);
AT(addon_host, scanout_release, 48);
AT(addon_host, monitor, 56);
AT(addon_host, display_view, 64);
AT(addon_host, display_monitor, 72);
AT(addon_host, display_target, 80);
AT(addon_host, display_flip, 88);
AT(addon_host, displays, 96);
AT(addon_host, displays_in_ram, 100);
AT(addon_host, display_off, 104);
AT(addon_host, card, 112);
