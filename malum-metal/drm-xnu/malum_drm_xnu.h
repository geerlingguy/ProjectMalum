/* Project Malum — libdrm-xnu: the slice of libdrm that Mesa's V3D drivers use, implemented over the
 * RavynV3DAccelerator IOKit user client instead of a Linux DRM render node.
 *
 * Mesa calls drmIoctl()/drmSyncobj*()/drmPrime*() exactly as on Linux; buffer mapping goes through
 * malum_drm_mmap() (one small Mesa patch replaces os_mmap() on the DRM fd). Our kernel runs every job
 * synchronously, so sync objects are always signaled and WAIT_BO returns at once.
 */
#pragma once

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Open the V3D device. Returns a real file descriptor (one end of a private pipe, used as a token)
 * that Mesa treats as its DRM fd; dup()s of it are accepted too, or -1 with errno set. */
int malum_drm_open(void);
void malum_drm_close(int fd);

/* Map / unmap a buffer object. `offset` is the fake offset DRM_IOCTL_V3D_MMAP_BO returned. */
void *malum_drm_mmap(void *addr, size_t length, int prot, int flags, int fd, uint64_t offset);
int malum_drm_munmap(void *addr, size_t length);

/* Job counters since the last call (then reset): CL/TFU/CSD jobs, BOs referenced, BO cache syncs issued,
 * kernel-reported GPU time, time in the kernel call, and time in cache maintenance around it. */
struct malum_drm_stats {
    uint32_t jobs[3];
    uint32_t bos, synced;
    uint64_t gpu_us, call_us, sync_us;
};
void malum_drm_take_stats(struct malum_drm_stats *out);
/* Jobs submitted since the device was opened. */
uint64_t malum_drm_jobs_total(void);

/* libdrm API (subset). Same signatures as xf86drm.h. */
int drmIoctl(int fd, unsigned long request, void *arg);

typedef struct _drmVersion {
    int version_major;
    int version_minor;
    int version_patchlevel;
    int name_len;
    char *name;
    int date_len;
    char *date;
    int desc_len;
    char *desc;
} drmVersion, *drmVersionPtr;
drmVersionPtr drmGetVersion(int fd);
void drmFreeVersion(drmVersionPtr v);
int drmGetCap(int fd, uint64_t capability, uint64_t *value);

int drmSyncobjCreate(int fd, uint32_t flags, uint32_t *handle);
int drmSyncobjDestroy(int fd, uint32_t handle);
int drmSyncobjHandleToFD(int fd, uint32_t handle, int *obj_fd);
int drmSyncobjFDToHandle(int fd, int obj_fd, uint32_t *handle);
int drmSyncobjImportSyncFile(int fd, uint32_t handle, int sync_file_fd);
int drmSyncobjExportSyncFile(int fd, uint32_t handle, int *sync_file_fd);
int drmSyncobjWait(int fd, uint32_t *handles, unsigned num_handles, int64_t timeout_nsec, unsigned flags,
                   uint32_t *first_signaled);
int drmSyncobjReset(int fd, const uint32_t *handles, uint32_t handle_count);
int drmSyncobjSignal(int fd, const uint32_t *handles, uint32_t handle_count);
/* Timelines are not advertised (DRM_CAP_SYNCOBJ_TIMELINE = 0); these exist so Mesa's sync provider links. */
int drmSyncobjTimelineSignal(int fd, const uint32_t *handles, uint64_t *points, uint32_t handle_count);
int drmSyncobjTimelineWait(int fd, uint32_t *handles, uint64_t *points, unsigned num_handles,
                           int64_t timeout_nsec, unsigned flags, uint32_t *first_signaled);
int drmSyncobjQuery2(int fd, uint32_t *handles, uint64_t *points, uint32_t handle_count, uint32_t flags);
int drmSyncobjTransfer(int fd, uint32_t dst_handle, uint64_t dst_point, uint32_t src_handle,
                       uint64_t src_point, uint32_t flags);

int drmPrimeHandleToFD(int fd, uint32_t handle, uint32_t flags, int *prime_fd);
int drmPrimeFDToHandle(int fd, int prime_fd, uint32_t *handle);

#ifdef __cplusplus
}
#endif
