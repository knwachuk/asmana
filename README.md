# ASMaNA — Intel RealSense 3D Point Cloud

Capture and visualize 3D point clouds from an Intel RealSense depth camera in
Python. This project follows the standard RealSense point-cloud workflow
(configure streams → align depth to color → compute a textured point cloud →
export/visualize) demonstrated in the reference tutorial series.

## Branches

| Branch | Purpose |
| --- | --- |
| `main` | Base scaffolding: shared camera helper, deps, docs. |
| `3d-point-cloud` | Capture a textured point cloud from the RealSense camera and export it to `.ply`. |
| `point-cloud-visualization` | Same capture pipeline, but the point cloud is rendered **live** in a 3D window as frames stream in. |

## Requirements

- An Intel RealSense depth camera (D400 series, e.g. D415/D435/D455, or L515).
- Intel RealSense SDK 2.0 (`librealsense`) with the Python wrapper.
- **Python 3.12** (or 3.10/3.11) — `open3d` has no wheels for 3.13/3.14.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt        # numpy, open3d, opencv-python
```

### Installing `pyrealsense2`

`requirements.txt` deliberately omits `pyrealsense2` because its install differs
by platform:

- **Linux / Windows** — a wheel exists:
  ```bash
  pip install pyrealsense2>=2.54.1
  ```
- **macOS (Apple Silicon or Intel)** — Intel publishes **no macOS wheel**, so
  `pip install pyrealsense2` fails with *"No matching distribution found"*. Build
  `librealsense` from source with the Python binding:
  ```bash
  source .venv/bin/activate
  bash scripts/build_pyrealsense2_macos.sh
  # then follow the printed PYTHONPATH instruction
  ```
  Requires Xcode Command Line Tools (`xcode-select --install`) and Homebrew.

## Quick start

```bash
# Base sanity check — is the camera detected?
python -m asmana.realsense_camera

# On the 3d-point-cloud branch: capture + export a .ply
python -m asmana.capture_point_cloud --output output/cloud.ply

# On the point-cloud-visualization branch: live 3D view while capturing
python -m asmana.live_point_cloud
```

## Point cloud visualization (no camera required)

`asmana.visualize_point_cloud` renders a point cloud from a saved file or a
generated **sample room scene** (floor, ceiling, three walls, a window, a table
and a chair) — useful for inspecting captured `.ply` files or for a demo when no
RealSense is attached. It renders **offscreen to an image** (headless-safe, via
a hidden window) or opens an **interactive** window on a host with a display.

```bash
# Generate a sample scene, save it, and render an image of it (headless):
python -m asmana.visualize_point_cloud --sample \
    --save-sample output/sample_cloud.ply --render output/sample_render.png

# Inspect a captured cloud interactively (needs a display):
python -m asmana.visualize_point_cloud --input output/cloud.ply --show
```

Example of the generated sample room scene, rendered headless:

![sample point cloud render](docs/sample_render.png)

## Package layout

```
src/asmana/
  __init__.py
  realsense_camera.py   # shared: open/configure the pipeline, align, get frames
```

Feature branches add their own entry-point modules alongside the shared helper.

## License

MIT — see [LICENSE](LICENSE).
