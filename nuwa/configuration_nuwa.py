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

from dataclasses import dataclass

from ..configs import CameraConfig, ColorMode


@CameraConfig.register_subclass("nuwa")
@dataclass
class NuwaCameraConfig(CameraConfig):
    """Configuration class for the Nuwa-HP60C depth camera (Angstrong HP60C hardware).

    Angstrong ships no Python bindings, so this backend talks to the vendor's C++ SDK
    through a small compiled shim (see `cameras/nuwa/native/`). Only one HP60C per host
    is currently supported: connecting opens the first HP60C that attaches.

    The device streams a fixed 640x480 from its bundled configuration file, so `fps`,
    `width`, and `height` default to the device's actual values and aren't meant to be
    overridden -- the hardware doesn't support other resolutions/frame rates.

    Example configuration:
    ```python
    NuwaCameraConfig(use_rgb=True, use_depth=True)
    ```

    Attributes:
        color_mode: Color mode for image output (RGB or BGR). The SDK delivers BGR8
            natively; RGB is produced via an OpenCV color conversion. Defaults to RGB.
        use_rgb: Whether to read the color stream. Defaults to True.
        use_depth: Whether to read the depth stream. Defaults to False.
        connect_timeout_s: How long to wait for the camera to attach and open. Defaults to 10s.

    Note:
        At least one of `use_rgb` or `use_depth` must be enabled.
    """

    width: int | None = 640
    height: int | None = 480
    fps: int | None = 12
    color_mode: ColorMode = ColorMode.RGB
    use_rgb: bool = True
    use_depth: bool = False
    connect_timeout_s: float = 10.0

    def __post_init__(self) -> None:
        self.color_mode = ColorMode(self.color_mode)

        if not self.use_rgb and not self.use_depth:
            raise ValueError("At least one of `use_rgb` or `use_depth` must be enabled.")
