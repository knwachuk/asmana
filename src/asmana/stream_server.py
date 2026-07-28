"""Live RealSense streaming service (edge node).

Runs on a capture device (e.g. the Pi) and serves the camera live over HTTP so
any browser on the network can view it. This is the per-device edge primitive
for the future field-streaming system: a gateway will later aggregate many of
these behind authentication.

Endpoints:
  /             index page (live color + depth side by side)
  /color        MJPEG stream of the color camera
  /depth        MJPEG stream of the colorized depth
  /snapshot.jpg latest color still (single JPEG)
  /cloud.ply    on-demand textured point cloud (binary PLY) from the live frame
  /healthz      plain-text status

SECURITY: this server is UNAUTHENTICATED and intended for trusted LAN / dev use
only. Do not expose it to the public internet. Authentication, authorization,
and TLS are a deliberate later layer (the gateway) before any field deployment.

Usage (inside the capture container, camera passed through):
    python -m asmana.stream_server --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import argparse
import os
import socket
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np
import pyrealsense2 as rs

from .realsense_camera import RealSenseCamera


class Streamer:
    """Owns the camera in one thread; publishes the latest encoded frames."""

    def __init__(self, width: int, height: int, fps: int):
        self.width, self.height, self.fps = width, height, fps
        self.lock = threading.Lock()
        self.color_jpg: bytes | None = None
        self.depth_jpg: bytes | None = None
        self.frame_no = 0
        self._stop = threading.Event()
        self._ply_req = threading.Event()
        self._ply_done = threading.Event()
        self._ply_bytes: bytes | None = None

    def run(self) -> None:
        jpg_q = [int(cv2.IMWRITE_JPEG_QUALITY), 80]
        with RealSenseCamera(self.width, self.height, self.fps) as cam:
            print(f"[stream] camera up ({self.width}x{self.height}@{self.fps}); "
                  f"depth_scale={cam.depth_scale:.4f}")
            while not self._stop.is_set():
                fr = cam.wait_for_frames()
                if fr is None:
                    continue
                color = np.asanyarray(fr.color.get_data())
                depth = np.asanyarray(fr.depth.get_data())
                depth_cm = cv2.applyColorMap(
                    cv2.convertScaleAbs(depth, alpha=0.03), cv2.COLORMAP_JET)
                _, cj = cv2.imencode(".jpg", color, jpg_q)
                _, dj = cv2.imencode(".jpg", depth_cm, jpg_q)
                with self.lock:
                    self.color_jpg = cj.tobytes()
                    self.depth_jpg = dj.tobytes()
                    self.frame_no += 1
                # Point-cloud export is done here (in the camera thread) so all
                # RealSense frame access stays single-threaded.
                if self._ply_req.is_set():
                    self._ply_bytes = self._export_ply(fr)
                    self._ply_req.clear()
                    self._ply_done.set()

    @staticmethod
    def _export_ply(fr) -> bytes | None:
        try:
            pc = rs.pointcloud()
            pc.map_to(fr.color)
            points = pc.calculate(fr.depth)
            tmp = tempfile.NamedTemporaryFile(suffix=".ply", delete=False)
            tmp.close()
            points.export_to_ply(tmp.name, fr.color)
            with open(tmp.name, "rb") as fh:
                data = fh.read()
            os.unlink(tmp.name)
            return data
        except Exception as exc:  # noqa: BLE001
            print(f"[stream] ply export failed: {exc}")
            return None

    def latest(self, which: str) -> bytes | None:
        with self.lock:
            return self.depth_jpg if which == "depth" else self.color_jpg

    def get_ply(self, timeout: float = 6.0) -> bytes | None:
        self._ply_done.clear()
        self._ply_req.set()
        return self._ply_bytes if self._ply_done.wait(timeout) else None

    def stop(self) -> None:
        self._stop.set()


STREAMER: Streamer | None = None
DEVICE = socket.gethostname()

_INDEX = f"""<!doctype html><html><head><meta charset="utf-8">
<title>ASMaNA — {DEVICE}</title>
<style>body{{background:#111;color:#eee;font-family:system-ui,sans-serif;margin:0;padding:16px}}
h1{{font-size:18px}} .wrap{{display:flex;gap:12px;flex-wrap:wrap}}
figure{{margin:0}} img{{width:480px;max-width:46vw;border:1px solid #333;background:#000}}
figcaption{{font-size:13px;color:#aaa;margin-top:4px}} a{{color:#6cf}}</style></head>
<body><h1>ASMaNA live capture — device: {DEVICE}</h1>
<div class="wrap">
<figure><img src="/color"><figcaption>Color</figcaption></figure>
<figure><img src="/depth"><figcaption>Depth (colorized)</figcaption></figure>
</div>
<p><a href="/cloud.ply">Download latest point cloud (.ply)</a> &middot;
<a href="/snapshot.jpg">Color snapshot</a></p>
<p style="color:#888;font-size:12px">Unauthenticated LAN/dev stream — do not expose publicly.</p>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # quieter logs
        pass

    def _send(self, code, ctype, body: bytes, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/":
            self._send(200, "text/html; charset=utf-8", _INDEX.encode())
        elif path == "/healthz":
            n = STREAMER.frame_no if STREAMER else 0
            self._send(200, "text/plain", f"ok device={DEVICE} frames={n}\n".encode())
        elif path in ("/color", "/depth"):
            self._mjpeg("depth" if path == "/depth" else "color")
        elif path == "/snapshot.jpg":
            img = STREAMER.latest("color") if STREAMER else None
            if img is None:
                self._send(503, "text/plain", b"no frame yet\n")
            else:
                self._send(200, "image/jpeg", img)
        elif path == "/cloud.ply":
            data = STREAMER.get_ply() if STREAMER else None
            if not data:
                self._send(503, "text/plain", b"point cloud unavailable\n")
            else:
                self._send(200, "application/octet-stream", data,
                           {"Content-Disposition": f'attachment; filename="{DEVICE}_cloud.ply"'})
        else:
            self._send(404, "text/plain", b"not found\n")

    def _mjpeg(self, which: str):
        self.send_response(200)
        self.send_header("Content-Type",
                         "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        last = -1
        try:
            while True:
                if STREAMER is None:
                    break
                if STREAMER.frame_no == last:
                    threading.Event().wait(1.0 / max(STREAMER.fps, 1))
                    continue
                last = STREAMER.frame_no
                img = STREAMER.latest(which)
                if img is None:
                    continue
                self.wfile.write(b"--frame\r\n")
                self.wfile.write(b"Content-Type: image/jpeg\r\n")
                self.wfile.write(f"Content-Length: {len(img)}\r\n\r\n".encode())
                self.wfile.write(img)
                self.wfile.write(b"\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass  # viewer disconnected


def main(argv: list[str] | None = None) -> int:
    global STREAMER
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--fps", type=int, default=30)
    args = ap.parse_args(argv)

    STREAMER = Streamer(args.width, args.height, args.fps)
    t = threading.Thread(target=STREAMER.run, daemon=True)
    t.start()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[stream] serving on http://{args.host}:{args.port}/  (device {DEVICE})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STREAMER.stop()
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
