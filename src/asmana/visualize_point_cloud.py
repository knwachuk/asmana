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
# Interior camera view (from the open front of the room, looking toward the
# back wall). Coordinates: +X right, +Y up, +Z into the room.
ROOM_VIEW = {"front": [0.0, -0.12, -1.0], "up": [0.0, 1.0, 0.0],
             "lookat": [0.0, 1.15, 2.2], "zoom": 0.42}

# Room dimensions (metres).
_RW, _RH, _RD = 4.0, 2.6, 4.4      # width (x), height (y), depth (z)
_X0, _X1 = -_RW / 2, _RW / 2
_Z0, _Z1 = 0.0, _RD


def _plane(rng, n, normal, fixed, u_range, v_range, color, noise=0.008):
    """Sample ~n points on an axis-aligned rectangle with a little sensor noise.

    ``normal`` is the axis the plane faces ('x', 'y', or 'z'); ``fixed`` is that
    axis's value. The plane spans ``u_range`` × ``v_range`` on the other two
    axes: y-plane spans (x, z); z-plane spans (x, y); x-plane spans (z, y).
    """
    u = rng.uniform(*u_range, n)
    v = rng.uniform(*v_range, n)
    d = rng.normal(0.0, noise, n)
    f = np.full(n, fixed)
    if normal == "y":       # floor / ceiling: u=x, v=z
        pts = np.stack([u, f + d, v], axis=1)
    elif normal == "z":     # front/back wall: u=x, v=y
        pts = np.stack([u, v, f + d], axis=1)
    else:                   # side wall (x): u=z, v=y
        pts = np.stack([f + d, v, u], axis=1)
    col = np.tile(np.asarray(color, float), (n, 1))
    col *= rng.uniform(0.9, 1.0, (n, 1))   # subtle shading variation
    return pts, col


def _leg(rng, n, cx, cz, y0, y1, color, r=0.03):
    """A thin vertical post (table/chair leg) as a noisy point cluster."""
    y = rng.uniform(y0, y1, n)
    x = cx + rng.normal(0.0, r, n)
    z = cz + rng.normal(0.0, r, n)
    return np.stack([x, y, z], axis=1), np.tile(np.asarray(color, float), (n, 1))


def make_sample_cloud() -> o3d.geometry.PointCloud:
    """A synthetic **room** scene: floor, ceiling, three walls, a window, a table
    and a chair — resembling what a depth camera sees indoors.

    Colours are semantic (per surface) so the room reads clearly. Coordinates
    are Open3D-style (+Y up), viewed via :data:`ROOM_VIEW`.
    """
    rng = np.random.default_rng(7)
    parts = []

    # Room shell.
    parts.append(_plane(rng, 16000, "y", 0.0, (_X0, _X1), (_Z0, _Z1), (0.55, 0.42, 0.30)))      # floor
    parts.append(_plane(rng, 9000, "y", _RH, (_X0, _X1), (_Z0, _Z1), (0.86, 0.86, 0.90)))       # ceiling
    parts.append(_plane(rng, 10000, "z", _Z1, (_X0, _X1), (0.0, _RH), (0.80, 0.77, 0.70)))       # back wall
    parts.append(_plane(rng, 10000, "x", _X0, (_Z0, _Z1), (0.0, _RH), (0.72, 0.74, 0.80)))       # left wall
    parts.append(_plane(rng, 10000, "x", _X1, (_Z0, _Z1), (0.0, _RH), (0.70, 0.72, 0.78)))       # right wall

    # Window on the back wall (sky blue, just in front of the wall plane).
    parts.append(_plane(rng, 4500, "z", _Z1 - 0.02, (-0.9, 0.9), (1.1, 2.0), (0.55, 0.76, 0.95)))

    # Table: top + four legs.
    tx0, tx1, tz0, tz1, th = -0.6, 0.6, 1.7, 2.8, 0.75
    wood, wood_d = (0.48, 0.32, 0.19), (0.36, 0.24, 0.14)
    parts.append(_plane(rng, 5000, "y", th, (tx0, tx1), (tz0, tz1), wood))
    for cx, cz in [(tx0 + 0.06, tz0 + 0.06), (tx1 - 0.06, tz0 + 0.06),
                   (tx0 + 0.06, tz1 - 0.06), (tx1 - 0.06, tz1 - 0.06)]:
        parts.append(_leg(rng, 900, cx, cz, 0.0, th, wood_d))

    # Chair (to the left of the table): seat, backrest, legs.
    cx0, cx1, cz0, cz1, sh = -1.5, -1.0, 1.9, 2.4, 0.48
    chair, chair_d = (0.20, 0.35, 0.55), (0.15, 0.26, 0.42)
    parts.append(_plane(rng, 2200, "y", sh, (cx0, cx1), (cz0, cz1), chair))          # seat
    parts.append(_plane(rng, 2200, "z", cz1, (cx0, cx1), (sh, sh + 0.5), chair))     # backrest
    for cx, cz in [(cx0 + 0.05, cz0 + 0.05), (cx1 - 0.05, cz0 + 0.05),
                   (cx0 + 0.05, cz1 - 0.05), (cx1 - 0.05, cz1 - 0.05)]:
        parts.append(_leg(rng, 500, cx, cz, 0.0, sh, chair_d))

    pts = np.vstack([p for p, _ in parts]).astype(np.float64)
    col = np.clip(np.vstack([c for _, c in parts]), 0.0, 1.0)

    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(pts)
    pcd.colors = o3d.utility.Vector3dVector(col)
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
_DEFAULT_VIEW = {"front": [0.5, 0.35, -0.8], "up": [0.0, 1.0, 0.0],
                 "lookat": [0.0, -0.1, 0.0], "zoom": 0.72}


def _apply_view(vis: o3d.visualization.Visualizer, point_size: float,
                view: dict | None = None) -> None:
    view = view or _DEFAULT_VIEW
    opt = vis.get_render_option()
    opt.point_size = point_size
    opt.background_color = np.array([0.05, 0.05, 0.07])
    ctr = vis.get_view_control()
    ctr.set_front(view["front"])
    ctr.set_up(view["up"])
    ctr.set_lookat(view["lookat"])
    ctr.set_zoom(view["zoom"])


def render_to_image(
    pcd: o3d.geometry.PointCloud,
    out_png: str,
    width: int = 1280,
    height: int = 960,
    point_size: float = 2.5,
    view: dict | None = None,
) -> str:
    """Render the cloud to a PNG using a hidden window (headless-safe)."""
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    vis = o3d.visualization.Visualizer()
    vis.create_window(visible=False, width=width, height=height)
    try:
        vis.add_geometry(pcd)
        _apply_view(vis, point_size, view)
        # A few render passes let the framebuffer settle before capture.
        for _ in range(5):
            vis.poll_events()
            vis.update_renderer()
        vis.capture_screen_image(out_png, do_render=True)
    finally:
        vis.destroy_window()
    return out_png


def show_interactive(pcd: o3d.geometry.PointCloud, point_size: float = 2.5,
                     view: dict | None = None) -> None:
    """Open an interactive Open3D window (requires a display)."""
    vis = o3d.visualization.Visualizer()
    vis.create_window("ASMaNA — point cloud", width=1280, height=960)
    vis.add_geometry(pcd)
    _apply_view(vis, point_size, view)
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
    view = ROOM_VIEW if args.sample else None
    print(f"Point cloud: {len(pcd.points)} points, "
          f"colours={'yes' if pcd.has_colors() else 'no'}")

    if args.sample and args.save_sample:
        os.makedirs(os.path.dirname(os.path.abspath(args.save_sample)), exist_ok=True)
        o3d.io.write_point_cloud(args.save_sample, pcd)
        print(f"Saved sample cloud -> {args.save_sample}")

    if args.render:
        out = render_to_image(pcd, args.render, point_size=args.point_size, view=view)
        print(f"Rendered image -> {out}")

    if args.show:
        show_interactive(pcd, point_size=args.point_size, view=view)

    if not args.render and not args.show and not args.save_sample:
        print("Nothing to do: pass --show, --render PNG, and/or --save-sample.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
