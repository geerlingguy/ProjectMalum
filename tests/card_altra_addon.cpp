// SPDX-License-Identifier: MIT
/* card_altra.cpp with a made-up machine, and a stand-in for the add-on in the kernel's slot. Prints "ok". */
#include "card_altra.hpp"
#include "malum_platform.hpp" /* card_altra_kpi.hpp, as test_altra_boot.py sets it up */
#include <stdio.h>
#include <string.h>

using namespace malum;

uint32_t g_space[card_altra::kFunctions][1024], g_bridge[1024], g_inner[2][1024], g_smmu[1024];
card_altra::Place g_place;
uint32_t g_wanted = 1u;
bool g_named = true;
int32_t g_lock;
void *kpi_OSKext_sKextLock = &g_lock;

static const addon_host *g_got;
static uint32_t g_calls;
extern "C" void stand_in(const addon_host *host) {
    g_got = host;
    ++g_calls;
}

/* As an installer leaves it: the header, then the add-on's code */
__asm__(".text\n.balign 64\n.globl malum_addon_slot\nmalum_addon_slot:\n.ascii \"" ADDON_SLOT_MAGIC "\"\n"
        ".long 0x10000, 1f - malum_addon_slot, 0, 0\n1:\n"
#ifdef __aarch64__
        "b stand_in\n");
#else
        "jmp stand_in\n");
#endif

static bool check(bool right, const char *what) {
    if (!right) printf("FAILED: %s\n", what);
    return right;
}

static const addon_card *start() {
    g_got = nullptr;
    card_altra::start_addon();
    return g_got ? g_got->card : nullptr;
}

int main() {
    g_place.ecam = kEcam;
    g_place.smmu = kSmmu;
    g_place.root_port = kBridge;
    g_place.root_port_id = 0xE1011DEFu;
    g_place.function = kFunction;
    g_place.id = 0x12345678u;
    g_place.bars[0] = {0x280000000000u, 1u << 28};
    g_place.rom = {0x20040000u, 1u << 17};
    g_place.ram = {0xA4800000u, 768u << 20};
    g_place.bridges[0] = kInner;
    g_place.bridges[1] = 2u * kInner;
    g_bridge[1] = 0x00100007u;
    g_inner[0][1] = g_inner[1][1] = 0x00100003u;
    g_bridge[0] = 0xE1011DEFu;
    g_bridge[6] = 0x00030100u;
    memset(g_space, 0xFF, sizeof g_space);
    memset(g_space[0], 0, sizeof g_space[0]);
    g_space[0][0] = 0x12345678u;
    g_space[0][1] = 7u;
    g_space[0][4] = 0xCu;
    g_space[0][5] = 0x2800u;
    g_space[0][12] = 0x20040001u;

    const addon_card *card = start();
    bool good = check(card && card->bytes == sizeof(addon_card), "a card");
    if (!card) return 1;
    good &= check(card->config == kEcam + kFunction && card->bars[0].address == 0x280000000000u &&
                      card->bars[1].bytes == 0u && card->rom.bytes == 1u << 17 &&
                      card->ram.address == 0xA4800000u,
                  "the card's place");
    good &= check(g_space[0][1] == 0x402u && g_space[0][12] == 0x20040000u, "the card's setup");
    good &= check(g_bridge[1] == 7u && g_inner[0][1] == 7u && g_inner[1][1] == 7u, "the bridges above it");
    good &=
        check(g_got->bytes == sizeof(addon_host) && !strcmp(g_got->name, "malum") &&
                  *g_got->kext_lock == &g_lock && !g_got->scanout_view && !g_got->monitor && !g_got->displays,
              "the rest of the host");

    /* Without a card the add-on still starts, and nothing is written. */
    const auto refused = [&](const char *what) {
        g_space[0][1] = 7u;
        g_inner[0][1] = 3u;
        const bool none = !start() && g_got && g_space[0][1] == 7u && g_inner[0][1] == 3u;
        return check(none, what);
    };
    g_space[0][5] = 0x2900u;
    good &= refused("a BAR that moved");
    g_space[0][5] = 0x2800u;
    g_space[0][0] = 0x12345679u;
    good &= refused("another card");
    g_space[0][0] = 0x12345678u;
    g_bridge[0] = 1u;
    good &= refused("another root port");
    g_bridge[0] = 0xE1011DEFu;
    g_smmu[8] = 1u;
    good &= refused("an SMMU that is on");
    g_smmu[8] = 0u;
    g_named = false;
    good &= refused("a machine's file without a card");
    g_named = true;
    good &= check(start() != nullptr, "the card again");

    const uint32_t calls = g_calls;
    g_wanted = 0u;
    good &= check(!start() && g_calls == calls, "malum_addon=0");
    if (good) puts("ok");
    return good ? 0 : 1;
}
