/* Boot payload and EL2 handoff formats for boards started by a UEFI loader (TARGET_ALTRA).
 * Written by pack_altra.py; the loader reads the payload and the EL2 stub reads the handoff.
 * Little-endian, naturally aligned, addresses are physical. */
#ifndef MALUM_HANDOFF_H
#define MALUM_HANDOFF_H

#include <stdint.h>

#define MALUM_PAYLOAD_MAGIC 0x444c59504d4c414dULL /* "MALMPYLD" */
#define MALUM_HANDOFF_MAGIC 0x46444e484d4c414dULL /* "MALMHNDF" */
#define MALUM_FORMAT_VERSION 1u
#define MALUM_MAX_SEGMENTS 8u

struct malum_segment {
    uint64_t file_offset;
    uint64_t pa;
    uint64_t size;
};

/* At offset 0 of the payload file. The loader must refuse to boot if any board_* value differs
 * from what the firmware or CPU reports: the DeviceTree in the payload is built from them. */
struct malum_payload {
    uint64_t magic;
    uint32_t version;
    uint32_t segment_count;
    uint64_t region_pa;   /* RAM to reserve: all segments plus the memory given to XNU */
    uint64_t region_size;
    uint64_t clean_size;  /* bytes from region_pa to clean to the point of coherency */
    uint64_t stub_pa;     /* entered at EL2 with the MMU off and x0 = handoff_pa */
    uint64_t handoff_pa;
    uint64_t board_uart_pa;
    uint64_t board_gicd_pa;
    uint64_t board_gicr_pa; /* the boot CPU's own redistributor frame */
    uint64_t board_mpidr;   /* boot CPU, affinity bits only */
    uint64_t board_cntfrq_hz;
    struct malum_segment segments[MALUM_MAX_SEGMENTS];
};

struct malum_handoff {
    uint64_t magic;
    uint32_t version;
    uint32_t reserved;
    uint64_t uart_pa; /* PL011, already configured by firmware */
    uint64_t kernel_entry_pa;
    uint64_t boot_args_pa;
};

_Static_assert(sizeof(struct malum_payload) == 288, "payload header layout");
_Static_assert(sizeof(struct malum_handoff) == 40, "handoff layout");

#endif
