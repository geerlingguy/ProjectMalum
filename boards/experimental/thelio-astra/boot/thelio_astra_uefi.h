/* SPDX-License-Identifier: MIT */
#pragma once
/* The part of UEFI that the loader uses, written from the UEFI Specification 2.10. Functions that it doesn't call are `void *`. */

#include <stdint.h>

typedef uint64_t efi_status; /* the top bit is set in an error */
typedef void *efi_handle;
typedef uint16_t efi_char; /* L"" with -fshort-wchar, which is what the Windows target has */

#define EFI_ERROR(status) ((int64_t)(status) < 0)
#define EFI_ERROR_CODE(n) (1ULL << 63 | (n))
#define EFI_LOAD_ERROR EFI_ERROR_CODE(1)
#define EFI_UNSUPPORTED EFI_ERROR_CODE(3)
#define EFI_NOT_FOUND EFI_ERROR_CODE(14)
#define EFI_NO_MAPPING EFI_ERROR_CODE(17)
#define EFI_ABORTED EFI_ERROR_CODE(21)
#define EFI_END_OF_FILE EFI_ERROR_CODE(31)

struct efi_guid {
    uint32_t a;
    uint16_t b, c;
    uint8_t d[8];
};

struct efi_table_header {
    uint64_t signature;
    uint32_t revision, size, crc32, reserved;
};

struct efi_text_output {
    void *reset;
    efi_status (*output_string)(struct efi_text_output *self, const efi_char *text);
};

enum { EFI_ALLOCATE_ADDRESS = 2 };
/* 7.2, EFI_MEMORY_TYPE */
enum { EFI_LOADER_CODE = 1, EFI_LOADER_DATA = 2, EFI_BOOT_SERVICES_DATA = 4, EFI_CONVENTIONAL_MEMORY = 7 };

struct efi_memory_descriptor {
    uint32_t type;
    uint64_t physical_start, virtual_start, pages, attribute;
};

struct efi_boot_services { /* 4.4 */
    struct efi_table_header header;
    void *raise_tpl, *restore_tpl;
    efi_status (*allocate_pages)(uint32_t how, uint32_t type, uint64_t pages, uint64_t *address);
    efi_status (*free_pages)(uint64_t address, uint64_t pages);
    efi_status (*get_memory_map)(uint64_t *bytes, void *map, uint64_t *key, uint64_t *descriptor_bytes,
                                 uint32_t *descriptor_version);
    void *allocate_pool, *free_pool;
    void *create_event, *set_timer, *wait_for_event, *signal_event, *close_event, *check_event;
    void *install_protocol, *reinstall_protocol, *uninstall_protocol;
    efi_status (*handle_protocol)(efi_handle handle, const struct efi_guid *protocol, void **interface);
    void *reserved, *register_protocol_notify, *locate_handle, *locate_device_path,
        *install_configuration_table;
    void *load_image, *start_image, *exit, *unload_image;
    efi_status (*exit_boot_services)(efi_handle image, uint64_t key);
    void *get_next_monotonic_count;
    efi_status (*stall)(uint64_t microseconds);
};

struct efi_time { /* 8.3, EFI_TIME */
    uint16_t year;
    uint8_t month, day, hour, minute, second, pad1;
    uint32_t nanosecond;
    int16_t zone; /* minutes that UTC is ahead of this time */
    uint8_t daylight, pad2;
};
enum { EFI_UNSPECIFIED_TIMEZONE = 0x7ff };

struct efi_runtime_services { /* 4.5 */
    struct efi_table_header header;
    efi_status (*get_time)(struct efi_time *time, void *capabilities);
};

struct efi_configuration_table {
    struct efi_guid guid;
    const void *table;
};

struct efi_system_table { /* 4.3 */
    struct efi_table_header header;
    void *firmware_vendor;
    uint32_t firmware_revision;
    efi_handle console_in_handle;
    void *console_in;
    efi_handle console_out_handle;
    struct efi_text_output *console_out;
    efi_handle standard_error_handle;
    void *standard_error;
    struct efi_runtime_services *runtime_services;
    struct efi_boot_services *boot_services;
    uint64_t tables;
    const struct efi_configuration_table *table;
};

struct efi_loaded_image { /* 9.1 */
    uint32_t revision;
    efi_handle parent;
    struct efi_system_table *system_table;
    efi_handle device;
    void *file_path, *reserved;
    uint32_t load_options_bytes;
    void *load_options, *image_base;
    uint64_t image_bytes;
};

struct efi_file { /* 13.5 */
    uint64_t revision;
    efi_status (*open)(struct efi_file *self, struct efi_file **opened, const efi_char *name, uint64_t mode,
                       uint64_t attributes);
    efi_status (*close)(struct efi_file *self);
    void *delete_file;
    efi_status (*read)(struct efi_file *self, uint64_t *bytes, void *buffer);
    void *write, *get_position;
    efi_status (*set_position)(struct efi_file *self, uint64_t position);
};
enum { EFI_FILE_MODE_READ = 1 };

struct efi_file_system { /* 13.4 */
    uint64_t revision;
    efi_status (*open_volume)(struct efi_file_system *self, struct efi_file **root);
};

/* clang-format off */
static const struct efi_guid kLoadedImageProtocol = {0x5b1b31a1, 0x9562, 0x11d2, {0x8e, 0x3f, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const struct efi_guid kFileSystemProtocol = {0x964e5b22, 0x6459, 0x11d2, {0x8e, 0x39, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const struct efi_guid kAcpi20Table = {0x8868e871, 0xe4f1, 0x11d3, {0xbc, 0x22, 0x00, 0x80, 0xc7, 0x3c, 0x88, 0x81}};
/* clang-format on */
