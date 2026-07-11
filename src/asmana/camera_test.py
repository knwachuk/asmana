"""Plain-OpenCV camera diagnostic (no librealsense).

Opens the camera through OpenCV's OS-level backend (AVFoundation on macOS, V4L2
on Linux, DirectShow/MSMF on Windows) rather than the RealSense SDK. This isolates
*where* a problem is:

    * OpenCV opens and reads frames  -> camera + USB are healthy; any RealSense
      failure is librealsense-specific (e.g. the macOS "failed to set power
      state" backend issue).
    * OpenCV also fails              -> the problem is lower down: USB cable/port,
      the device is unpowered, or the OS hasn't granted camera permission.

Usage:
    # Headless probe of camera indices 0..5 (grabs a few frames, no window):
    python -m asmana.camera_test --probe

    # Live preview from a specific index (needs a display):
    python -m asmana.camera_test --index 0

    # Probe a wider range:
    python -m asmana.camera_test --probe --max-index 10
"""

from __future__ import annotations

import argparse
import os
import time

# Must be set BEFORE cv2 loads the AVFoundation backend, or it has no effect.
# This skips OpenCV's own camera-authorization *request* on macOS. It does NOT
# grant macOS TCC permission — if the host app lacks Camera permission the OS
# can still withhold frames; this only avoids OpenCV's blocking auth prompt.
os.environ.setdefault("OPENCV_AVFOUNDATION_SKIP_AUTH", "1")

import cv2  # noqa: E402  (import intentionally after the env var above)


def _backend_name(cap: cv2.VideoCapture) -> str:
    try:
        return cap.getBackendName()
    except Exception:
        return "unknown"


def probe(max_index: int = 5, frames: int = 5) -> list[int]:
    """Try each index 0..max_index; report which open and can deliver frames.

    Returns the list of indices that produced at least one valid frame.
    """
    working: list[int] = []
    print(f"Probing camera indices 0..{max_index} via OpenCV "
          f"(OpenCV {cv2.__version__})\n")
    for idx in range(max_index + 1):
        cap = cv2.VideoCapture(idx)
        if not cap.isOpened():
            print(f"[{idx}] not opened")
            cap.release()
            continue

        got = 0
        h = w = 0
        for _ in range(frames):
            ok, frame = cap.read()
            if ok and frame is not None:
                got += 1
                h, w = frame.shape[:2]
        fps = cap.get(cv2.CAP_PROP_FPS)
        backend = _backend_name(cap)
        cap.release()

        if got:
            print(f"[{idx}] OK  backend={backend}  {w}x{h}  ~{fps:.0f}fps  "
                  f"({got}/{frames} frames)")
            working.append(idx)
        else:
            print(f"[{idx}] opened but delivered no frames (backend={backend})")

    print()
    if working:
        print(f"Working camera index(es): {working}")
    else:
        print("No camera delivered frames. Check the USB connection and, on "
              "macOS, grant camera permission to your terminal in\n"
              "System Settings > Privacy & Security > Camera.")
    return working


def preview(index: int = 0) -> int:
    """Open one camera index and show a live window until 'q'/ESC. Exit code."""
    cap = cv2.VideoCapture(index)
    if not cap.isOpened():
        print(f"Could not open camera index {index}.")
        return 1

    backend = _backend_name(cap)
    print(f"Streaming index {index} (backend={backend}). Press [q]/[ESC] to quit.")
    frames = 0
    t0 = time.time()
    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                print("Frame grab failed; stopping.")
                break
            frames += 1
            elapsed = max(time.time() - t0, 1e-6)
            cv2.putText(
                frame, f"index {index}  {frame.shape[1]}x{frame.shape[0]}  "
                f"{frames / elapsed:.1f} fps",
                (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2,
            )
            cv2.imshow("ASMaNA camera test (OpenCV)", frame)
            if (cv2.waitKey(1) & 0xFF) in (ord("q"), 27):
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()
    print(f"Grabbed {frames} frames.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", action="store_true",
                        help="Scan camera indices and report (headless).")
    parser.add_argument("--index", type=int, default=None,
                        help="Show a live preview from this camera index.")
    parser.add_argument("--max-index", type=int, default=5,
                        help="Highest index to scan in --probe mode (default 5).")
    args = parser.parse_args(argv)

    if args.index is not None:
        return preview(args.index)
    # Default to a probe if nothing else is requested.
    working = probe(args.max_index)
    return 0 if working else 1


if __name__ == "__main__":
    raise SystemExit(main())
