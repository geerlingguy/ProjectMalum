// SPDX-License-Identifier: MIT
#pragma once
/* The place of a graphics card, and the setup of its PCI Express functions that doesn't depend on the card. Without I/O, so
 * that tests/card_altra_driver.cpp can run it. PCI Local Bus Specification 3.0, 6.2.5; PCI Express Base Specification, 7.5. */

#include "addon_slot.h"
#include "pci_altra.hpp"

namespace malum::card_altra {

/* "malum-altra-card" in the device tree's /defaults, from altra_boot_data.py */
struct Place {
    uint64_t ecam, smmu;
    uint64_t root_port, root_port_id; /* functions are offsets in `ecam` */
    uint64_t function, id;
    addon_range bars[6], rom; /* as UEFI leaves them */
    addon_range ram;
    uint64_t bridges[4]; /* the card's own PCI Express switch, if it has one: its ports; 0: no more */
};
static_assert(sizeof(Place) == 208u);

inline constexpr uint32_t kFunctions = 8u, kFunctionBytes = 0x1000u;
inline constexpr uint32_t kHeaderType = 0x0Cu, kBars = 0x10u, kRom = 0x30u, kSeveralFunctions = 1u << 23;
inline constexpr uint32_t kIoDecode = 1u << 0, kNoWiredInterrupt = 1u << 10;
inline constexpr uint32_t kNotThere = 0xFFFFFFFFu;

/* The number of the first BAR that isn't where it was, or 6. `read` gets 32 bits of the first function's configuration space. */
template <class Read> constexpr uint32_t moved_bar(const Place &at, Read read) noexcept {
    for (uint32_t i = 0u; i < 6u; ++i) {
        const uint32_t low = read(kBars + 4u * i);
        const bool io = (low & 1u) != 0u, wide = !io && (low & 6u) == 4u;
        uint64_t now = io ? 0u : low & ~0xFu;
        if (wide && i < 5u) now |= static_cast<uint64_t>(read(kBars + 4u * i + 4u)) << 32;
        if (now != at.bars[i].address) return i;
        if (wide) ++i;
    }
    return 6u;
}

/* The bridge above the card leads to the card's bus, or to other bridges before it. */
constexpr bool leads_to(uint32_t buses, uint64_t function) noexcept {
    const uint64_t bus = function >> 20 & 0xFFu;
    return bus >= (buses >> 8 & 0xFFu) && bus <= (buses >> 16 & 0xFFu);
}

/* A bridge's command register, to let the card's DMA through once the card itself may: UEFI can leave that off. */
constexpr uint32_t passing(uint32_t command) noexcept {
    return (command & 0xFFFFu) | pci_altra::kBusMaster;
}

/* All of the card's functions: no bus mastering, no wired interrupt, no No Snoop. Only the first one decodes memory.
 * `read` and `write` take a function's number and an offset. */
template <class Read, class Write> constexpr void quiet(Read read, Write write) noexcept {
    const uint32_t count = (read(0u, kHeaderType) & kSeveralFunctions) != 0u ? kFunctions : 1u;
    for (uint32_t f = 0u; f < count; ++f) {
        if (read(f, 0u) == kNotThere) continue;
        const uint32_t command = read(f, pci_altra::kCommand) & 0xFFFFu;
        const uint32_t kept = command & ~(pci_altra::kBusMaster | pci_altra::kMemory | kIoDecode);
        write(f, pci_altra::kCommand, kept | kNoWiredInterrupt | (f == 0u ? pci_altra::kMemory : 0u));
        const uint32_t express = pci_altra::express_capability([&](uint32_t at) { return read(f, at); });
        if (express == 0u) continue;
        const uint32_t control = express + pci_altra::kDeviceControl;
        write(f, control, pci_altra::without_no_snoop(read(f, control)));
    }
}

/* Calls the add-on in the kernel's slot, if there is one, with the card if the device tree names one. */
void start_addon() noexcept;

} // namespace malum::card_altra
