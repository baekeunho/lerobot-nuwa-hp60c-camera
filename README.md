# Nuwa HP60C Camera for LeRobot

A [LeRobot](https://github.com/huggingface/lerobot) `Camera` backend for the
Angstrong HP60C ("Nuwa") RGB-D camera: a native C++ shim linked against the
vendor SDK, wired into LeRobot's camera factory and CLI entry points
(`lerobot-record`, `lerobot-calibrate`, `lerobot-teleoperate`, `lerobot-rollout`).

This is **not** an official LeRobot integration and is not affiliated with
Hugging Face or Angstrong Tech. It's shared as-is to save others the time of
building this driver from scratch.

## Why this isn't just a LeRobot PR

The Angstrong vendor SDK (headers, libs, and the camera's encrypted config
blob) is copyrighted by Angstrong Tech. Co., Ltd with no redistribution
license, so it can't be bundled into a public repo. This repo ships only the
LeRobot-side integration code; you supply the vendor SDK yourself.

## What's included

```
nuwa/
├── __init__.py
├── camera_nuwa.py          # Camera implementation
├── configuration_nuwa.py   # CameraConfig subclass
└── native/
    ├── CMakeLists.txt      # builds native/vendor/ into libnuwa_shim.so
    ├── nuwa_shim.cpp
    └── nuwa_shim.h
```

`native/CMakeLists.txt` expects the vendor SDK at `native/vendor/` (gitignored
here — see setup below).

## Setup

1. **Get the Angstrong HP60C SDK** from Angstrong (via your hardware purchase
   / vendor contact). You need:
   - C++ headers (`as_camera_sdk_api.h`, `as_camera_sdk_def.h`, ...)
   - Shared libs for your target arch (`libAngstrongCameraSdk.so` and its
     siblings, e.g. `libasusb.so`, `libasuvc.so`)
   - The camera's encrypted config file (e.g.
     `hp60c_v2_00_20230704_configEncrypt.json`)
   - The udev rules file for the device

2. **Lay out the vendor SDK** under `nuwa/native/vendor/`:

   ```
   nuwa/native/vendor/
   ├── include/
   │   ├── as_camera_sdk_api.h
   │   └── as_camera_sdk_def.h
   ├── lib/
   │   └── <aarch64-linux-gnu | x86_64-linux-gnu | arm-linux-gnueabihf>/
   │       └── libAngstrongCameraSdk.so (+ siblings)
   ├── config/
   │   └── hp60c_v2_00_20230704_configEncrypt.json
   └── angstrong-camera.rules
   ```

3. **Install the udev rule** so the camera is accessible without root:

   ```bash
   sudo cp nuwa/native/vendor/angstrong-camera.rules /etc/udev/rules.d/
   sudo udevadm control --reload-rules && sudo udevadm trigger
   ```

4. **Build the native shim**:

   ```bash
   cmake -S nuwa/native -B nuwa/native/build -DCMAKE_BUILD_TYPE=Release
   cmake --build nuwa/native/build
   ```

5. **Drop `nuwa/` into your LeRobot checkout** at `src/lerobot/cameras/nuwa/`,
   then wire it in the same places the original integration touches:
   - `src/lerobot/cameras/utils.py` — register the config/camera pair in the
     factory
   - `src/lerobot/scripts/lerobot_record.py`, `lerobot_calibrate.py`,
     `lerobot_teleoperate.py`, `lerobot_rollout.py`, and
     `src/lerobot/async_inference/robot_client.py` — import so the
     `@CameraConfig.register_subclass` decorator runs

   (Check LeRobot's current source for these files if the hook points have
   moved since this was written.)

## Compatibility

Written and tested against LeRobot as of August 2026. LeRobot's `Camera`
interface may change — if something doesn't line up, compare against the
current `src/lerobot/cameras/opencv/` or `.../realsense/` backends upstream
for the latest interface shape.

## Related

Built against [huggingface/lerobot](https://github.com/huggingface/lerobot).
No upstream PR or issue is open for this yet — if that changes, link it here:
`<!-- issue/discussion link -->`.

## License

Apache License 2.0 (see [LICENSE](LICENSE)) — the LeRobot-side integration
code originates from and remains under the same license as the
[LeRobot](https://github.com/huggingface/lerobot) project. The vendor SDK
(not included here) is separately licensed by Angstrong Tech. Co., Ltd.
