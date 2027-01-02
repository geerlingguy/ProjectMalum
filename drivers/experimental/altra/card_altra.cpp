// SPDX-License-Identifier: MIT
/* The board's side of a graphics card: checks the card that the device tree names (altra_machine.py --card), and calls the
 * add-on in the kernel's slot (core/kext/addon_slot.h), which brings the card's driver. Nothing here knows a card.
 *
 * The boot-arg malum_addon=0 leaves the card and the add-on alone. */

#include "card_altra.hpp"
#include "malum_platform.hpp"
#include "vma2_kpi.hpp"

using namespace malum;

/* Volatile: an installer fills the slot in the finished image. */
extern "C" const volatile addon_slot malum_addon_slot;

namespace {

addon_card g_card;
addon_host g_host; /* the add-on keeps the pointer */

bool find_card() {
    card_altra::Place at{};
    if (!kpi_PE_get_default("malum-altra-card", &at, sizeof(at))) return false;
    MmioRegion smmu{}, bridge{}, card{};
    if (!smmu.map(at.smmu, 0x1000u) || !bridge.map(at.ecam + at.root_port, 0x1000u) ||
        !card.map(at.ecam + at.function, card_altra::kFunctions * card_altra::kFunctionBytes))
        return false;
    const uint32_t cr0 = smmu.rd32(pci_altra::kSmmuCr0), gbpa = smmu.rd32(pci_altra::kSmmuGbpa);
    if (!pci_altra::smmu_passes(cr0, gbpa)) {
        klog("[MALUM-CARD] the SMMU would translate or block DMA: CR0=0x%x GBPA=0x%x\n", cr0, gbpa);
        return false;
    }
    /* Asked first, as a function that isn't there may answer with an SError. */
    const uint32_t port_id = bridge.rd32(0u), buses = bridge.rd32(0x18u);
    if (port_id != at.root_port_id || !card_altra::leads_to(buses, at.function)) {
        klog("[MALUM-CARD] another root port than expected: id=0x%x buses=0x%x\n", port_id, buses);
        return false;
    }
    const auto read = [&](uint32_t f, uint32_t offset) {
        return card.rd32(f * card_altra::kFunctionBytes + offset);
    };
    const auto first = [&](uint32_t offset) { return read(0u, offset); };
    const uint32_t id = first(0u), moved = card_altra::moved_bar(at, first);
    if (id != at.id || moved != 6u) {
        klog("[MALUM-CARD] another card than expected, or moved: id=0x%x BAR%u=0x%x\n", id, moved,
             moved < 6u ? first(card_altra::kBars + 4u * moved) : 0u);
        return false;
    }
    card_altra::quiet(read, [&](uint32_t f, uint32_t offset, uint32_t value) {
        card.wr32(f * card_altra::kFunctionBytes + offset, value);
    });
    card.wr32(card_altra::kRom, static_cast<uint32_t>(at.rom.address)); /* without the bit that turns it on */
    bridge.wr32(pci_altra::kCommand, card_altra::passing(bridge.rd32(pci_altra::kCommand)));
    for (const uint64_t port : at.bridges) {
        MmioRegion inner{};
        if (port == 0u || !inner.map(at.ecam + port, 0x1000u)) break;
        inner.wr32(pci_altra::kCommand, card_altra::passing(inner.rd32(pci_altra::kCommand)));
    }
    g_card.bytes = sizeof(g_card);
    g_card.config = at.ecam + at.function;
    for (uint32_t i = 0u; i < 6u; ++i)
        g_card.bars[i] = at.bars[i];
    g_card.rom = at.rom;
    g_card.ram = at.ram;
    klog("[MALUM-CARD] id=0x%x at 0x%llx, 0x%llx bytes of RAM at 0x%llx\n", id, g_card.config, at.ram.bytes,
         at.ram.address);
    return true;
}

} // namespace

namespace malum::card_altra {

void start_addon() noexcept {
    uint32_t wanted = 1u;
    (void)kpi_PE_parse_boot_argn("malum_addon", &wanted, sizeof(wanted));
    const uint32_t entry = malum_addon_slot.entry;
    if (wanted == 0u || entry == 0u) return;
    g_host.bytes = sizeof(g_host);
    g_host.name = "malum";
    g_host.kext_lock = reinterpret_cast<void *const *>(&kpi_OSKext_sKextLock);
    g_host.card = find_card() ? &g_card : nullptr;
    klog("[MALUM-CARD] starting the add-on %s a card\n", g_host.card ? "with" : "without");
    reinterpret_cast<addon_entry_t>(reinterpret_cast<uintptr_t>(&malum_addon_slot) + entry)(&g_host);
}

} // namespace malum::card_altra
