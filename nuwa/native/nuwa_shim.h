// extern "C" bridge between the Angstrong C++ camera SDK (libAngstrongCameraSdk.so,
// used by the Nuwa-HP60C) and ctypes. The vendor SDK has no C ABI and delivers frames
// via a background-thread callback; this shim buffers the latest color/depth frame
// pair behind a mutex so Python can poll it without touching C++ types directly.
#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef void *NuwaHandle;

enum NuwaStatus {
    NUWA_OK = 0,
    NUWA_NO_FRAME_YET = 1,
    NUWA_BUFFER_TOO_SMALL = 2,
    NUWA_ERR_SDK_INIT_FAILED = -1,
    NUWA_ERR_NO_CAMERA_FOUND = -2,
    NUWA_ERR_UNEXPECTED_MODEL = -3,
    NUWA_ERR_CREATE_HANDLE_FAILED = -4,
    NUWA_ERR_OPEN_CAMERA_FAILED = -5,
    NUWA_ERR_REGISTER_CALLBACK_FAILED = -6,
    NUWA_ERR_START_STREAM_FAILED = -7,
    NUWA_ERR_INVALID_HANDLE = -8,
};

// Waits up to `timeout_ms` for an HP60C to attach (already-connected devices fire
// immediately), opens it using the config file bundled in `config_dir`, and starts
// the color+depth stream. On success, writes a handle to `out_handle` (NuwaStatus::NUWA_OK).
int nuwa_open(const char *config_dir, int timeout_ms, NuwaHandle *out_handle);

// Stops the stream, closes the camera, and frees the handle. Safe to call once per
// successful nuwa_open(); does not touch other handles or global SDK state.
void nuwa_close(NuwaHandle handle);

// Blocks until a new color+depth frame pair has arrived since the last call (or
// since nuwa_open() if never called), or until `timeout_ms` elapses.
// Returns NUWA_OK on a new frame, NUWA_NO_FRAME_YET on timeout.
int nuwa_wait_for_frame(NuwaHandle handle, int timeout_ms);

// Copies the most recently received color frame (raw BGR8, width*height*3 bytes)
// into `buf`. If `buf_capacity` is too small, no copy happens but out_width/
// out_height/out_size are still filled so the caller can retry with a bigger buffer.
int nuwa_get_latest_color(NuwaHandle handle, uint8_t *buf, int buf_capacity, int *out_width, int *out_height,
                           int *out_size, uint64_t *out_ts_ns);

// Same as nuwa_get_latest_color but for the depth stream. `out_bytes_per_pixel` is
// 2 for raw uint16 millimeters or 4 for float32 meters, depending on device config.
int nuwa_get_latest_depth(NuwaHandle handle, uint8_t *buf, int buf_capacity, int *out_width, int *out_height,
                           int *out_size, int *out_bytes_per_pixel, uint64_t *out_ts_ns);

// Writes the camera's serial number (NUL-terminated) into buf.
int nuwa_get_serial(NuwaHandle handle, char *buf, int buf_size);

#ifdef __cplusplus
}
#endif
