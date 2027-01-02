// SPDX-License-Identifier: MIT
#pragma once
/* What card_altra.cpp takes from the kernel, for card_altra_addon.cpp: test_altra_boot.py copies this to the names of the real headers. */
#include "card_altra.hpp"
#include <string.h>

inline constexpr uint64_t kEcam = 0x2BFFF0000000u, kSmmu = 0x2BFFE0000000u, kBridge = 1u << 15,
                          kInner = 1u << 20, kFunction = 3u << 20;
extern uint32_t g_space[malum::card_altra::kFunctions][1024], g_bridge[1024], g_inner[2][1024], g_smmu[1024];
extern malum::card_altra::Place g_place;
extern uint32_t g_wanted;
extern bool g_named;
extern void *kpi_OSKext_sKextLock;

#define klog(...) ((void)0)

inline bool kpi_PE_get_default(const char *name, void *to, unsigned bytes) {
    if (!g_named || strcmp(name, "malum-altra-card") || bytes != sizeof g_place) return false;
    memcpy(to, &g_place, bytes);
    return true;
}
inline bool kpi_PE_parse_boot_argn(const char *, void *to, unsigned bytes) {
    memcpy(to, &g_wanted, bytes);
    return true;
}

namespace malum {
struct MmioRegion {
    uint32_t *at = nullptr;
    bool map(uint64_t address, uint64_t) {
        at = address == kSmmu                ? g_smmu
             : address == kEcam + kBridge    ? g_bridge
             : address == kEcam + kInner     ? g_inner[0]
             : address == kEcam + 2 * kInner ? g_inner[1]
             : address == kEcam + kFunction  ? g_space[0]
                                             : nullptr;
        return at != nullptr;
    }
    uint32_t rd32(uint64_t offset) const { return at[offset / 4u]; }
    void wr32(uint64_t offset, uint32_t value) const { at[offset / 4u] = value; }
};
} // namespace malum
