"""Capture a textured 3D point cloud from an Intel RealSense camera.

Replicates the standard RealSense point-cloud workflow:

    1. Stream synchronized depth + color frames.
    2. Use ``rs.pointcloud`` to deproject depth into 3D points.
    3. ``map_to`` the color frame so every point carries a texture coordinate.
    4. Export the result to a ``.ply`` file (viewable in MeshLab, CloudCompare,
       Open3D, etc).

A live OpenCV preview shows the color image and a colorized depth image while
running. Controls:

    s   save the current frame's point cloud to a timestamped .ply
    q / ESC   quit

Usage:
    python -m asmana.capture_point_cloud                 # interactive preview
    python -m asmana.capture_point_cloud --output out/cloud.ply --auto
"""

from __future__ import annotations

import argparse
import os
import time

import cv2
import numpy as np
import pyrealsense2 as rs

from .realsense_camera import Frames, RealSenseCamera


def compute_point_cloud(frames: Frames) -> rs.points:
    """Deproject a depth frame into a color-mapped RealSense point cloud."""
    pc = rs.pointcloud()
    # Order matters: map_to() registers the texture (color) frame, then
    # calculate() produces the vertices deprojected from depth.
    pc.map_to(frames.color)
    points = pc.calculate(frames.depth)
    return points


def points_to_xyz_rgb(
    points: rs.points, color_frame: rs.video_frame
) -> tuple[np.ndarray, np.ndarray]:
    """Convert RealSense points into (N, 3) XYZ (meters) and (N, 3) RGB uint8.

    Uses the per-point texture coordinates to sample the color image, giving a
    per-vertex RGB value (rather than an external texture reference).
    """
    # Vertices: (N, 3) float32 in meters, in the camera coordinate frame.
    vertices = np.asanyarray(points.get_vertices()).view(np.float32).reshape(-1, 3)

    # Texture coordinates: (N, 2) normalized [0, 1] into the color image.
    tex = np.asanyarray(points.get_texture_coordinates()).view(np.float32).reshape(-1, 2)

    color_image = np.asanyarray(color_frame.get_data())  # H x W x 3, BGR
    h, w, _ = color_image.shape

    u = np.clip((tex[:, 0] * w + 0.5).astype(np.int32), 0, w - 1)
    v = np.clip((tex[:, 1] * h + 0.5).astype(np.int32), 0, h - 1)
    bgr = color_image[v, u]
    rgb = bgr[:, ::-1]  # BGR -> RGB

    # Drop points with no depth (all-zero vertices sit at the camera origin).
    valid = vertices[:, 2] > 0
    return vertices[valid], rgb[valid].astype(np.uint8)


def save_ply(path: str, points: rs.points, color_frame: rs.video_frame) -> int:
    """Write a textured .ply using the native RealSense exporter.

    Returns the number of vertices written. ``export_to_ply`` embeds the color
    as a texture; we set binary output for compactness.
    """
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    ply = rs.save_to_ply(path)
    ply.set_option(rs.save_to_ply.option_ply_binary, True)
    ply.set_option(rs.save_to_ply.option_ply_normals, False)
    # process() consumes a frameset-like object; the points frame carries the
    # geometry and the mapped color provides the texture.
    ply.process(color_frame)  # texture source
    ply.process(points)       # geometry -> triggers the file write
    return points.size()


def _colorize_depth(depth_frame: rs.depth_frame) -> np.ndarray:
    """Turn a depth frame into a BGR image for previewing."""
    depth_image = np.asanyarray(depth_frame.get_data())
    return cv2.applyColorMap(
        cv2.convertScaleAbs(depth_image, alpha=0.03), cv2.COLORMAP_JET
    )


def _timestamped_path(base: str) -> str:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    root, ext = os.path.splitext(base)
    return f"{root}_{stamp}{ext or '.ply'}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        default="output/cloud.ply",
        help="Output .ply path (a timestamp is inserted before the extension).",
    )
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument(
        "--auto",
        action="store_true",
        help="Capture one point cloud immediately (after warm-up) and exit; "
        "no interactive window.",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=30,
        help="Frames to discard for auto-exposure to settle (default 30).",
    )
    args = parser.parse_args(argv)

    with RealSenseCamera(args.width, args.height, args.fps) as cam:
        print(f"Streaming {args.width}x{args.height} @ {args.fps}fps. "
              f"depth_scale={cam.depth_scale:.6f} m/unit")

        # Let auto-exposure / auto-white-balance settle.
        for _ in range(args.warmup):
            cam.wait_for_frames()

        if args.auto:
            frames = cam.wait_for_frames()
            if frames is None:
                print("No valid frames captured.")
                return 1
            points = compute_point_cloud(frames)
            out = _timestamped_path(args.output)
            n = save_ply(out, points, frames.color)
            print(f"Saved {n} vertices -> {out}")
            return 0

        print("Controls:  [s] save point cloud   [q]/[ESC] quit")
        saved = 0
        while True:
            frames = cam.wait_for_frames()
            if frames is None:
                continue

            color_image = np.asanyarray(frames.color.get_data())
            depth_color = _colorize_depth(frames.depth)
            preview = np.hstack((color_image, depth_color))
            cv2.putText(
                preview, f"saved: {saved}   [s]ave  [q]uit",
                (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2,
            )
            cv2.imshow("ASMaNA capture — color | depth", preview)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):  # q or ESC
                break
            if key == ord("s"):
                points = compute_point_cloud(frames)
                out = _timestamped_path(args.output)
                n = save_ply(out, points, frames.color)
                saved += 1
                print(f"Saved {n} vertices -> {out}")

        cv2.destroyAllWindows()
        print(f"Done. {saved} point cloud(s) saved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
