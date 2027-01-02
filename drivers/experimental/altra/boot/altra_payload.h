/* SPDX-License-Identifier: MIT */
#pragma once
/* The first bytes of payload.bin: written by altra_pack.py, read by the UEFI loader. Little-endian, all addresses physical. */

#include <stdint.h>

#define PAYLOAD_MAGIC 0x544c414d554c414dULL /* "MALUMALT" */
#define PAYLOAD_VERSION 3u
#define PAYLOAD_MOST_PIECES 8u

struct payload_piece {
    uint64_t from; /* offset in the file */
    uint64_t to;
    uint64_t bytes;
};

struct payload {
    uint64_t magic;
    uint32_t version;
    uint32_t pieces;
    uint64_t region; /* RAM for the pieces and the kernel: all of it has to be free */
    uint64_t region_bytes;
    uint64_t loaded_bytes; /* how much of it the pieces and the kernel's first page tables take */
    uint64_t entry;        /* of the EL2 stub, with the MMU off */
    uint64_t clock;        /* where the loader writes the time for the kernel: seconds since 1970, 32 bits */
    /* What the payload was made for. The loader refuses another machine, as the addresses are in the kernel's device tree. */
    uint64_t uart;
    uint64_t gicd;
    uint64_t gicr;
    uint64_t gicr_bytes;
    uint64_t boot_frame; /* the number of the boot CPU's redistributor */
    uint64_t boot_mpidr;
    uint64_t timer_hz;
    uint64_t card_ram; /* for a graphics card, outside the region: has to be free, too. No bytes: none */
    uint64_t card_ram_bytes;
    struct payload_piece piece[PAYLOAD_MOST_PIECES];
};
_Static_assert(sizeof(struct payload) == 320u, "altra_pack.py has the same layout");
