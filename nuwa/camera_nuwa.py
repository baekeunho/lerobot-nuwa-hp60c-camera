# Copyright 2024 The HuggingFace Inc. team. All rights reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
Provides the NuwaCamera class for capturing color and depth frames from the
Nuwa-HP60C depth camera (Angstrong HP60C hardware).
"""

import ctypes
import logging
import time
from pathlib import Path
from typing import Any

import numpy as np  # type: ignore  # TODO: add type stubs for numpy
from numpy.typing import NDArray  # type: ignore  # TODO: add type stubs for numpy.typing

from lerobot.utils.decorators import check_if_already_connected, check_if_not_connected
from lerobot.utils.errors import DeviceNotConnectedError

from ..camera import Camera
from ..configs import ColorMode
from .configuration_nuwa import NuwaCameraConfig

logger = logging.getLogger(__name__)

_NATIVE_DIR = Path(__file__).resolve().parent / "native"
_SHIM_PATH = _NATIVE_DIR / "build" / "libnuwa_shim.so"
_CONFIG_DIR = _NATIVE_DIR / "vendor" / "config"

# Mirrors NuwaStatus in native/nuwa_shim.h.
_NUWA_OK = 0
_NUWA_NO_FRAME_YET = 1
_NUWA_BUFFER_TOO_SMALL = 2
_ERROR_MESSAGES = {
    -1: "SDK init failed",
    -2: "no HP60C camera found within the connect timeout",
    -3: "attached Angstrong camera is not an HP60C",
    -4: "failed to create camera handle",
    -5: "failed to open camera (bad config file, or device busy/permission denied)",
    -6: "failed to register the stream callback",
    -7: "failed to start the stream",
    -8: "invalid camera handle",
}


def _load_shim() -> ctypes.CDLL | None:
    if not _SHIM_PATH.exists():
        return None

    lib = ctypes.CDLL(str(_SHIM_PATH))

    lib.nuwa_open.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    lib.nuwa_open.restype = ctypes.c_int
    lib.nuwa_close.argtypes = [ctypes.c_void_p]
    lib.nuwa_close.restype = None
    lib.nuwa_wait_for_frame.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.nuwa_wait_for_frame.restype = ctypes.c_int

    common_frame_args = [
        ctypes.c_void_p,  # handle
        ctypes.c_char_p,  # buf
        ctypes.c_int,  # buf_capacity
        ctypes.POINTER(ctypes.c_int),  # out_width
        ctypes.POINTER(ctypes.c_int),  # out_height
        ctypes.POINTER(ctypes.c_int),  # out_size
    ]
    lib.nuwa_get_latest_color.argtypes = [*common_frame_args, ctypes.POINTER(ctypes.c_uint64)]  # out_ts_ns
    lib.nuwa_get_latest_color.restype = ctypes.c_int
    lib.nuwa_get_latest_depth.argtypes = [
        *common_frame_args,
        ctypes.POINTER(ctypes.c_int),  # out_bytes_per_pixel
        ctypes.POINTER(ctypes.c_uint64),  # out_ts_ns
    ]
    lib.nuwa_get_latest_depth.restype = ctypes.c_int
    lib.nuwa_get_serial.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    lib.nuwa_get_serial.restype = ctypes.c_int

    return lib


_shim = _load_shim()
NUWA_SHIM_AVAILABLE = _shim is not None


class NuwaCamera(Camera):
    """
    Manages a Nuwa-HP60C depth camera (Angstrong HP60C hardware).

    Angstrong ships no Python bindings for this camera, only a C++ SDK and a ROS
    node built on top of it. This class talks to the vendor SDK through a small
    compiled shim (`native/nuwa_shim.cpp`, built into `native/build/libnuwa_shim.so`)
    that buffers the latest color and depth frame pair and exposes them over ctypes.

    Only one HP60C per host is currently supported: `connect()` opens the first HP60C
    that attaches within `connect_timeout_s`.

    Use `lerobot-find-cameras` is not supported for this backend; camera detection isn't
    exposed by the shim beyond opening the device.

    Example:
        ```python
        from lerobot.cameras.nuwa import NuwaCamera, NuwaCameraConfig

        config = NuwaCameraConfig(use_rgb=True, use_depth=True)
        camera = NuwaCamera(config)
        camera.connect()

        color_image = camera.read()
        depth_map = camera.read_depth()
        ```
    """

    def __init__(self, config: NuwaCameraConfig):
        if not NUWA_SHIM_AVAILABLE:
            raise ImportError(
                f"The Nuwa camera shim library was not found at {_SHIM_PATH}. Build it with:\n"
                f"  cmake -S {_NATIVE_DIR} -B {_NATIVE_DIR / 'build'}\n"
                f"  cmake --build {_NATIVE_DIR / 'build'}"
            )
        super().__init__(config)

        self.config = config
        self.color_mode = config.color_mode
        self.use_rgb = config.use_rgb
        self.use_depth = config.use_depth
        self.connect_timeout_s = config.connect_timeout_s

        self._handle: ctypes.c_void_p | None = None
        self._serial_number: str | None = None

    def __str__(self) -> str:
        return f"{self.__class__.__name__}({self._serial_number or 'unconnected'})"

    @property
    def is_connected(self) -> bool:
        return self._handle is not None

    @staticmethod
    def find_cameras() -> list[dict[str, Any]]:
        """
        Detection not implemented for Nuwa cameras: the vendor SDK only exposes device
        enumeration bundled with opening a device (via its attach-callback listener),
        not as a separate non-invasive query.
        """
        raise NotImplementedError("Camera detection is not implemented for Nuwa cameras.")

    @check_if_already_connected
    def connect(self, warmup: bool = True) -> None:
        """
        Connects to the first Nuwa-HP60C camera that attaches within `connect_timeout_s`,
        and starts its color+depth stream.

        Args:
            warmup: If True (default), blocks until at least one frame of each enabled
                stream has been captured before returning.

        Raises:
            DeviceAlreadyConnectedError: If the camera is already connected.
            ConnectionError: If no HP60C attaches in time, the attached Angstrong camera
                isn't an HP60C, or the SDK fails to open/start the stream.
        """
        handle = ctypes.c_void_p()
        timeout_ms = int(self.connect_timeout_s * 1000)
        ret = _shim.nuwa_open(str(_CONFIG_DIR).encode(), timeout_ms, ctypes.byref(handle))
        if ret != _NUWA_OK:
            raise ConnectionError(f"{self} failed to connect: {_ERROR_MESSAGES.get(ret, f'error {ret}')}.")

        self._handle = handle

        serial_buf = ctypes.create_string_buffer(64)
        if _shim.nuwa_get_serial(self._handle, serial_buf, 64) == 0:
            self._serial_number = serial_buf.value.decode(errors="replace")

        if warmup:
            self._run_warmup()

        logger.info(f"{self} connected.")

    def _run_warmup(self) -> None:
        deadline = time.perf_counter() + max(self.connect_timeout_s, 1.0)
        while time.perf_counter() < deadline:
            remaining_ms = max(int((deadline - time.perf_counter()) * 1000), 1)
            _shim.nuwa_wait_for_frame(self._handle, remaining_ms)
            have_color = not self.use_rgb or self._probe(is_depth=False)[0] != _NUWA_NO_FRAME_YET
            have_depth = not self.use_depth or self._probe(is_depth=True)[0] != _NUWA_NO_FRAME_YET
            if have_color and have_depth:
                return
        raise ConnectionError(f"{self} failed to capture frames during warmup.")

    def _probe(self, is_depth: bool) -> tuple[int, int, int, int]:
        """Calls the zero-capacity get_latest_* variant to learn status/width/height/size without copying."""
        w, h, size, ts = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_uint64()
        if is_depth:
            bpp = ctypes.c_int()
            ret = _shim.nuwa_get_latest_depth(
                self._handle, None, 0, ctypes.byref(w), ctypes.byref(h), ctypes.byref(size),
                ctypes.byref(bpp), ctypes.byref(ts),
            )
        else:
            ret = _shim.nuwa_get_latest_color(
                self._handle, None, 0, ctypes.byref(w), ctypes.byref(h), ctypes.byref(size), ctypes.byref(ts)
            )
        return ret, w.value, h.value, size.value

    def _fetch_color(self) -> tuple[NDArray[Any], float]:
        ret, w, h, size = self._probe(is_depth=False)
        if ret == _NUWA_NO_FRAME_YET:
            raise RuntimeError(f"{self} has not captured a color frame yet.")

        buf = ctypes.create_string_buffer(size)
        ts = ctypes.c_uint64()
        w_c, h_c, size_c = ctypes.c_int(w), ctypes.c_int(h), ctypes.c_int(size)
        ret = _shim.nuwa_get_latest_color(
            self._handle, buf, size, ctypes.byref(w_c), ctypes.byref(h_c), ctypes.byref(size_c),
            ctypes.byref(ts),
        )
        if ret != _NUWA_OK:
            msg = _ERROR_MESSAGES.get(ret, f"error {ret}")
            raise RuntimeError(f"{self} failed to read a color frame: {msg}.")

        image = np.frombuffer(buf, dtype=np.uint8).reshape(h_c.value, w_c.value, 3)
        if self.color_mode == ColorMode.RGB:
            # SDK delivers BGR8; flip channel order in place of an OpenCV conversion.
            image = image[:, :, ::-1]
        return np.ascontiguousarray(image), ts.value / 1e9

    def _fetch_depth(self) -> tuple[NDArray[Any], float]:
        ret, w, h, size = self._probe(is_depth=True)
        if ret == _NUWA_NO_FRAME_YET:
            raise RuntimeError(f"{self} has not captured a depth frame yet.")

        buf = ctypes.create_string_buffer(size)
        ts = ctypes.c_uint64()
        bpp = ctypes.c_int()
        w_c, h_c, size_c = ctypes.c_int(w), ctypes.c_int(h), ctypes.c_int(size)
        ret = _shim.nuwa_get_latest_depth(
            self._handle, buf, size, ctypes.byref(w_c), ctypes.byref(h_c), ctypes.byref(size_c),
            ctypes.byref(bpp), ctypes.byref(ts),
        )
        if ret != _NUWA_OK:
            msg = _ERROR_MESSAGES.get(ret, f"error {ret}")
            raise RuntimeError(f"{self} failed to read a depth frame: {msg}.")

        dtype = np.uint16 if bpp.value == 2 else np.float32
        depth = np.frombuffer(buf, dtype=dtype).reshape(h_c.value, w_c.value, 1)
        return depth, ts.value / 1e9

    @check_if_not_connected
    def read(self, color_mode: ColorMode | None = None) -> NDArray[Any]:
        """Reads a single color frame synchronously (blocking until a new frame arrives)."""
        if not self.use_rgb:
            raise RuntimeError(f"{self}: cannot read color — camera was configured with use_rgb=False.")
        if color_mode is not None:
            logger.warning(f"{self} read() color_mode parameter is deprecated and will be removed.")
        _shim.nuwa_wait_for_frame(self._handle, 10000)
        image, _ = self._fetch_color()
        return image

    @check_if_not_connected
    def read_depth(self) -> NDArray[np.uint16]:
        """Reads a single depth frame synchronously (blocking until a new frame arrives), in millimeters."""
        if not self.use_depth:
            raise RuntimeError(f"{self}: cannot read depth — camera was configured with use_depth=False.")
        _shim.nuwa_wait_for_frame(self._handle, 10000)
        depth, _ = self._fetch_depth()
        return depth

    @check_if_not_connected
    def async_read(self, timeout_ms: float = 200) -> NDArray[Any]:
        """Blocks up to `timeout_ms` for a new frame, then returns the latest color frame."""
        if not self.use_rgb:
            raise RuntimeError(f"{self}: cannot read color — camera was configured with use_rgb=False.")
        if _shim.nuwa_wait_for_frame(self._handle, int(timeout_ms)) != _NUWA_OK:
            raise TimeoutError(f"Timed out waiting for a color frame from {self} after {timeout_ms} ms.")
        image, _ = self._fetch_color()
        return image

    @check_if_not_connected
    def async_read_depth(self, timeout_ms: float = 200) -> NDArray[np.uint16]:
        """Blocks up to `timeout_ms` for a new frame, then returns the latest depth frame, in millimeters."""
        if not self.use_depth:
            raise RuntimeError(f"{self}: cannot read depth — camera was configured with use_depth=False.")
        if _shim.nuwa_wait_for_frame(self._handle, int(timeout_ms)) != _NUWA_OK:
            raise TimeoutError(f"Timed out waiting for a depth frame from {self} after {timeout_ms} ms.")
        depth, _ = self._fetch_depth()
        return depth

    @check_if_not_connected
    def read_latest(self, max_age_ms: int = 500) -> NDArray[Any]:
        """Returns the most recently buffered color frame immediately (peeking), without waiting."""
        if not self.use_rgb:
            raise RuntimeError(f"{self}: cannot read color — camera was configured with use_rgb=False.")
        image, age_s = self._read_latest_common(is_depth=False)
        self._check_staleness(age_s, max_age_ms)
        return image

    @check_if_not_connected
    def read_latest_depth(self, max_age_ms: int = 500) -> NDArray[np.uint16]:
        """Returns the most recently buffered depth frame immediately (peeking), without waiting."""
        if not self.use_depth:
            raise RuntimeError(f"{self}: cannot read depth — camera was configured with use_depth=False.")
        depth, age_s = self._read_latest_common(is_depth=True)
        self._check_staleness(age_s, max_age_ms)
        return depth

    def _read_latest_common(self, is_depth: bool) -> tuple[NDArray[Any], float]:
        frame, ts_s = self._fetch_depth() if is_depth else self._fetch_color()
        return frame, time.monotonic() - ts_s

    def _check_staleness(self, age_s: float, max_age_ms: int) -> None:
        age_ms = age_s * 1e3
        if age_ms > max_age_ms:
            raise TimeoutError(
                f"{self} latest frame is too old: {age_ms:.1f} ms (max allowed: {max_age_ms} ms)."
            )

    def disconnect(self) -> None:
        """Stops the stream, closes the camera, and releases the handle.

        Raises:
            DeviceNotConnectedError: If the camera is already disconnected.
        """
        if not self.is_connected:
            raise DeviceNotConnectedError(
                f"Attempted to disconnect {self}, but it appears already disconnected."
            )

        _shim.nuwa_close(self._handle)
        self._handle = None

        logger.info(f"{self} disconnected.")
