/* SPDX-License-Identifier: MIT
 *
 * A UEFI program that starts macOS's kernel on an Ampere Altra: reads \EFI\malum\payload.bin from the partition it came from, checks
 * that the machine is the one the payload was made for, copies the pieces to their places and enters the EL2 stub.
 *
 * Tables: ACPI 6.5 (RSDP, XSDT, MADT) and Microsoft's SPCR specification. GICR_TYPER: Arm IHI 0069. */
#include "altra_payload.h"
#include "thelio_astra_uefi.h"

#define PAGE 4096u
#define GICR_FRAME 0x20000ULL
#define READ(name)                                                                                           \
    ({                                                                                                       \
        uint64_t v_;                                                                                         \
        __asm__ volatile("mrs %0, " #name : "=r"(v_));                                                       \
        v_;                                                                                                  \
    })

static struct efi_system_table *g_system;
static struct efi_boot_services *g_boot;

/* x0 = the stub. The caches are clean, so nothing is lost when they go off. */
__attribute__((noreturn)) void enter_stub(uint64_t entry);
__asm__(".text\n"
        ".global enter_stub\n"
        "enter_stub:\n"
        "    mrs x1, sctlr_el2\n"
        "    bic x1, x1, #(1 << 0)\n" /* M */
        "    bic x1, x1, #(1 << 2)\n" /* C */
        "    msr sctlr_el2, x1\n"
        "    isb\n"
        "    tlbi alle2\n"
        "    ic iallu\n"
        "    dsb sy\n"
        "    isb\n"
        "    br x0\n");

/* Clang may call these by itself. */
void *memcpy(void *to, const void *from, uint64_t bytes) {
    for (uint64_t i = 0; i < bytes; ++i)
        ((volatile uint8_t *)to)[i] = ((const uint8_t *)from)[i];
    return to;
}

void *memset(void *to, int value, uint64_t bytes) {
    for (uint64_t i = 0; i < bytes; ++i)
        ((volatile uint8_t *)to)[i] = (uint8_t)value;
    return to;
}

static void put(const char *text) {
    efi_char wide[2] = {0, 0};
    for (; *text; ++text) {
        if (*text == '\n') g_system->console_out->output_string(g_system->console_out, L"\r");
        wide[0] = (uint8_t)*text;
        g_system->console_out->output_string(g_system->console_out, wide);
    }
}

static void put_number(const char *name, uint64_t value) {
    char text[19] = "0x";
    uint32_t at = 2;
    for (int shift = 60; shift >= 0; shift -= 4)
        if (value >> shift || shift == 0) text[at++] = "0123456789abcdef"[value >> shift & 15u];
    text[at] = 0;
    put(name);
    put(text);
}

/* ACPI's fields are not aligned. */
static uint64_t field(const uint8_t *table, uint32_t at, uint32_t bytes) {
    uint64_t value = 0;
    while (bytes--)
        value = value << 8 | table[at + bytes];
    return value;
}

static const uint8_t *acpi_table(const char signature[4]) {
    const uint8_t *rsdp = 0;
    for (uint64_t i = 0; i < g_system->tables; ++i) {
        const uint8_t *a = (const uint8_t *)&g_system->table[i].guid, *b = (const uint8_t *)&kAcpi20Table;
        uint32_t same = 0;
        while (same < sizeof(kAcpi20Table) && a[same] == b[same])
            ++same;
        if (same == sizeof(kAcpi20Table)) rsdp = g_system->table[i].table;
    }
    if (!rsdp) return 0;
    const uint8_t *xsdt = (const uint8_t *)field(rsdp, 24, 8);
    for (uint32_t at = 36; at + 8u <= field(xsdt, 4, 4); at += 8u) {
        const uint8_t *table = (const uint8_t *)field(xsdt, at, 8);
        if (field(table, 0, 4) == field((const uint8_t *)signature, 0, 4)) return table;
    }
    return 0;
}

static int same(const char *what, uint64_t here, uint64_t wanted) {
    if (here == wanted) return 1;
    put(what);
    put_number(" here: ", here);
    put_number(", in the payload: ", wanted);
    put("\n");
    return 0;
}

static int right_machine(const struct payload *p) {
    const uint8_t *spcr = acpi_table("SPCR"), *madt = acpi_table("APIC");
    if (!spcr || !madt) {
        put("no SPCR or MADT\n");
        return 0;
    }
    uint64_t gicd = 0, gicr = 0, gicr_bytes = 0;
    for (uint32_t at = 44; at + 2u <= field(madt, 4, 4) && madt[at + 1u] >= 2u; at += madt[at + 1u]) {
        if (madt[at] == 0x0c) gicd = field(madt, at + 8u, 8);
        if (madt[at] == 0x0e) {
            gicr = field(madt, at + 4u, 8);
            gicr_bytes = field(madt, at + 12u, 4);
        }
    }
    const uint64_t mpidr = READ(mpidr_el1) & 0xff00ffffffULL;
    int ok = same("exception level", READ(CurrentEL) >> 2 & 3u, 2);
    ok &= same("UART", field(spcr, 44, 8), p->uart);
    ok &= same("GIC distributor", gicd, p->gicd);
    ok &= same("GIC redistributors", gicr, p->gicr);
    ok &= same("their size", gicr_bytes, p->gicr_bytes);
    ok &= same("boot CPU", mpidr, p->boot_mpidr);
    ok &= same("timer frequency", READ(cntfrq_el0), p->timer_hz);
    if (!ok || p->boot_frame >= gicr_bytes / GICR_FRAME) return 0;
    const uint64_t type = *(const volatile uint64_t *)(gicr + p->boot_frame * GICR_FRAME + 8u);
    return same("the boot CPU's redistributor", (type >> 32 & 0xffffffu) | (type >> 56) << 32, mpidr);
}

static int inside(uint64_t pa, uint64_t bytes, uint64_t first, uint64_t all) {
    return pa >= first && bytes <= all && pa - first <= all - bytes;
}

static int good_header(const struct payload *p) {
    if (p->magic != PAYLOAD_MAGIC || p->version != PAYLOAD_VERSION) return 0;
    if (p->pieces == 0u || p->pieces > PAYLOAD_MOST_PIECES) return 0;
    if ((p->region | p->region_bytes | p->loaded_bytes) % PAGE != 0u || p->region_bytes == 0u) return 0;
    if (p->region + p->region_bytes < p->region || p->loaded_bytes > p->region_bytes) return 0;
    for (uint32_t i = 0; i < p->pieces; ++i)
        if (!inside(p->piece[i].to, p->piece[i].bytes, p->region, p->loaded_bytes)) return 0;
    if (p->card_ram_bytes != 0u) {
        const uint64_t end = p->card_ram + p->card_ram_bytes;
        if ((p->card_ram | p->card_ram_bytes) % PAGE != 0u || end < p->card_ram) return 0;
        if (p->card_ram < p->region + p->region_bytes && p->region < end) return 0;
    }
    if (p->clock % 4u != 0u || !inside(p->clock, 4u, p->region, p->loaded_bytes)) return 0;
    return inside(p->entry, 4u, p->region, p->loaded_bytes);
}

static efi_status open_payload(const struct efi_loaded_image *self, struct efi_file **file) {
    struct efi_file_system *system;
    struct efi_file *root;
    efi_status status = g_boot->handle_protocol(self->device, &kFileSystemProtocol, (void **)&system);
    if (EFI_ERROR(status)) return status;
    status = system->open_volume(system, &root);
    if (EFI_ERROR(status)) return status;
    status = root->open(root, file, L"\\EFI\\malum\\payload.bin", EFI_FILE_MODE_READ, 0);
    root->close(root);
    return status;
}

static efi_status read_at(struct efi_file *file, uint64_t from, void *to, uint64_t bytes) {
    uint64_t got = bytes;
    efi_status status = file->set_position(file, from);
    if (!EFI_ERROR(status)) status = file->read(file, &got, to);
    if (EFI_ERROR(status)) return status;
    return got == bytes ? 0 : EFI_END_OF_FILE;
}

/* Seconds since 1970, or 0. A clock without a time zone is taken as UTC, which is how Linux sets it. */
static uint32_t now(void) {
    struct efi_time t;
    if (EFI_ERROR(g_system->runtime_services->get_time(&t, 0))) return 0;
    if (t.year < 1970u || t.year > 2105u || t.month < 1u || t.month > 12u || t.day < 1u || t.day > 31u)
        return 0;
    if (t.hour > 23u || t.minute > 59u || t.second > 59u) return 0;
    /* Years from March on, so that the leap day is the last one */
    const uint64_t year = t.month > 2u ? t.year : t.year - 1u, month = (t.month + 9u) % 12u;
    const uint64_t days =
        year * 365u + year / 4u - year / 100u + year / 400u + (month * 153u + 2u) / 5u + t.day - 1u;
    int64_t seconds = (int64_t)(days - 719468u) * 86400 + t.hour * 3600 + t.minute * 60 + t.second;
    if (t.zone != EFI_UNSPECIFIED_TIMEZONE) seconds += t.zone * 60;
    return seconds > 0 ? (uint32_t)seconds : 0;
}

/* The kernel starts with its caches off. */
static void clean(uint64_t pa, uint64_t bytes) {
    const uint64_t step = 4ULL << (READ(ctr_el0) >> 16 & 15u);
    for (uint64_t p = pa & ~(step - 1u); p < pa + bytes; p += step)
        __asm__ volatile("dc civac, %0" ::"r"(p) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
}

/* Is all of it RAM that nobody uses once the boot services are gone? Descriptors don't overlap. */
static int free_later(const uint8_t *map, uint64_t map_bytes, uint64_t step, uint64_t first, uint64_t bytes) {
    uint64_t found = 0;
    for (uint64_t at = 0; at + step <= map_bytes; at += step) {
        const struct efi_memory_descriptor *d = (const void *)(map + at);
        if (d->type != EFI_CONVENTIONAL_MEMORY &&
            (d->type < EFI_LOADER_CODE || d->type > EFI_BOOT_SERVICES_DATA))
            continue;
        uint64_t from = d->physical_start, to = from + d->pages * PAGE;
        if (from < first) from = first;
        if (to > first + bytes) to = first + bytes;
        if (from < to) found += to - from;
    }
    return found == bytes;
}

static efi_status leave_uefi(efi_handle image, const struct payload *p) {
    static _Alignas(16) uint8_t map[64 * 1024];
    efi_status status = EFI_ABORTED;
    /* The first call may change the map, and then it wants the new one (7.4.6). */
    for (int i = 0; i < 2 && EFI_ERROR(status); ++i) {
        uint64_t map_bytes = sizeof(map), key = 0, step = 0;
        uint32_t version = 0;
        status = g_boot->get_memory_map(&map_bytes, map, &key, &step, &version);
        if (EFI_ERROR(status)) return status;
        if (!free_later(map, map_bytes, step, p->region, p->region_bytes)) return EFI_NOT_FOUND;
        if (!free_later(map, map_bytes, step, p->card_ram, p->card_ram_bytes)) return EFI_NO_MAPPING;
        status = g_boot->exit_boot_services(image, key);
    }
    return status;
}

static efi_status start(efi_handle image) {
    static struct payload p;
    struct efi_loaded_image *self;
    struct efi_file *file;
    efi_status status = g_boot->handle_protocol(image, &kLoadedImageProtocol, (void **)&self);
    if (EFI_ERROR(status)) return status;
    status = open_payload(self, &file);
    if (EFI_ERROR(status)) {
        put("cannot open \\EFI\\malum\\payload.bin\n");
        return status;
    }
    status = read_at(file, 0, &p, sizeof(p));
    if (EFI_ERROR(status) || !good_header(&p)) {
        put("payload.bin is damaged, or from another version\n");
        file->close(file);
        return EFI_LOAD_ERROR;
    }
    if (!right_machine(&p)) {
        put("payload.bin was made for another machine\n");
        file->close(file);
        return EFI_UNSUPPORTED;
    }
    uint64_t region = p.region;
    status = g_boot->allocate_pages(EFI_ALLOCATE_ADDRESS, EFI_LOADER_DATA, p.loaded_bytes / PAGE, &region);
    if (EFI_ERROR(status)) {
        put_number("UEFI uses the RAM from ", p.region);
        put("\n");
        file->close(file);
        return status;
    }
    for (uint32_t i = 0; i < p.pieces && !EFI_ERROR(status); ++i) {
        put_number("  ", p.piece[i].bytes);
        put_number(" bytes to ", p.piece[i].to);
        put("\n");
        status = read_at(file, p.piece[i].from, (void *)p.piece[i].to, p.piece[i].bytes);
    }
    file->close(file);
    if (!EFI_ERROR(status)) {
        const uint32_t seconds = now();
        if (!seconds) put("UEFI has no time: macOS starts in 1970\n");
        *(volatile uint32_t *)p.clock = seconds;
        put("leaving UEFI\n");
        status = leave_uefi(image, &p);
    }
    if (EFI_ERROR(status)) {
        if (status == EFI_NOT_FOUND) put("not all of the kernel's RAM is free: try --ram with less\n");
        if (status == EFI_NO_MAPPING) put("the graphics card's RAM is not free: start without --card\n");
        g_boot->free_pages(region, p.loaded_bytes / PAGE);
        return status;
    }
    __asm__ volatile("msr daifset, #0xf");
    clean(p.region, p.loaded_bytes);
    clean((uint64_t)self->image_base, self->image_bytes);
    enter_stub(p.entry);
}

efi_status efi_main(efi_handle image, struct efi_system_table *system) {
    g_system = system;
    g_boot = system->boot_services;
    put("\nMalum for Ampere Altra\n");
    const efi_status status = start(image);
    put_number("not started, status ", status);
    put(". Back to UEFI in 10 seconds\n");
    g_boot->stall(10u * 1000u * 1000u);
    return status;
}
