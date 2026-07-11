"""Shared Intel RealSense camera helper.

Wraps the boilerplate of opening a RealSense pipeline, configuring the depth and
color streams, and (optionally) aligning depth to the color frame so the two are
pixel-registered. Both the capture and live-visualization tools build on this.

Run this module directly as a sanity check that a camera is connected:

    python -m asmana.realsense_camera
"""

from __future__ import annotations

from dataclasses import dataclass

import pyrealsense2 as rs


@dataclass
class Frames:
    """A matched pair of depth + color frames plus the depth scale (meters/unit)."""

    depth: rs.depth_frame
    color: rs.video_frame
    depth_scale: float


class RealSenseCamera:
    """Context manager around an ``rs.pipeline`` streaming depth + color.

    Example
    -------
    >>> with RealSenseCamera() as cam:
    ...     frames = cam.wait_for_frames()
    ...     print(frames.depth.get_width(), frames.color.get_width())
    """

    def __init__(
        self,
        width: int = 640,
        height: int = 480,
        fps: int = 30,
        align_to_color: bool = True,
    ) -> None:
        self.width = width
        self.height = height
        self.fps = fps
        self.align_to_color = align_to_color

        self.pipeline = rs.pipeline()
        self.config = rs.config()
        self.config.enable_stream(
            rs.stream.depth, width, height, rs.format.z16, fps
        )
        self.config.enable_stream(
            rs.stream.color, width, height, rs.format.bgr8, fps
        )

        self._profile: rs.pipeline_profile | None = None
        self._align = rs.align(rs.stream.color) if align_to_color else None
        self.depth_scale: float = 0.001  # default for D400; refined on start()

    # -- lifecycle -------------------------------------------------------

    def start(self) -> "RealSenseCamera":
        """Start streaming and read the device depth scale."""
        self._profile = self.pipeline.start(self.config)
        depth_sensor = self._profile.get_device().first_depth_sensor()
        self.depth_scale = depth_sensor.get_depth_scale()
        return self

    def stop(self) -> None:
        """Stop the pipeline. Safe to call more than once."""
        try:
            self.pipeline.stop()
        except RuntimeError:
            # Pipeline was not started / already stopped.
            pass

    def __enter__(self) -> "RealSenseCamera":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # -- frame access ----------------------------------------------------

    def wait_for_frames(self, timeout_ms: int = 5000) -> Frames | None:
        """Block for the next synced frameset.

        Returns ``None`` if either the depth or color frame is missing for this
        iteration (callers should simply continue to the next frame).
        """
        frameset = self.pipeline.wait_for_frames(timeout_ms)
        if self._align is not None:
            frameset = self._align.process(frameset)

        depth = frameset.get_depth_frame()
        color = frameset.get_color_frame()
        if not depth or not color:
            return None
        return Frames(depth=depth, color=color, depth_scale=self.depth_scale)

    def color_intrinsics(self) -> rs.intrinsics:
        """Intrinsics of the color stream (used for pinhole reprojection)."""
        assert self._profile is not None, "call start() first"
        stream = self._profile.get_stream(rs.stream.color)
        return stream.as_video_stream_profile().get_intrinsics()


def _sanity_check() -> int:
    """Print device info and stream a few frames. Returns a process exit code."""
    ctx = rs.context()
    devices = ctx.query_devices()
    if len(devices) == 0:
        print("No RealSense device detected. Check the USB 3 connection.")
        return 1

    for dev in devices:
        name = dev.get_info(rs.camera_info.name)
        serial = dev.get_info(rs.camera_info.serial_number)
        print(f"Found: {name} (serial {serial})")

    with RealSenseCamera() as cam:
        print(f"Depth scale: {cam.depth_scale:.6f} meters/unit")
        got = 0
        for _ in range(30):
            frames = cam.wait_for_frames()
            if frames is not None:
                got += 1
        print(f"Streamed {got}/30 valid framesets. Camera OK.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_sanity_check())
