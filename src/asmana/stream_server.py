"""Live RealSense streaming service (edge node) — "Camera Workspace".

Runs on a capture device (e.g. the Pi) and serves the camera live over HTTP so
any browser on the network can view it. The edge primitive for the future
multi-device field-streaming system (a gateway will later aggregate many of
these behind authentication).

Adapts to the connected camera and exposes its sensors by index:

    idx 0   left  (mono cameras expose only this)
    idx 1   right (present on stereo cameras)
    idx 2   depth (present when the camera has a depth stream)
    color   the RGB sensor (shown as the COLOR panel), when present

Endpoints:
  /                 the Camera Workspace UI
  /indices          JSON: camera type + the streams/sensors available
  /stream/<key>     MJPEG for a sensor (key = ir_left|ir_right|color|depth)
  /snapshot.jpg     downloadable still; ?keys=a,b,c composites those sensors
                    (defaults to color), labeled, with a timestamped filename
  /cloud.ply        on-demand textured point cloud (needs depth)
  /captures         JSON: recorded sessions (grouped, enriched from manifests)
  /download?key=    download a stored object (video or manifest) as attachment
  /healthz          plain-text status
  POST /record/start {operator_id}  ·  POST /record/stop

SECURITY: UNAUTHENTICATED, for trusted LAN / dev use only. Authentication,
authorization, and TLS are a deliberate later layer (the gateway) before any
field deployment.

Usage (inside the capture container, camera passed through):
    python -m asmana.stream_server --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import socket
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np
import pyrealsense2 as rs

from .objectstore import make_store
from .realsense_camera import _USB_HELP, _is_transient, _try_hardware_reset

# key -> (our idx, panel label, kind). Order defines panel layout.
STREAM_META = {
    "ir_left":  (0, "IR · LEFT", "left"),
    "ir_right": (1, "IR · RIGHT", "right"),
    "color":    (None, "COLOR", "color"),
    "depth":    (2, "DEPTH · IR", "depth"),
}


class Streamer:
    """Owns the camera in one thread; publishes latest encoded frames per sensor."""

    def __init__(self, width: int, height: int, fps: int):
        self.width, self.height, self.fps = width, height, fps
        self.lock = threading.Lock()
        self.jpg: dict[str, bytes] = {}      # key -> latest JPEG
        self.count: dict[str, int] = {}      # key -> frame counter
        self.rate: dict[str, float] = {}     # key -> measured fps
        self._t0: dict[str, float] = {}
        self.available: list[str] = []       # keys present on this camera
        self.camera_type = "unknown"         # mono | stereo
        self.has_depth = False
        self.has_color = False
        self.frame_no = 0
        self._stop = threading.Event()
        self._ply_req = threading.Event()
        self._ply_done = threading.Event()
        self._ply_bytes: bytes | None = None
        # recording state
        self._rec_lock = threading.Lock()
        self.recording = False
        self._writer = None
        self._rec_path: str | None = None
        self._rec_frames = 0
        self._session: dict | None = None
        self._objstore = None

    # -- pipeline bring-up with graceful fallback ------------------------
    def _config(self, ir: bool, depth: bool, color: bool) -> rs.config:
        cfg = rs.config()
        if depth:
            cfg.enable_stream(rs.stream.depth, self.width, self.height, rs.format.z16, self.fps)
        if color:
            cfg.enable_stream(rs.stream.color, self.width, self.height, rs.format.bgr8, self.fps)
        if ir:
            cfg.enable_stream(rs.stream.infrared, 1, self.width, self.height, rs.format.y8, self.fps)
            cfg.enable_stream(rs.stream.infrared, 2, self.width, self.height, rs.format.y8, self.fps)
        return cfg

    def _start(self):
        """Try full (IR+depth+color); degrade on failure. Returns (pipeline, spec)."""
        attempts = [
            dict(ir=True, depth=True, color=True),
            dict(ir=False, depth=True, color=True),
            dict(ir=False, depth=False, color=True),
        ]
        last = None
        for spec in attempts:
            for _ in range(3):
                pipe = rs.pipeline()
                try:
                    pipe.start(self._config(**spec))
                    return pipe, spec
                except RuntimeError as exc:
                    last = exc
                    try:
                        pipe.stop()
                    except RuntimeError:
                        pass
                    if _is_transient(exc):
                        print(f"[stream] transient start error, resetting: {exc}")
                        _try_hardware_reset()
                        time.sleep(2)
                    else:
                        break  # config unsupported -> next spec
        raise RuntimeError(f"could not start any stream config: {last}\n{_USB_HELP}")

    def _register(self, spec: dict) -> None:
        keys = []
        if spec["ir"]:
            keys += ["ir_left", "ir_right"]
        if spec["color"]:
            keys.append("color")
        if spec["depth"]:
            keys.append("depth")
        self.available = [k for k in STREAM_META if k in keys]  # stable order
        self.has_depth = spec["depth"]
        self.has_color = spec["color"]
        self.camera_type = "stereo" if spec["ir"] else "mono"
        now = time.monotonic()
        for k in self.available:
            self.count[k] = 0
            self.rate[k] = 0.0
            self._t0[k] = now

    def run(self) -> None:
        q = [int(cv2.IMWRITE_JPEG_QUALITY), 80]
        pipe, spec = self._start()
        self._register(spec)
        print(f"[stream] {self.camera_type} camera; streams={self.available} "
              f"({self.width}x{self.height}@{self.fps})")
        # fps measured with a rolling counter per key
        win = {k: [0, time.monotonic()] for k in self.available}
        try:
            while not self._stop.is_set():
                frames = pipe.wait_for_frames()
                if spec["color"]:
                    c = frames.get_color_frame()
                    if c:
                        color_bgr = np.asanyarray(c.get_data())
                        self._store("color", color_bgr, q, win)
                        self._record_frame(color_bgr)
                if spec["ir"]:
                    ir1 = frames.get_infrared_frame(1)
                    ir2 = frames.get_infrared_frame(2)
                    if ir1:
                        self._store("ir_left", np.asanyarray(ir1.get_data()), q, win)
                    if ir2:
                        self._store("ir_right", np.asanyarray(ir2.get_data()), q, win)
                if spec["depth"]:
                    d = frames.get_depth_frame()
                    if d:
                        depth = np.asanyarray(d.get_data())
                        cm = cv2.applyColorMap(cv2.convertScaleAbs(depth, alpha=0.03),
                                               cv2.COLORMAP_JET)
                        self._store("depth", cm, q, win)
                with self.lock:
                    self.frame_no += 1
                if self._ply_req.is_set() and spec["depth"] and spec["color"]:
                    self._ply_bytes = self._export_ply(frames)
                    self._ply_req.clear()
                    self._ply_done.set()
                elif self._ply_req.is_set():
                    self._ply_bytes = None
                    self._ply_req.clear()
                    self._ply_done.set()
        finally:
            try:
                pipe.stop()
            except RuntimeError:
                pass

    def _store(self, key, img, q, win) -> None:
        ok, enc = cv2.imencode(".jpg", img, q)
        if not ok:
            return
        c, t0 = win[key]
        c += 1
        now = time.monotonic()
        rate = self.rate.get(key, 0.0)
        if now - t0 >= 1.0:
            rate = round(c / (now - t0), 1)
            win[key] = [0, now]
        else:
            win[key] = [c, t0]
        with self.lock:
            self.jpg[key] = enc.tobytes()
            self.rate[key] = rate

    @staticmethod
    def _export_ply(frames) -> bytes | None:
        try:
            color = frames.get_color_frame()
            depth = frames.get_depth_frame()
            pc = rs.pointcloud()
            pc.map_to(color)
            points = pc.calculate(depth)
            tmp = tempfile.NamedTemporaryFile(suffix=".ply", delete=False)
            tmp.close()
            points.export_to_ply(tmp.name, color)
            with open(tmp.name, "rb") as fh:
                data = fh.read()
            os.unlink(tmp.name)
            return data
        except Exception as exc:  # noqa: BLE001
            print(f"[stream] ply export failed: {exc}")
            return None

    def latest(self, key: str) -> bytes | None:
        with self.lock:
            return self.jpg.get(key)

    def snapshot(self, keys: list[str]) -> bytes | None:
        """Composite the latest frame of each requested sensor into one labeled JPEG."""
        keys = [k for k in keys if k in STREAM_META] or ["color"]
        with self.lock:
            raw = {k: self.jpg.get(k) for k in keys}
        imgs = []
        for k in keys:
            buf = raw.get(k)
            if not buf:
                continue
            im = cv2.imdecode(np.frombuffer(buf, np.uint8), cv2.IMREAD_COLOR)
            if im is None:
                continue
            label = STREAM_META[k][1]
            cv2.rectangle(im, (0, 0), (im.shape[1], 26), (0, 0, 0), -1)
            cv2.putText(im, label, (8, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                        (255, 255, 255), 1, cv2.LINE_AA)
            imgs.append(im)
        if not imgs:
            return None
        h = min(i.shape[0] for i in imgs)
        imgs = [cv2.resize(i, (round(i.shape[1] * h / i.shape[0]), h)) for i in imgs]
        canvas = cv2.hconcat(imgs) if len(imgs) > 1 else imgs[0]
        ok, enc = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        return enc.tobytes() if ok else None

    def indices(self) -> dict:
        with self.lock:
            streams = []
            for k in self.available:
                idx, label, kind = STREAM_META[k]
                streams.append({"key": k, "idx": idx, "label": label,
                                "kind": kind, "fps": self.rate.get(k, 0.0)})
        return {"device": DEVICE, "camera_type": self.camera_type,
                "has_depth": self.has_depth, "has_color": self.has_color,
                "streams": streams,
                "recording": self.recording, "session": self._session}

    def get_ply(self, timeout: float = 6.0) -> bytes | None:
        self._ply_done.clear()
        self._ply_req.set()
        return self._ply_bytes if self._ply_done.wait(timeout) else None

    # -- recording -------------------------------------------------------
    def _store_get(self):
        if self._objstore is None:
            self._objstore = make_store()
        return self._objstore

    def _record_frame(self, bgr: np.ndarray) -> None:
        with self._rec_lock:
            if self.recording and self._writer is not None:
                self._writer.write(bgr)
                self._rec_frames += 1

    def start_record(self, operator_id: str) -> dict:
        """Begin a capture session. Metadata (device/operator/timestamp) is
        recorded once here; per-frame video is written until stop_record()."""
        with self._rec_lock:
            if self.recording:
                return {"ok": False, "error": "already recording", "session": self._session}
            if not self.has_color:
                return {"ok": False, "error": "no color stream available to record"}
            start = datetime.datetime.now(datetime.timezone.utc)
            sid = f"{DEVICE}_{start.strftime('%Y%m%dT%H%M%SZ')}"
            path = os.path.join(tempfile.gettempdir(), sid + ".avi")
            writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"),
                                     float(self.fps), (self.width, self.height))
            if not writer.isOpened():
                return {"ok": False, "error": "could not open video writer"}
            self._writer = writer
            self._rec_path = path
            self._rec_frames = 0
            self._session = {"session_id": sid, "device_id": DEVICE,
                             "operator_id": operator_id or "unknown",
                             "started_at": start.isoformat()}
            self.recording = True
        print(f"[rec] START {sid} operator={operator_id!r}")
        return {"ok": True, "session": self._session}

    def stop_record(self) -> dict:
        """Finalize the session: write the manifest once and upload both to
        the object store (local MinIO by default, filesystem fallback)."""
        with self._rec_lock:
            if not self.recording:
                return {"ok": False, "error": "not recording"}
            self.recording = False
            writer, path = self._writer, self._rec_path
            frames, session = self._rec_frames, dict(self._session or {})
            self._writer = self._rec_path = self._session = None
        if writer is not None:
            writer.release()
        end = datetime.datetime.now(datetime.timezone.utc)
        start = datetime.datetime.fromisoformat(session["started_at"])
        duration = (end - start).total_seconds()
        with open(path, "rb") as fh:
            video_bytes = fh.read()
        os.unlink(path)
        sid = session["session_id"]
        key_video = f"{DEVICE}/{sid}/video.avi"
        manifest = {
            "schema": "asmana.capture/1",
            "session_id": sid,
            "device_id": session["device_id"],
            "operator_id": session["operator_id"],
            "started_at": session["started_at"],
            "ended_at": end.isoformat(),
            "duration_s": round(duration, 2),
            "video": {"key": key_video, "codec": "MJPG", "container": "avi",
                      "width": self.width, "height": self.height, "fps": self.fps,
                      "frames": frames, "bytes": len(video_bytes)},
            "streams_recorded": ["color"],
            # Filled once real telemetry is wired in; placeholders keep the
            # schema stable for GY-85 (IMU), NEO-6M (GPS), BMP280 (baro).
            "sensors": {"gy85": None, "neo6m": None, "bmp280": None},
            "notes": "v1 single-session color capture; 10-min rolling buffer TODO",
        }
        store = self._store_get()
        video_url = store.put(key_video, video_bytes, "video/x-msvideo")
        manifest_url = store.put(f"{DEVICE}/{sid}/manifest.json",
                                 json.dumps(manifest, indent=2).encode(), "application/json")
        print(f"[rec] STOP {sid} frames={frames} dur={duration:.1f}s -> {video_url}")
        return {"ok": True, "manifest": manifest, "video_url": video_url,
                "manifest_url": manifest_url, "store": store.kind, "location": store.location}

    def list_captures(self) -> dict:
        """Group stored objects into sessions and enrich from each manifest."""
        store = self._store_get()
        try:
            objs = store.list()
        except Exception as exc:  # noqa: BLE001
            print(f"[captures] list failed: {exc}")
            return {"store": store.kind, "location": store.location, "captures": []}
        sessions: dict[str, dict] = {}
        for key, size in objs:
            parts = key.split("/")
            if len(parts) < 2:
                continue
            sess, base = parts[-2], parts[-1]
            entry = sessions.setdefault(sess, {"session_id": sess, "files": {}})
            entry["files"][base] = {"key": key, "size": size}
        out = []
        for entry in sessions.values():
            mf = entry["files"].get("manifest.json")
            if mf:
                try:
                    m = json.loads(store.get(mf["key"]))
                    for k in ("device_id", "operator_id", "started_at", "ended_at", "duration_s"):
                        entry[k] = m.get(k)
                    entry["video_meta"] = m.get("video", {})
                    entry["sensors"] = m.get("sensors", {})
                except Exception:  # noqa: BLE001
                    pass
            out.append(entry)
        out.sort(key=lambda e: e.get("started_at") or "", reverse=True)
        return {"store": store.kind, "location": store.location, "captures": out}

    def get_object(self, key: str) -> bytes | None:
        """Fetch an object, but only if it exists in the store (no arbitrary reads)."""
        store = self._store_get()
        try:
            valid = {k for k, _ in store.list()}
        except Exception:  # noqa: BLE001
            return None
        if key not in valid:
            return None
        return store.get(key)

    def stop(self) -> None:
        self._stop.set()


STREAMER: Streamer | None = None
DEVICE = socket.gethostname()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, ctype, body: bytes, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = {}
        if not STREAMER:
            self._send(503, "application/json", b'{"ok":false,"error":"no streamer"}')
            return
        if path == "/record/start":
            q = parse_qs(urlparse(self.path).query)
            operator = (body.get("operator_id") or q.get("operator", [""])[0] or "").strip()
            res = STREAMER.start_record(operator)
            self._send(200 if res.get("ok") else 409, "application/json",
                       json.dumps(res).encode())
        elif path == "/record/stop":
            res = STREAMER.stop_record()
            self._send(200 if res.get("ok") else 409, "application/json",
                       json.dumps(res, indent=2).encode())
        else:
            self._send(404, "text/plain", b"not found\n")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/":
            self._send(200, "text/html; charset=utf-8", WORKSPACE_HTML.encode())
        elif path == "/indices":
            body = json.dumps(STREAMER.indices() if STREAMER else {}).encode()
            self._send(200, "application/json", body)
        elif path == "/healthz":
            n = STREAMER.frame_no if STREAMER else 0
            self._send(200, "text/plain", f"ok device={DEVICE} frames={n}\n".encode())
        elif path.startswith("/stream/"):
            key = path[len("/stream/"):]
            if STREAMER and key in STREAM_META:
                self._mjpeg(key)
            else:
                self._send(404, "text/plain", b"unknown stream\n")
        elif path == "/snapshot.jpg":
            qs = parse_qs(urlparse(self.path).query)
            keys = [k for k in qs.get("keys", [""])[0].split(",") if k]
            img = STREAMER.snapshot(keys) if STREAMER else None
            if img:
                stamp = time.strftime("%Y%m%d_%H%M%S")
                tag = "-".join(keys) if keys else "color"
                fname = f"{DEVICE}_{tag}_{stamp}.jpg"
                self._send(200, "image/jpeg", img,
                           {"Content-Disposition": f'attachment; filename="{fname}"'})
            else:
                self._send(503, "text/plain", b"no frame\n")
        elif path == "/cloud.ply":
            data = STREAMER.get_ply() if STREAMER else None
            if data:
                self._send(200, "application/octet-stream", data,
                           {"Content-Disposition": f'attachment; filename="{DEVICE}_cloud.ply"'})
            else:
                self._send(503, "text/plain", b"point cloud unavailable (needs depth+color)\n")
        elif path == "/captures":
            body = json.dumps(STREAMER.list_captures() if STREAMER else {}).encode()
            self._send(200, "application/json", body)
        elif path == "/download":
            key = parse_qs(urlparse(self.path).query).get("key", [""])[0]
            data = STREAMER.get_object(key) if (STREAMER and key) else None
            if data is None:
                self._send(404, "text/plain", b"not found\n")
            else:
                parts = key.split("/")
                fname = ("_".join(parts[-2:]) if len(parts) >= 2 else parts[-1])
                ctype = ("video/x-msvideo" if key.endswith(".avi")
                         else "application/json" if key.endswith(".json")
                         else "application/octet-stream")
                self._send(200, ctype, data,
                           {"Content-Disposition": f'attachment; filename="{fname}"'})
        else:
            self._send(404, "text/plain", b"not found\n")

    def _mjpeg(self, key: str):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            while STREAMER is not None:
                img = STREAMER.latest(key)
                if img is None:
                    time.sleep(0.05)
                    continue
                self.wfile.write(b"--frame\r\n")
                self.wfile.write(b"Content-Type: image/jpeg\r\n")
                self.wfile.write(f"Content-Length: {len(img)}\r\n\r\n".encode())
                self.wfile.write(img)
                self.wfile.write(b"\r\n")
                time.sleep(1.0 / max(STREAMER.fps, 1))
        except (BrokenPipeError, ConnectionResetError):
            pass


# --------------------------------------------------------------------------- #
# Camera Workspace UI (resembles the POTHOLE project workspace)
# --------------------------------------------------------------------------- #
WORKSPACE_HTML = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ASMaNA — Camera Workspace</title>
<style>
:root{--bg:#0a0e17;--panel:#0f1524;--edge:#1e2740;--ink:#e6ebf5;--mut:#8a97b3;
--grn:#3ad07a;--red:#c8503f;--chip:#141c2e;--acc:#2b3a5c}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font-family:ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:18px}
.top{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
h1{font-size:22px;font-weight:700;margin:0}
.seg{display:flex;background:var(--panel);border:1px solid var(--edge);border-radius:12px;overflow:hidden}
.seg button{background:transparent;color:var(--mut);border:0;padding:9px 20px;font-size:15px;
font-weight:600;cursor:pointer}
.seg button.on{background:var(--acc);color:#fff}
.seg button:disabled{opacity:.35;cursor:not-allowed}
.bar{display:flex;align-items:center;gap:12px;margin:16px 0 12px;flex-wrap:wrap}
.btn{background:var(--panel);border:1px solid var(--edge);color:var(--ink);
padding:11px 20px;border-radius:12px;font-size:15px;font-weight:600;cursor:pointer}
.btn:hover{border-color:var(--acc)}
.btn.danger{background:var(--red);border-color:var(--red);color:#fff}
.chk{display:flex;align-items:center;gap:8px;color:var(--ink);font-size:15px;margin-left:4px}
.chk input{width:18px;height:18px;accent-color:var(--grn)}
.opin{background:var(--panel);border:1px solid var(--edge);color:var(--ink);
padding:11px 14px;border-radius:12px;font-size:15px;width:150px}
.opin:focus{outline:none;border-color:var(--acc)}
#recBtn.rec{background:var(--red);border-color:var(--red);color:#fff}
.recdot{color:var(--red);animation:blink 1s steps(2,start) infinite}
@keyframes blink{50%{opacity:.25}}
.status{border:1px solid #244; background:rgba(58,208,122,.06);border-radius:12px;
padding:12px 16px;color:var(--grn);font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
font-size:15px;margin-bottom:14px}
.grid{display:flex;gap:2px;background:#000;border:1px solid var(--edge);border-radius:12px;overflow:hidden}
.panel{position:relative;flex:1;min-height:340px;background:#05070d;display:flex;align-items:center;justify-content:center}
.panel img{width:100%;height:100%;object-fit:cover;display:block}
.panel .nosig{color:#33405e;font-size:26px;font-weight:700;letter-spacing:1px}
.badges{position:absolute;top:10px;left:10px;display:flex;flex-direction:column;gap:6px}
.badge{background:rgba(10,14,23,.82);border:1px solid var(--edge);border-radius:8px;
padding:4px 10px;font-family:ui-monospace,Menlo,monospace;font-size:13px;color:var(--ink)}
.plabel{position:absolute;bottom:10px;left:0;right:0;text-align:center;color:var(--mut);
font-family:ui-monospace,Menlo,monospace;font-size:14px;letter-spacing:.5px}
.foot{display:flex;gap:12px;margin-top:14px}
.foot .btn{flex:1;text-align:center}
.note{color:var(--mut);font-size:12px;margin-top:10px}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#1a2338;
border:1px solid var(--acc);color:var(--ink);padding:10px 16px;border-radius:10px;
font-size:14px;opacity:0;transition:opacity .2s;pointer-events:none}
#toast.show{opacity:1}
.capwrap{margin-top:24px}
.caphead{display:flex;align-items:center;justify-content:space-between;margin-bottom:8px}
.caphead span{font-size:17px;font-weight:700}
.captbl{width:100%;border-collapse:collapse;background:var(--panel);
border:1px solid var(--edge);border-radius:12px;overflow:hidden;font-size:14px}
.captbl th,.captbl td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--edge)}
.captbl th{color:var(--mut);font-weight:600;background:#0c1320}
.captbl td{font-family:ui-monospace,Menlo,monospace;color:var(--ink)}
.captbl tr:last-child td{border-bottom:0}
.dl{color:#6cf;text-decoration:none;margin-right:14px}
.dl:hover{text-decoration:underline}
.empty{color:var(--mut);padding:12px}
</style></head>
<body><div class="wrap">
  <div class="top">
    <h1>Camera Workspace</h1>
    <div class="seg" id="modes">
      <button data-mode="mono">Mono</button>
      <button data-mode="stereo">Stereo</button>
      <button data-mode="depth">Depth</button>
    </div>
  </div>

  <div class="bar">
    <button class="btn" id="listBtn">List Indices</button>
    <button class="btn danger" id="streamBtn">Stop Stream</button>
    <button class="btn" id="snapBtn">Snapshot</button>
    <input id="operator" class="opin" placeholder="Operator ID" autocomplete="off">
    <button class="btn" id="recBtn">&#9679; Record</button>
    <label class="chk"><input type="checkbox" id="autorec"> Auto-record detections</label>
  </div>

  <div class="status" id="status">connecting…</div>
  <div class="grid" id="grid"></div>

  <div class="foot">
    <button class="btn" data-ph="Attach Frame to Clip">Attach Frame to Clip</button>
    <button class="btn" data-ph="Use Capture Timestamp">Use Capture Timestamp</button>
    <button class="btn" data-ph="Push Confidence">Push Confidence</button>
  </div>
  <div class="note">Edge node — unauthenticated LAN/dev stream. Detection controls
  (auto-record, clip, confidence) are placeholders from the POTHOLE workflow and are
  not wired in the ASMaNA edge node.</div>

  <div class="capwrap">
    <div class="caphead"><span>Captures</span>
      <button class="btn" id="capRefresh">Refresh</button></div>
    <table class="captbl"><thead><tr>
      <th>Started (UTC)</th><th>Operator</th><th>Device</th><th>Dur</th>
      <th>Frames</th><th>Size</th><th>Download</th>
    </tr></thead><tbody id="capbody"></tbody></table>
    <div class="note" id="capstore"></div>
  </div>
</div>
<div id="toast"></div>
<script>
const MODE_PANELS = {          // which stream keys show per mode
  mono:   ["color"],           // mono camera -> single sensor (falls back to ir_left)
  stereo: ["ir_left","ir_right","color"],
  depth:  ["depth","color"],
};
let INFO = null, mode = "stereo", streaming = true, recording = false;
const grid = document.getElementById("grid");
const statusEl = document.getElementById("status");
const recBtn = document.getElementById("recBtn");

function toast(m){const t=document.getElementById("toast");t.textContent=m;t.classList.add("show");
  clearTimeout(t._h);t._h=setTimeout(()=>t.classList.remove("show"),1800);}

function have(key){return INFO && INFO.streams.some(s=>s.key===key);}
function meta(key){return (INFO.streams.find(s=>s.key===key))||null;}

function render(){
  grid.innerHTML="";
  let keys = (MODE_PANELS[mode]||[]).filter(have);
  if(mode==="mono" && !have("color")) keys = ["ir_left"].filter(have);
  if(keys.length===0) keys = INFO ? INFO.streams.map(s=>s.key).slice(0,3) : [];
  for(const key of keys){
    const m = meta(key) || {idx:null,label:key,kind:key,fps:0};
    const p = document.createElement("div"); p.className="panel";
    const idxTxt = (m.idx===null||m.idx===undefined) ? "color" : ("idx "+m.idx);
    p.innerHTML = `
      <img alt="${m.label}" data-key="${key}" ${streaming?`src="/stream/${key}"`:""}>
      <div class="badges">
        <div class="badge" data-fps="${key}">${(m.fps||0).toFixed(1)} fps</div>
        <div class="badge">${idxTxt}${INFO.camera_type==="stereo"&&key.startsWith("ir")?" · 1":""}</div>
        <div class="badge">cap —</div>
        <div class="badge">${INFO.camera_type}</div>
      </div>
      <div class="plabel">${m.label}</div>`;
    if(!streaming){const d=document.createElement("div");d.className="nosig";d.textContent="no signal";p.appendChild(d);}
    grid.appendChild(p);
  }
  if(keys.length===0){grid.innerHTML='<div class="panel"><div class="nosig">no signal — start stream to begin</div></div>';}
}

function setModeButtons(){
  document.querySelectorAll("#modes button").forEach(b=>{
    const md=b.dataset.mode;
    let ok = md==="mono" || (md==="stereo" && INFO.camera_type==="stereo") || (md==="depth" && INFO.has_depth);
    b.disabled = !ok; b.classList.toggle("on", md===mode);
  });
}

async function refresh(){
  try{
    const r = await fetch("/indices"); INFO = await r.json();
    if(!INFO.streams){statusEl.textContent="waiting for camera…";return;}
    // pick a valid default mode for this camera the first time
    if(!refresh._init){
      mode = INFO.camera_type==="stereo" ? "stereo" : (INFO.has_depth ? "depth" : "mono");
      refresh._init = true; setModeButtons(); render();
    }
    recording = !!INFO.recording;
    recBtn.innerHTML = recording ? "&#9632; Stop Capture" : "&#9679; Record";
    recBtn.classList.toggle("rec", recording);
    const base = `stream ${streaming?"running":"stopped"} · ${INFO.camera_type} camera · `
      + INFO.streams.map(s=>s.key+" "+s.fps.toFixed(0)+"fps").join("  ·  ");
    statusEl.innerHTML = (recording && INFO.session)
      ? `<span class="recdot">&#9679; REC</span> ${INFO.session.session_id} · op ${INFO.session.operator_id} · ${base}`
      : base;
    setModeButtons();
    // update fps badges live without reloading imgs
    for(const s of INFO.streams){
      const el = grid.querySelector(`[data-fps="${s.key}"]`);
      if(el) el.textContent = s.fps.toFixed(1)+" fps";
    }
  }catch(e){ statusEl.textContent = "connection lost — retrying…"; }
}

document.getElementById("modes").addEventListener("click", e=>{
  const b=e.target.closest("button"); if(!b||b.disabled)return;
  mode=b.dataset.mode; setModeButtons(); render();
});
document.getElementById("streamBtn").addEventListener("click", e=>{
  streaming=!streaming;
  e.target.textContent = streaming?"Stop Stream":"Start Stream";
  e.target.classList.toggle("danger", streaming);
  render();
});
document.getElementById("snapBtn").addEventListener("click", ()=>{
  // snapshot exactly the panels currently on screen (composited, one file)
  const keys = [...grid.querySelectorAll("img[data-key]")].map(i=>i.dataset.key);
  const url = "/snapshot.jpg" + (keys.length ? "?keys="+encodeURIComponent(keys.join(",")) : "");
  const a = document.createElement("a");
  a.href = url; a.download = "";           // Content-Disposition sets the filename
  document.body.appendChild(a); a.click(); a.remove();
  toast("Snapshot: " + (keys.join(" · ") || "color"));
});
document.getElementById("listBtn").addEventListener("click", ()=>{
  if(!INFO)return;
  const lines = INFO.streams.map(s=>`  ${s.idx===null?"—":("idx "+s.idx)}  ${s.key.padEnd(9)} ${s.kind.padEnd(6)} ${s.fps.toFixed(1)}fps`);
  alert(`Device: ${INFO.device}\nType: ${INFO.camera_type}  depth:${INFO.has_depth}  color:${INFO.has_color}\n\n`+lines.join("\n"));
});
recBtn.addEventListener("click", async ()=>{
  if(!recording){
    const opEl=document.getElementById("operator"); const op=opEl.value.trim();
    if(!op){ toast("Enter an Operator ID to record"); opEl.focus(); return; }
    recBtn.disabled=true;
    try{
      const r=await fetch("/record/start",{method:"POST",
        headers:{"Content-Type":"application/json"},body:JSON.stringify({operator_id:op})});
      const j=await r.json();
      toast(j.ok ? "Recording · "+j.session.session_id : "Start failed: "+(j.error||""));
    }catch(e){ toast("Start failed"); } finally{ recBtn.disabled=false; refresh(); }
  } else {
    recBtn.disabled=true; toast("Finalizing capture…");
    try{
      const r=await fetch("/record/stop",{method:"POST"});
      const j=await r.json();
      toast(j.ok ? `Saved ${j.manifest.video.frames} frames (${j.manifest.duration_s}s) → ${j.store}`
                 : "Stop failed: "+(j.error||""));
    }catch(e){ toast("Stop failed"); } finally{ recBtn.disabled=false; refresh(); loadCaptures(); }
  }
});
document.querySelectorAll(".foot .btn").forEach(b=>b.addEventListener("click",()=>{
  toast(`"${b.dataset.ph}" — POTHOLE detection control, not wired in ASMaNA edge node`);
}));

async function loadCaptures(){
  try{
    const d = await (await fetch("/captures")).json();
    const body = document.getElementById("capbody"); body.innerHTML = "";
    const caps = d.captures || [];
    if(!caps.length){
      body.innerHTML = '<tr><td colspan="7" class="empty">No captures yet — enter an Operator ID and press Record.</td></tr>';
    }
    for(const c of caps){
      const vid = c.files && c.files["video.avi"] ? c.files["video.avi"].key : null;
      const man = c.files && c.files["manifest.json"] ? c.files["manifest.json"].key : null;
      const vm = c.video_meta || {};
      const size = vm.bytes ? (vm.bytes/1048576).toFixed(1)+" MB" : "—";
      const started = c.started_at ? c.started_at.replace("T"," ").slice(0,19) : "—";
      const tr = document.createElement("tr");
      tr.innerHTML = `<td>${started}</td><td>${c.operator_id||"—"}</td><td>${c.device_id||"—"}</td>`
        + `<td>${c.duration_s!=null?c.duration_s+"s":"—"}</td><td>${vm.frames??"—"}</td><td>${size}</td>`
        + `<td>${vid?`<a class="dl" href="/download?key=${encodeURIComponent(vid)}" download>video</a>`:""}`
        + `${man?`<a class="dl" href="/download?key=${encodeURIComponent(man)}" download>metadata</a>`:""}</td>`;
      body.appendChild(tr);
    }
    document.getElementById("capstore").textContent = d.location ? ("store: "+d.location) : "";
  }catch(e){ /* keep last render */ }
}
document.getElementById("capRefresh").addEventListener("click", loadCaptures);

refresh(); setInterval(refresh, 1000);
loadCaptures();
</script></body></html>"""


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
    threading.Thread(target=STREAMER.run, daemon=True).start()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[stream] Camera Workspace on http://{args.host}:{args.port}/  (device {DEVICE})")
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
