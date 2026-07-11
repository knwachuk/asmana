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
- **Python 3.11 or 3.12** — `pyrealsense2` / `open3d` do not yet publish wheels
  for Python 3.14. Create a matching virtual environment:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Quick start

```bash
# Base sanity check — is the camera detected?
python -m asmana.realsense_camera

# On the 3d-point-cloud branch: capture + export a .ply
python -m asmana.capture_point_cloud --output output/cloud.ply

# On the point-cloud-visualization branch: live 3D view while capturing
python -m asmana.live_point_cloud
```

## Package layout

```
src/asmana/
  __init__.py
  realsense_camera.py   # shared: open/configure the pipeline, align, get frames
```

Feature branches add their own entry-point modules alongside the shared helper.

## License

MIT — see [LICENSE](LICENSE).
