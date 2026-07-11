"""Shared Intel RealSense camera helper.

Wraps the boilerplate of opening a RealSense pipeline, configuring the depth and
color streams, and (optionally) aligning depth to the color frame so the two are
pixel-registered. Both the capture and live-visualization tools build on this.

Run this module directly as a sanity check that a camera is connected:

    python -m asmana.realsense_camera
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import pyrealsense2 as rs

# Errors that a USB power-cycle / brief wait can plausibly clear. On macOS the
# most common one is "failed to set power state" — the device enumerates but the
# driver cannot bring it to a powered state, usually a USB cable/port hiccup.
_TRANSIENT_MARKERS = (
    "power state",
    "no device connected",
    "resource busy",
    "device or resource busy",
    "failed to resolve request",
    "xioctl",
)

_USB_HELP = (
    "This is typically a USB power/cable issue (common on macOS): replug the "
    "camera directly into a USB 3 port with a data-capable cable, avoid hubs, "
    "and close any other app holding the camera."
)


def _is_transient(exc: Exception) -> bool:
    """True if the error looks like a recoverable USB/power glitch."""
    msg = str(exc).lower()
    return any(marker in msg for marker in _TRANSIENT_MARKERS)


def _try_hardware_reset(wait_s: float = 5.0) -> bool:
    """Best-effort firmware power-cycle of the first connected device.

    Accessing the device can itself raise the power-state error, so the whole
    thing is guarded. Returns True if a reset was issued. On success the device
    disappears and re-enumerates, so we wait ``wait_s`` for it to come back.
    """
    try:
        devices = rs.context().query_devices()
        if len(devices) == 0:
            return False
        devices[0].hardware_reset()
        print(f"[realsense] issued hardware_reset(); waiting {wait_s:.0f}s "
              "for the device to re-enumerate...")
        time.sleep(wait_s)
        return True
    except RuntimeError as exc:
        print(f"[realsense] hardware_reset() not possible right now: {exc}")
        return False


def query_devices_with_retry(
    retries: int = 5, retry_delay: float = 2.0, reset_on_retry: bool = True
) -> list[tuple[str, str]]:
    """Enumerate cameras, retrying through transient power-state errors.

    Returns a list of ``(name, serial)``. Raises ``RuntimeError`` with USB
    guidance if the device never becomes readable.
    """
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            infos: list[tuple[str, str]] = []
            for dev in rs.context().query_devices():
                infos.append(
                    (
                        dev.get_info(rs.camera_info.name),
                        dev.get_info(rs.camera_info.serial_number),
                    )
                )
            return infos
        except RuntimeError as exc:
            last_exc = exc
            if attempt == retries or not _is_transient(exc):
                break
            print(f"[realsense] enumerate attempt {attempt}/{retries} failed: {exc}")
            if reset_on_retry:
                _try_hardware_reset()
            time.sleep(retry_delay)
    raise RuntimeError(
        f"Could not read RealSense device after {retries} attempts: {last_exc}\n{_USB_HELP}"
    ) from last_exc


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
        retries: int = 5,
        retry_delay: float = 2.0,
        reset_on_retry: bool = True,
    ) -> None:
        self.width = width
        self.height = height
        self.fps = fps
        self.align_to_color = align_to_color
        self.retries = retries
        self.retry_delay = retry_delay
        self.reset_on_retry = reset_on_retry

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
        """Start streaming and read the device depth scale.

        Retries through transient USB power-state errors, issuing a firmware
        ``hardware_reset()`` between attempts. Raises ``RuntimeError`` with USB
        guidance if streaming can't be established.
        """
        last_exc: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                self._profile = self.pipeline.start(self.config)
                depth_sensor = self._profile.get_device().first_depth_sensor()
                self.depth_scale = depth_sensor.get_depth_scale()
                return self
            except RuntimeError as exc:
                last_exc = exc
                # A failed start() can leave the pipeline half-open; reset it so
                # the next attempt begins from a clean state.
                self.stop()
                self.pipeline = rs.pipeline()
                if attempt == self.retries or not _is_transient(exc):
                    break
                print(f"[realsense] start attempt {attempt}/{self.retries} "
                      f"failed: {exc}")
                if self.reset_on_retry:
                    _try_hardware_reset()
                time.sleep(self.retry_delay)
        raise RuntimeError(
            f"RealSense pipeline failed to start after {self.retries} attempts: "
            f"{last_exc}\n{_USB_HELP}"
        ) from last_exc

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
    try:
        devices = query_devices_with_retry()
    except RuntimeError as exc:
        print(exc)
        return 1

    if not devices:
        print("No RealSense device detected. Check the USB 3 connection.")
        return 1

    for name, serial in devices:
        print(f"Found: {name} (serial {serial})")

    try:
        with RealSenseCamera() as cam:
            print(f"Depth scale: {cam.depth_scale:.6f} meters/unit")
            got = 0
            for _ in range(30):
                frames = cam.wait_for_frames()
                if frames is not None:
                    got += 1
            print(f"Streamed {got}/30 valid framesets. Camera OK.")
    except RuntimeError as exc:
        print(exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_sanity_check())
