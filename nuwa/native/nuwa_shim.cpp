#include "nuwa_shim.h"

#include <chrono>
#include <condition_variable>
#include <cstring>
#include <mutex>
#include <string>
#include <vector>

#include "as_camera_sdk_api.h"
#include "as_camera_sdk_def.h"

namespace {

constexpr const char *kHp60cConfigFileName = "hp60c_v2_00_20230704_configEncrypt.json";

struct FrameBuffer {
    std::vector<uint8_t> data;
    int width = 0;
    int height = 0;
    int bytes_per_pixel = 0;
    uint64_t ts_ns = 0;
    bool valid = false;
};

struct NuwaDevice {
    AS_CAM_PTR handle = nullptr;

    std::mutex frame_mutex;
    std::condition_variable frame_cv;
    unsigned long long frame_seq = 0;
    FrameBuffer color;
    FrameBuffer depth;

    std::mutex attach_mutex;
    std::condition_variable attach_cv;
    bool attached = false;
    AS_CAM_ATTR_S attached_attr{};
};

// AS_SDK_Init() is process-global and has no matching "is initialized" query, so we
// guard it ourselves. We deliberately never call AS_SDK_Deinit() -- doing so would
// break any later nuwa_open() call in the same process for a negligible cleanup gain.
std::mutex g_sdk_init_mutex;
bool g_sdk_initialized = false;

bool ensure_sdk_initialized()
{
    std::lock_guard<std::mutex> lock(g_sdk_init_mutex);
    if (g_sdk_initialized) {
        return true;
    }
    if (AS_SDK_Init() != 0) {
        return false;
    }
    g_sdk_initialized = true;
    return true;
}

void on_attached(AS_CAM_ATTR_S *attr, void *private_data)
{
    auto *dev = static_cast<NuwaDevice *>(private_data);
    std::lock_guard<std::mutex> lock(dev->attach_mutex);
    if (!dev->attached) {
        dev->attached_attr = *attr;
        dev->attached = true;
        dev->attach_cv.notify_all();
    }
}

// The listener only runs for the brief window in nuwa_open() before we call
// AS_SDK_StopListener(), so a detach here is a no-op -- but the callback pointer
// must still be non-null in case the SDK calls it unconditionally.
void on_detached(AS_CAM_ATTR_S * /*attr*/, void * /*private_data*/) {}

// We stamp with our own steady_clock reading (matching Python's time.monotonic() on
// Linux, since both are CLOCK_MONOTONIC underneath) taken at copy time, rather than
// AS_Frame_s.ts, since the vendor SDK's clock domain (steady vs. system, epoch) isn't
// guaranteed comparable to the host process's -- and this shim always runs in-process
// with the Python caller, so a shared monotonic domain is what makes read_latest()'s
// staleness check meaningful.
uint64_t steady_now_ns()
{
    return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(
                                      std::chrono::steady_clock::now().time_since_epoch())
                                      .count());
}

void copy_frame_locked(FrameBuffer &dst, const AS_Frame_s &src)
{
    dst.data.assign(static_cast<const uint8_t *>(src.data), static_cast<const uint8_t *>(src.data) + src.size);
    dst.width = static_cast<int>(src.width);
    dst.height = static_cast<int>(src.height);
    dst.bytes_per_pixel =
        (src.width > 0 && src.height > 0) ? static_cast<int>(src.size / (src.width * src.height)) : 0;
    dst.ts_ns = steady_now_ns();
    dst.valid = true;
}

void on_new_frame(AS_CAM_PTR /*camera*/, const AS_SDK_Data_s *data, void *private_data)
{
    auto *dev = static_cast<NuwaDevice *>(private_data);
    std::lock_guard<std::mutex> lock(dev->frame_mutex);
    if (data->rgbImg.size > 0) {
        copy_frame_locked(dev->color, data->rgbImg);
    }
    if (data->depthImg.size > 0) {
        copy_frame_locked(dev->depth, data->depthImg);
    }
    dev->frame_seq++;
    dev->frame_cv.notify_all();
}

int copy_out(const FrameBuffer &frame, std::mutex &mutex, uint8_t *buf, int buf_capacity, int *out_width,
             int *out_height, int *out_size, uint64_t *out_ts_ns, int *out_bytes_per_pixel = nullptr)
{
    std::lock_guard<std::mutex> lock(mutex);
    if (!frame.valid) {
        return NUWA_NO_FRAME_YET;
    }
    *out_width = frame.width;
    *out_height = frame.height;
    *out_size = static_cast<int>(frame.data.size());
    *out_ts_ns = frame.ts_ns;
    if (out_bytes_per_pixel != nullptr) {
        *out_bytes_per_pixel = frame.bytes_per_pixel;
    }
    if (buf_capacity < *out_size) {
        return NUWA_BUFFER_TOO_SMALL;
    }
    std::memcpy(buf, frame.data.data(), frame.data.size());
    return NUWA_OK;
}

}  // namespace

extern "C" {

int nuwa_open(const char *config_dir, int timeout_ms, NuwaHandle *out_handle)
{
    *out_handle = nullptr;

    if (!ensure_sdk_initialized()) {
        return NUWA_ERR_SDK_INIT_FAILED;
    }

    auto *dev = new NuwaDevice();

    AS_LISTENER_CALLBACK_S listener_cb;
    listener_cb.onAttached = on_attached;
    listener_cb.onDetached = on_detached;
    listener_cb.privateData = dev;

    AS_SDK_StartListener(listener_cb, AS_LISTENNER_TYPE_USB, /*enumerate=*/true);

    {
        std::unique_lock<std::mutex> lock(dev->attach_mutex);
        bool got_device =
            dev->attach_cv.wait_for(lock, std::chrono::milliseconds(timeout_ms), [&] { return dev->attached; });
        AS_SDK_StopListener();
        if (!got_device) {
            delete dev;
            return NUWA_ERR_NO_CAMERA_FOUND;
        }
    }

    AS_CAM_PTR handle = nullptr;
    if (AS_SDK_CreateCamHandle(handle, &dev->attached_attr) != 0) {
        delete dev;
        return NUWA_ERR_CREATE_HANDLE_FAILED;
    }

    AS_SDK_CAM_MODEL_E model = AS_SDK_CAM_MODEL_UNKNOWN;
    AS_SDK_GetCameraModel(handle, model);
    if (model != AS_SDK_CAM_MODEL_HP60C) {
        AS_SDK_DestoryCamHandle(handle);
        delete dev;
        return NUWA_ERR_UNEXPECTED_MODEL;
    }

    std::string config_path = std::string(config_dir) + "/" + kHp60cConfigFileName;
    if (AS_SDK_OpenCamera(handle, config_path.c_str()) != 0) {
        AS_SDK_DestoryCamHandle(handle);
        delete dev;
        return NUWA_ERR_OPEN_CAMERA_FAILED;
    }

    AS_CAM_Stream_Cb_s stream_cb;
    stream_cb.callback = on_new_frame;
    stream_cb.privateData = dev;
    if (AS_SDK_RegisterStreamCallback(handle, &stream_cb) != 0) {
        AS_SDK_CloseCamera(handle);
        AS_SDK_DestoryCamHandle(handle);
        delete dev;
        return NUWA_ERR_REGISTER_CALLBACK_FAILED;
    }

    if (AS_SDK_StartStream(handle, /*type=*/0) != 0) {
        AS_SDK_CloseCamera(handle);
        AS_SDK_DestoryCamHandle(handle);
        delete dev;
        return NUWA_ERR_START_STREAM_FAILED;
    }

    dev->handle = handle;
    *out_handle = dev;
    return NUWA_OK;
}

void nuwa_close(NuwaHandle handle)
{
    if (handle == nullptr) {
        return;
    }
    auto *dev = static_cast<NuwaDevice *>(handle);
    AS_SDK_StopStream(dev->handle, 0);
    AS_SDK_CloseCamera(dev->handle);
    AS_SDK_DestoryCamHandle(dev->handle);
    delete dev;
}

int nuwa_wait_for_frame(NuwaHandle handle, int timeout_ms)
{
    if (handle == nullptr) {
        return NUWA_ERR_INVALID_HANDLE;
    }
    auto *dev = static_cast<NuwaDevice *>(handle);
    std::unique_lock<std::mutex> lock(dev->frame_mutex);
    unsigned long long start_seq = dev->frame_seq;
    bool got_frame = dev->frame_cv.wait_for(lock, std::chrono::milliseconds(timeout_ms),
                                             [&] { return dev->frame_seq != start_seq; });
    return got_frame ? NUWA_OK : NUWA_NO_FRAME_YET;
}

int nuwa_get_latest_color(NuwaHandle handle, uint8_t *buf, int buf_capacity, int *out_width, int *out_height,
                           int *out_size, uint64_t *out_ts_ns)
{
    if (handle == nullptr) {
        return NUWA_ERR_INVALID_HANDLE;
    }
    auto *dev = static_cast<NuwaDevice *>(handle);
    return copy_out(dev->color, dev->frame_mutex, buf, buf_capacity, out_width, out_height, out_size, out_ts_ns);
}

int nuwa_get_latest_depth(NuwaHandle handle, uint8_t *buf, int buf_capacity, int *out_width, int *out_height,
                           int *out_size, int *out_bytes_per_pixel, uint64_t *out_ts_ns)
{
    if (handle == nullptr) {
        return NUWA_ERR_INVALID_HANDLE;
    }
    auto *dev = static_cast<NuwaDevice *>(handle);
    return copy_out(dev->depth, dev->frame_mutex, buf, buf_capacity, out_width, out_height, out_size, out_ts_ns,
                     out_bytes_per_pixel);
}

int nuwa_get_serial(NuwaHandle handle, char *buf, int buf_size)
{
    if (handle == nullptr) {
        return NUWA_ERR_INVALID_HANDLE;
    }
    auto *dev = static_cast<NuwaDevice *>(handle);
    return AS_SDK_GetSerialNumber(dev->handle, buf, buf_size);
}

}  // extern "C"
