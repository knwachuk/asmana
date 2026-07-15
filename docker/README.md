# ASMaNA in Docker (arm64)

A containerized, reproducible build of the RealSense **capture** pipeline for
arm64. Because arm64 Linux has a `pyrealsense2` wheel, the image needs no source
compile (unlike native macOS).

> **Build from a branch that has the capture module.** `3d-point-cloud` (and
> `point-cloud-visualization`) contain `asmana.capture_point_cloud`; the default
> `main` branch has only the shared camera helper, so an image built from `main`
> supports just the sanity check (`python -m asmana.realsense_camera`), not
> `--auto` capture. `git switch 3d-point-cloud` before building.

## ⚠️ Where the live camera works

Accessing the physical RealSense camera from inside a container requires **USB
device passthrough**, which is only available on a **Linux host**:

| Host | Image builds | Live USB camera |
| --- | --- | --- |
| arm64 Linux (Jetson, Raspberry Pi 64-bit, arm server) | ✅ | ✅ with `--device /dev/bus/usb` |
| macOS / Windows (Docker Desktop) | ✅ | ❌ no USB passthrough in the Docker VM |

On macOS the image is still useful for reproducible builds, CI, and offline
processing of recorded `.bag` files — just not live capture.

## Build

```bash
# from the repo root
docker build -f docker/Dockerfile -t asmana:arm64 .
# or
docker compose build
```

## Run — arm64 Linux host with camera attached

Install the RealSense udev rules on the **host** once (so the device is
accessible without root), then run with USB passthrough:

```bash
# host: install librealsense udev rules
sudo cp docker/udev/99-realsense-libusb.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger

# sanity check: should list the device and stream 30 frames
docker run --rm -it --privileged --device /dev/bus/usb \
    -v "$(pwd)/output:/app/output" asmana:arm64

# capture one textured point cloud to ./output/cloud_<timestamp>.ply
docker run --rm -it --privileged --device /dev/bus/usb \
    -v "$(pwd)/output:/app/output" \
    asmana:arm64 python -m asmana.capture_point_cloud --auto
```

Or with Compose (uncomment the `privileged`/`devices` lines in
`docker-compose.yml` first):

```bash
docker compose run --rm asmana     # sanity check
docker compose run --rm capture    # one-shot capture to ./output
```

## Run — macOS / any host (offline, no camera)

```bash
docker compose run --rm asmana
# -> "No RealSense device detected" (expected: no USB passthrough)
```

Point clouds saved to `./output` (a mounted volume) can then be visualized on
the host with the Open3D viewer:

```bash
python -c "import open3d as o3d; o3d.visualization.draw_geometries([o3d.io.read_point_cloud('output/cloud.ply')])"
```

## Why no Open3D / live viewer in the container?

`open3d` publishes no aarch64 Linux wheel, and its live viewer is an OpenGL GUI
app that needs an X server — impractical headless. The container does headless
capture; run `asmana.live_point_cloud` on the host instead.
