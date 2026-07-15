"""Visualize a 3D point cloud — from a saved file or a generated sample.

This does not need the camera, so it works for inspecting captured ``.ply``
files or for a quick demo on a machine with no RealSense attached.

Two output modes:

* ``--show``          interactive Open3D window (needs a display / host GUI).
* ``--render out.png`` offscreen render to an image via a hidden window
                       (works headless — no display required).

Sources:

* ``--input cloud.ply``  load an existing point cloud (.ply/.pcd/.xyz).
* ``--sample``           generate a synthetic scene (a sphere on a wavy ground
                         plane) — handy when no capture exists yet.

Examples
--------
    # Generate a sample cloud, save it, and render an image of it (headless):
    python -m asmana.visualize_point_cloud --sample \
        --save-sample output/sample_cloud.ply --render output/sample_render.png

    # Interactively inspect a captured cloud on a machine with a display:
    python -m asmana.visualize_point_cloud --input output/cloud.ply --show
"""

from __future__ import annotations

import argparse
import os

import numpy as np
import open3d as o3d


# --------------------------------------------------------------------------- #
# Colour helpers
# --------------------------------------------------------------------------- #
def _height_colormap(values: np.ndarray) -> np.ndarray:
    """Map a 1-D array to RGB in [0, 1] with a blue→cyan→green→yellow→red ramp."""
    v = values.astype(np.float64)
    lo, hi = float(v.min()), float(v.max())
    t = (v - lo) / (hi - lo + 1e-9)
    # piecewise-linear "turbo-like" ramp
    stops = np.array([
        [0.19, 0.07, 0.23],   # deep purple
        [0.12, 0.36, 0.88],   # blue
        [0.10, 0.72, 0.72],   # teal
        [0.28, 0.85, 0.28],   # green
        [0.95, 0.85, 0.20],   # yellow
        [0.90, 0.28, 0.20],   # red
    ])
    idx = t * (len(stops) - 1)
    lo_i = np.clip(np.floor(idx).astype(int), 0, len(stops) - 2)
    frac = (idx - lo_i)[:, None]
    return stops[lo_i] * (1 - frac) + stops[lo_i + 1] * frac


# --------------------------------------------------------------------------- #
# Cloud sources
# --------------------------------------------------------------------------- #
def make_sample_cloud(n_sphere: int = 24000, n_ground: int = 20000) -> o3d.geometry.PointCloud:
    """A synthetic scene: a unit sphere resting on a gently rippled ground plane.

    Coordinates are Open3D-style (+Y up). Colours ramp by height so the shape
    reads clearly when rendered.
    """
    rng = np.random.default_rng(7)

    # Sphere (radius 0.5) centred so it sits on the ground at y = -0.5.
    u = rng.uniform(0.0, 2.0 * np.pi, n_sphere)
    v = np.arccos(rng.uniform(-1.0, 1.0, n_sphere))
    r = 0.5
    sx = r * np.sin(v) * np.cos(u)
    sy = r * np.cos(v)
    sz = r * np.sin(v) * np.sin(u)
    sphere = np.stack([sx, sy, sz], axis=1)

    # Ground plane in XZ at y ≈ -0.5 with a small sinusoidal ripple.
    gx = rng.uniform(-1.6, 1.6, n_ground)
    gz = rng.uniform(-1.6, 1.6, n_ground)
    gy = -0.5 + 0.06 * np.sin(4.0 * gx) * np.cos(4.0 * gz)
    ground = np.stack([gx, gy, gz], axis=1)

    pts = np.vstack([sphere, ground]).astype(np.float64)
    colors = _height_colormap(pts[:, 1])

    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(pts)
    pcd.colors = o3d.utility.Vector3dVector(colors)
    return pcd


def load_point_cloud(path: str) -> o3d.geometry.PointCloud:
    """Load a point cloud from disk; colour by height if the file has no colours."""
    pcd = o3d.io.read_point_cloud(path)
    if len(pcd.points) == 0:
        raise ValueError(f"No points read from {path!r}")
    if not pcd.has_colors():
        pts = np.asarray(pcd.points)
        pcd.colors = o3d.utility.Vector3dVector(_height_colormap(pts[:, 1]))
    return pcd


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def _apply_view(vis: o3d.visualization.Visualizer, point_size: float) -> None:
    opt = vis.get_render_option()
    opt.point_size = point_size
    opt.background_color = np.array([0.05, 0.05, 0.07])
    ctr = vis.get_view_control()
    ctr.set_front([0.5, 0.35, -0.8])   # 3/4 view from front-above
    ctr.set_up([0.0, 1.0, 0.0])
    ctr.set_lookat([0.0, -0.1, 0.0])
    ctr.set_zoom(0.72)


def render_to_image(
    pcd: o3d.geometry.PointCloud,
    out_png: str,
    width: int = 1280,
    height: int = 960,
    point_size: float = 2.5,
) -> str:
    """Render the cloud to a PNG using a hidden window (headless-safe)."""
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    vis = o3d.visualization.Visualizer()
    vis.create_window(visible=False, width=width, height=height)
    try:
        vis.add_geometry(pcd)
        _apply_view(vis, point_size)
        # A few render passes let the framebuffer settle before capture.
        for _ in range(5):
            vis.poll_events()
            vis.update_renderer()
        vis.capture_screen_image(out_png, do_render=True)
    finally:
        vis.destroy_window()
    return out_png


def show_interactive(pcd: o3d.geometry.PointCloud, point_size: float = 2.5) -> None:
    """Open an interactive Open3D window (requires a display)."""
    vis = o3d.visualization.Visualizer()
    vis.create_window("ASMaNA — point cloud", width=1280, height=960)
    vis.add_geometry(pcd)
    _apply_view(vis, point_size)
    vis.run()
    vis.destroy_window()


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--input", help="Path to a point cloud file (.ply/.pcd/.xyz).")
    src.add_argument("--sample", action="store_true",
                     help="Generate a synthetic sample scene instead of loading a file.")
    ap.add_argument("--show", action="store_true", help="Open an interactive window.")
    ap.add_argument("--render", metavar="PNG", help="Render an image to this path.")
    ap.add_argument("--save-sample", metavar="PLY",
                    help="With --sample, also write the generated cloud to this .ply.")
    ap.add_argument("--point-size", type=float, default=2.5)
    args = ap.parse_args(argv)

    pcd = make_sample_cloud() if args.sample else load_point_cloud(args.input)
    print(f"Point cloud: {len(pcd.points)} points, "
          f"colours={'yes' if pcd.has_colors() else 'no'}")

    if args.sample and args.save_sample:
        os.makedirs(os.path.dirname(os.path.abspath(args.save_sample)), exist_ok=True)
        o3d.io.write_point_cloud(args.save_sample, pcd)
        print(f"Saved sample cloud -> {args.save_sample}")

    if args.render:
        out = render_to_image(pcd, args.render, point_size=args.point_size)
        print(f"Rendered image -> {out}")

    if args.show:
        show_interactive(pcd, point_size=args.point_size)

    if not args.render and not args.show and not args.save_sample:
        print("Nothing to do: pass --show, --render PNG, and/or --save-sample.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
