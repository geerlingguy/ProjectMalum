// SPDX-License-Identifier: MIT
/* card_altra.hpp with a made-up card. Prints "ok". */
#include "card_altra.hpp"
#include <stdio.h>

using namespace malum::card_altra;

namespace {

/* A graphics function with two 64-bit BARs, an I/O BAR and a 32-bit one, a sound function, and nothing behind them */
struct Card {
    uint32_t word[2][64] = {};
    constexpr Card() {
        for (auto &f : word) {
            f[0] = 0x12345678u;
            f[1] = 1u << 20 | 0x0007u;
            f[0x34 / 4] = 0x40u;
            f[0x40 / 4] = 0x10u;
            f[0x48 / 4] = 0x000F2810u;
        }
        word[0][0x0C / 4] = kSeveralFunctions;
        word[0][4] = 0x0000000Cu; /* 0x2800_0000_0000 */
        word[0][5] = 0x00002800u;
        word[0][6] = 0x1000000Cu; /* 0x2802_1000_0000 */
        word[0][7] = 0x00002802u;
        word[0][8] = 0x00001001u;
        word[0][9] = 0x20000000u;
    }
    constexpr uint32_t read(uint32_t f, uint32_t at) const { return f < 2u ? word[f][at / 4u] : kNotThere; }
};

constexpr Place place() {
    Place at{};
    at.bars[0] = {0x280000000000u, 1u << 28};
    at.bars[2] = {0x280210000000u, 1u << 21};
    at.bars[5] = {0x20000000u, 1u << 18};
    return at;
}
constexpr uint32_t moved(const Place &at, const Card &card = {}) {
    return moved_bar(at, [&](uint32_t offset) { return card.read(0u, offset); });
}
constexpr Place other(uint32_t bar, uint64_t address) {
    Place at = place();
    at.bars[bar].address = address;
    return at;
}

static_assert(moved(place()) == 6u);
static_assert(moved(other(0u, 0x290000000000u)) == 0u); /* only the upper half */
static_assert(moved(other(2u, 0x280200000000u)) == 2u);
static_assert(moved(other(4u, 0x1000u)) == 4u); /* I/O has no address here */
static_assert(moved(other(5u, 0u)) == 5u);

static_assert(leads_to(0x00030100u, 1u << 20) && leads_to(0x00030100u, 3u << 20));
static_assert(!leads_to(0x00030100u, 4u << 20) && !leads_to(0x00030200u, 1u << 20) &&
              !leads_to(0u, 1u << 20));

constexpr bool quiet_works(bool several) {
    Card card{};
    bool inside = true;
    if (!several) card.word[0][0x0C / 4] = 0u;
    quiet([&](uint32_t f, uint32_t at) { return card.read(f, at); },
          [&](uint32_t f, uint32_t at, uint32_t value) {
              if (f < 2u)
                  card.word[f][at / 4u] =
                      at == 4u ? (card.word[f][1] & 0xFFFF0000u) | value : value; /* zeros keep the status */
              else
                  inside = false;
          });
    const bool first = card.word[0][1] == 0x00100402u && card.word[0][0x48 / 4] == 0x2010u;
    const bool second = card.word[1][1] == (several ? 0x00100400u : 0x00100007u) &&
                        card.word[1][0x48 / 4] == (several ? 0x2010u : 0x000F2810u);
    return inside && first && second;
}
static_assert(quiet_works(true) && quiet_works(false));

} // namespace

int main() {
    puts("ok");
}
