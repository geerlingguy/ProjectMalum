// SPDX-License-Identifier: MIT
/* The drivers of the System76 Thelio Astra: the one for an NVMe drive, the one for the SFP28 ports, and an add-on's for a graphics card.
 * drivers/experimental/altra/altra_entry.cpp calls this. */

#include "altra_board.hpp"
#include "card_altra.hpp"
#include "nvme_drive.hpp"
#include "sfp_altra.hpp"
#include "vma2_kpi.hpp"

namespace malum::altra {

void start_drivers() noexcept {
    kpi_IOLog("[MALUM-ALTRA] System76 Thelio Astra\n");
    if (!nvme::register_nvme()) kpi_IOLog("[MALUM-ALTRA] no NVMe drive\n");
    sfp_altra::start();
    card_altra::start_addon();
}

/* The drive counts a stop without this one as a power failure. */
void stop_drivers() noexcept {
    uint64_t daif = 0u;
    __asm__ volatile("mrs %0, daif" : "=r"(daif));
    if ((daif & 0x80u) != 0u) return; /* after a panic: the driver's lock may never be free */
    (void)nvme::shutdown_notify();
}

} // namespace malum::altra
