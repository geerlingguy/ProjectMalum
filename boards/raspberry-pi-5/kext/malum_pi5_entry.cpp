/* Clean-room Raspberry Pi 5 (BCM2712) hardware bundle entry point for macOS 27.2.1 (vma2).
 *
 * Hooked at bsd_init's call to _IOFindBSDRoot:
 *   - No-op on non-Pi5 platforms (QEMU/virtual): requires explicit boot-arg `malum_pi5=1`.
 *   - On Raspberry Pi 5:
 *       1. VideoCore Property Mailbox (clocks, thermal watchdog, board rev)
 *       2. BCM2712 SDHCI v3.0 microSD block storage (`MalumPi5SDHCI` -> disk0/APFS)
 *       3. Broadcom VideoCore VII V3D 7.1.7 GPU + MMU + TFU/CSD self-tests +
 *          `MalumV3DAccelerator` / `IOAccelV3DUserClient`
 *   - Proceeds straight into _IOFindBSDRoot() so APFS mounts the root volume cleanly!
 */

#include "addon_slot.h"
#include "apple_usb.hpp"
#include "bluetooth_cyw43455.hpp"
#include "boot_device.hpp"
#include "display_bcm2712.hpp"
#include "eth_rp1_macb.hpp"
#include "freeze_probe.hpp"
#include "hdmi_audio_bcm2712.hpp"
#include "wifi_bcm43455.hpp"
#include "wifi_native.hpp"
#include "xhci_rp1.hpp"
#include "malum_v3d_service.hpp"
#include "netdisk.hpp"
#include "nvme_drive.hpp"
#include "header_rp1.hpp"
#include "pcie2_diag_log.hpp"
#include "pwrbtn_bcm2712.hpp"
#include "radio_pins.hpp"
#include "nvram_controller.hpp"
#include "rtc_bcm2712.hpp"
#include "sdhci_bcm2712.hpp"
#include "shutdown_pi5.hpp"
#include "smc_pi5.hpp"
#include "status_bcm2712.hpp"
#include "sysinfo_pi5.hpp"
#include "trap_census.hpp"
#include "usb_storage_rp1.hpp"
#include "v3d71_hw.hpp"
#include "vc_mailbox.hpp"
#include "wake_on_lan_pi5.hpp"
#include "watchdog_bcm2712.hpp"
#include "led_bcm2712.hpp"
#include "vma2_kpi.hpp"

/* The platform device already exists at bsd_init. Replace only the public
 * OSString. The device tree and the platform UUID keep their original values. */
static void publish_board_serial() noexcept {
    char serial[17];
    if (!malum::mbox::get_board_serial(serial)) {
        malum::klog("[MALUM-ID] board serial unavailable\n");
        return;
    }
    auto *match = kpi_IOService_serviceMatching("IOPlatformExpertDevice", nullptr);
    auto *dev = match ? kpi_IOService_copyMatchingService(match) : nullptr;
    if (match) kpi_OSObject_release(reinterpret_cast<malum::OSObject *>(match));
    const bool ok = dev && kpi_IORegistryEntry_setPropStr(dev, "IOPlatformSerialNumber", serial);
    if (dev) kpi_OSObject_release(reinterpret_cast<malum::OSObject *>(dev));
    malum::klog("[MALUM-ID] Pi serial=%s IOPlatformSerialNumber=%s\n", serial, ok ? "published" : "failed");
}

/* Volatile: an installer fills the slot in the finished image. */
extern "C" const volatile addon_slot malum_addon_slot;

static int addon_view(addon_scanout *out) {
    return malum::display::addon_view(*out);
}

static int32_t addon_target(uintptr_t owner, addon_scanout *out) {
    using malum::display::ScanoutResult;
    switch (malum::display::addon_target(owner, *out)) {
    case ScanoutResult::kOk:
        return malum::kIOReturnSuccess;
    case ScanoutResult::kUnavailable:
        return malum::kIOReturnNotReady;
    case ScanoutResult::kBadState:
        return malum::kIOReturnBusy;
    case ScanoutResult::kBusy:
        break;
    }
    return malum::kIOReturnError;
}

static int addon_flip(uintptr_t owner, uint32_t index) {
    return malum::display::addon_flip(owner, index) == malum::display::ScanoutResult::kOk;
}

static void addon_release(uintptr_t owner) {
    malum::display::scanout_release(owner);
}

static const addon_host kAddonHost = {
    .bytes = sizeof(addon_host),
    .reserved = 0,
    .name = "malum",
    .kext_lock = reinterpret_cast<void *const *>(&kpi_OSKext_sKextLock),
    .scanout_view = addon_view,
    .scanout_target = addon_target,
    .scanout_flip = addon_flip,
    .scanout_release = addon_release,
    .monitor = nullptr,
    .display_view = nullptr,
    .display_monitor = nullptr,
    .display_target = nullptr,
    .display_flip = nullptr,
    .displays = 0,
    .displays_in_ram = 0,
    .display_off = nullptr,
    .card = nullptr, /* the add-on looks behind PCIe1 itself */
};

static void start_addon() noexcept {
    const uint32_t entry = malum_addon_slot.entry;
    if (entry)
        reinterpret_cast<addon_entry_t>(reinterpret_cast<uintptr_t>(&malum_addon_slot) + entry)(&kAddonHost);
}

extern "C" int malum_pi5_before_find_bsd_root(char *rootName, unsigned int rootNameSize, uint32_t *rootDev,
                                              uint32_t *flags) {
    static bool s_initialized = false;
    static bool s_pi5_active = false;
    if (!s_initialized) {
        s_initialized = true;
        int is_pi5 = 0;
        if (kpi_PE_parse_boot_argn("malum_pi5", &is_pi5, sizeof(is_pi5)) && is_pi5 == 1) {
            s_pi5_active = true;
            auto elapsed_ms = [](uint64_t t0) noexcept -> uint32_t {
                return static_cast<uint32_t>((malum::now_usec() - t0) / 1000ULL);
            };
            const uint64_t t_boot = malum::now_usec();
            malum::klog("[MALUM-PI5] macOS 27.2.1 BCM2712 native driver suite starting...\n");
            malum::bootdev::init();
            static malum::status::Stages stages{};
            static uint32_t s_async_pending = 0u;
            int sync_boot = 0;
            (void)kpi_PE_parse_boot_argn("malum_sync_boot", &sync_boot, sizeof(sync_boot));

            uint64_t t0 = malum::now_usec();
            malum::klog("[MALUM-PI5] Stage 1: VideoCore Property Mailbox...\n");
            stages.mailbox = malum::mbox::init();
            if (stages.mailbox) {
                publish_board_serial();
                malum::sysinfo::publish();
            }
            const uint32_t ms_mbox = elapsed_ms(t0);

            t0 = malum::now_usec();
            malum::klog("[MALUM-PI5] Stage 1b: DA9091 PMIC Hardware RTC (IORTC)...\n");
            stages.rtc = malum::rtc::register_rtc();
            malum::nvram::register_controller();
            const uint32_t ms_rtc = elapsed_ms(t0);

            t0 = malum::now_usec();
            malum::klog("[MALUM-PI5] Stage 2: BCM2712 SDHCI microSD...\n");
            malum::radio::init_pins(); /* before the first driver with a thread that writes a shared pin */
            stages.sd = malum::sdhci::register_service();
            stages.led = malum::led::init();
            const uint32_t ms_sd = elapsed_ms(t0);

            t0 = malum::now_usec();
            malum::klog("[MALUM-PI5] Stage 2b: BCM2712 PCIe1 NVMe 1.4+...\n");
            stages.nvme = malum::nvme::register_nvme();
            const uint32_t ms_nvme = elapsed_ms(t0);
            start_addon();
            (void)malum::sdhci::enable_interrupt();
            (void)malum::nvme::enable_interrupt();

            t0 = malum::now_usec();
            malum::klog("[MALUM-PI5] Stage 4: BCM2712 HDMI Display (IOBootFramebuffer)...\n");
            malum::eth::register_timesync_ethernet_stub();
            stages.display = malum::display::register_display();
            const uint32_t ms_disp = elapsed_ms(t0);

            /* Read-only PCIe2 (RP1 link) state as firmware left it, before the RP1 drivers start. */
            malum::pcie2diag::log_state("before RP1 drivers");

            uint32_t ms_v3d = 0u, ms_eth = 0u, ms_fan = 0u, ms_usb = 0u, ms_wifi = 0u;
            stages.apple_usb = malum::apple_usb::selected();

            auto run_v3d = [&]() noexcept {
                const uint64_t ts = malum::now_usec();
                malum::klog("[MALUM-PI5] Stage 3: Broadcom VideoCore VII V3D 7.1.7...\n");
                stages.v3d = malum::v3d::init();
                if (stages.v3d) stages.accelerator = malum::v3d_svc::register_service();
                ms_v3d = elapsed_ms(ts);
            };
            auto run_rp1 = [&]() noexcept {
                uint64_t ts = malum::now_usec();
                malum::klog("[MALUM-PI5] Stage 5: RP1 Cadence GEM Gigabit Ethernet (en0)...\n");
                stages.ethernet = malum::eth::register_ethernet();
                malum::netdisk::start();
                ms_eth = elapsed_ms(ts);

                ts = malum::now_usec();
                malum::klog("[MALUM-PI5] Stage 5b: Pi 5 fan (RP1 PWM1)...\n");
                stages.fan = malum::fan::init();
                ms_fan = elapsed_ms(ts);

                ts = malum::now_usec();
                if (stages.apple_usb) {
                    malum::klog("[MALUM-PI5] Stage 6: RP1 USB left to AppleUSBXHCIPCI (malum_usb=apple*)\n");
                } else {
                    malum::klog("[MALUM-PI5] Stage 6: RP1 USB 3.0 xHCI Host & Native HID...\n");
                    stages.usb = malum::xhci::register_usb();
                }
                ms_usb = elapsed_ms(ts);

                malum::klog("[MALUM-PI5] Stage 8c: RP1 40-pin header (GPIO/I2C/SPI/UART)...\n");
                stages.header = malum::header::start();
                /* Same registers again: anything latched during RP1 bring-up shows up here. */
                malum::pcie2diag::log_state("after RP1 drivers");
            };
            auto run_wifi_bt = [&]() noexcept {
                const uint64_t ts = malum::now_usec();
                const auto wifi_mode = malum::wifi_native::requested_mode();
                if (wifi_mode == malum::radio::WifiMode::Legacy) {
                    malum::klog(
                        "[MALUM-PI5] Stage 7: CYW43455 Wi-Fi, legacy en1 driver (malum_wifi=legacy)...\n");
                    stages.wifi = malum::wifi::register_wifi();
                } else if (wifi_mode == malum::radio::WifiMode::Off) {
                    malum::klog("[MALUM-PI5] Stage 7: Wi-Fi off (malum_wifi=off)\n");
                } else {
                    malum::klog("[MALUM-PI5] Stage 7: CYW43455 Wi-Fi...\n");
                    stages.wifi = malum::wifi_native::register_wifi();
                }
                ms_wifi = elapsed_ms(ts);

                if (malum::bt::enabled()) {
                    malum::klog("[MALUM-PI5] Stage 7b: CYW43455 Bluetooth...\n");
                    stages.bluetooth = malum::bt::register_bluetooth();
                }
            };

            if (sync_boot != 0) {
                run_v3d();
                run_rp1();
                run_wifi_bt();
            } else {
                /* Overlap non-root peripheral bring-up (V3D, RP1 Eth/Fan/Header/USB, Wi-Fi/BT) with
                 * IOFindBSDRoot; shutdown::register_quiesce() checks live per-driver state on halt. */
                __atomic_store_n(&s_async_pending, 3u, __ATOMIC_RELEASE);
                kpi_IOCreateThread(
                    [](void *) {
                        malum::klog("[MALUM-PI5] Stage 3 (async): Broadcom VideoCore VII V3D 7.1.7...\n");
                        stages.v3d = malum::v3d::init();
                        if (stages.v3d) stages.accelerator = malum::v3d_svc::register_service();
                        if (__atomic_sub_fetch(&s_async_pending, 1u, __ATOMIC_ACQ_REL) == 0u)
                            (void)malum::status::publish(stages);
                        kpi_IOExitThread();
                    },
                    nullptr);
                kpi_IOCreateThread(
                    [](void *) {
                        malum::klog("[MALUM-PI5] Stage 5 (async): RP1 Ethernet, fan, USB & header...\n");
                        stages.ethernet = malum::eth::register_ethernet();
                        malum::netdisk::start();
                        stages.fan = malum::fan::init();
                        if (!stages.apple_usb) stages.usb = malum::xhci::register_usb();
                        stages.header = malum::header::start();
                        if (__atomic_sub_fetch(&s_async_pending, 1u, __ATOMIC_ACQ_REL) == 0u)
                            (void)malum::status::publish(stages);
                        kpi_IOExitThread();
                    },
                    nullptr);
                kpi_IOCreateThread(
                    [](void *) {
                        const auto wifi_mode = malum::wifi_native::requested_mode();
                        if (wifi_mode == malum::radio::WifiMode::Legacy) {
                            malum::klog(
                                "[MALUM-PI5] Stage 7 (async): CYW43455 Wi-Fi, legacy en1 driver...\n");
                            stages.wifi = malum::wifi::register_wifi();
                        } else if (wifi_mode != malum::radio::WifiMode::Off) {
                            malum::klog("[MALUM-PI5] Stage 7 (async): CYW43455 Wi-Fi...\n");
                            stages.wifi = malum::wifi_native::register_wifi();
                        }
                        if (malum::bt::enabled()) {
                            malum::klog("[MALUM-PI5] Stage 7b (async): CYW43455 Bluetooth...\n");
                            stages.bluetooth = malum::bt::register_bluetooth();
                        }
                        if (__atomic_sub_fetch(&s_async_pending, 1u, __ATOMIC_ACQ_REL) == 0u)
                            (void)malum::status::publish(stages);
                        kpi_IOExitThread();
                    },
                    nullptr);
            }

            t0 = malum::now_usec();
            malum::klog("[MALUM-PI5] Stage 8: Pi 5 power button (HID Consumer Power)...\n");
            stages.power_button = malum::pwrbtn::register_power_button();
            const uint32_t ms_pwr = elapsed_ms(t0);

            malum::klog("[MALUM-PI5] Stage 8b: AppleSMC + HID thermal sensors...\n");
            stages.smc = malum::smc::start();
            /* Opt-in (malum_hdmi_audio=1): clean-room HDMI audio, see docs/CLEANROOM-HDMI-AUDIO.md. */
            if (malum::hdmi_audio::enabled()) {
                malum::klog("[MALUM-PI5] Stage 8d: BCM2712 HDMI audio (IOAudioFamily)...\n");
                stages.hdmi_audio = malum::hdmi_audio::register_device();
                if (!stages.hdmi_audio)
                    malum::klog("[MALUM-PI5] Stage 8d: HDMI audio not registered (reason in the "
                                "[MALUM-AUDIO] lines above); booting without it\n");
            }
            /* Shutdown handler inspects live driver pointers, safe with async non-root workers. */
            malum::shutdown::register_quiesce();
            /* Opt-in (malum_wol=1): Wake on LAN after a shutdown. */
            malum::wol::prepare();
            /* Opt-in (malum_hb=1): read-only GIC/timer heartbeat thread for silent freezes. */
            (void)malum::freeze_probe::start();
            /* Before the root mounts, so the flags are fixed before cc_fips_test or any user code runs. */
            (void)malum::trap_census::configure_shim();
            /* Opt-in (malum_trapstat=1): count the instructions the EL1 shim rewrites or emulates. */
            (void)malum::trap_census::start();

            stages.boot_init_ms = elapsed_ms(t_boot);
            if (!malum::status::publish(stages)) malum::klog("[MALUM-STATUS] publish failed\n");
            (void)malum::trap_census::publish_policy(); /* the policy, readable after the log wraps */
            malum::klog("[MALUM-PI5] Boot timings (ms): total=%u mbox=%u rtc=%u sd=%u nvme=%u v3d=%u "
                        "disp=%u eth=%u fan=%u usb=%u wifi=%u pwr=%u\n",
                        stages.boot_init_ms, ms_mbox, ms_rtc, ms_sd, ms_nvme, ms_v3d, ms_disp, ms_eth, ms_fan,
                        ms_usb, ms_wifi, ms_pwr);
            malum::klog("[MALUM-PI5] BCM2712 hardware bring-up complete -> entering IOFindBSDRoot\n");
        }
    }
    const int status = kpi_IOFindBSDRoot(rootName, rootNameSize, rootDev, flags);
    if (s_pi5_active) {
        uint64_t root_id = 0u;
        if (rootName && rootNameSize) {
            root_id = malum::bootdev::root_resolved(rootName);
            if (status == 0) malum::bootdev::publish_boot_uuid(root_id);
        }
        /* The panic makes the EL2 stub restart the Pi. */
        malum::nvme::panic_when_lost(status == 0 && rootNameSize &&
                                     malum::bootdev::root_is_on(malum::nvme::registry_id(), rootName));
        malum::bootdev::publish_other_disks(root_id, []() {
            malum::usb_stor::root_device_resolved();
            malum::sdhci::root_device_resolved();
            malum::nvme::root_device_resolved();
            malum::netdisk::root_device_resolved();
        });
        if (status == 0 && rootName && rootNameSize) malum::nvram::root_device_resolved(rootName);
        /* Not earlier: a freeze before this would come at every start, and the Pi would restart forever instead of
         * showing where it stopped. */
        if (status == 0) malum::watchdog::start();
    }
    return status;
}
