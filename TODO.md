# ASMaNA — TODO / Open Threads

Consolidated from work through **2026-07-28**. `main` now carries the base
package, RealSense capture, and the live streaming + recording edge server
(merged from `live-stream`). Feature work also lives on: `point-cloud-visualization`,
`add-point-cloud-visualization`, `ros2-nav2-slam`, `platform-3d-model`.

Legend: `[ ]` open · `[~]` partially done · priority **P1** (next) / **P2** / **P3**.

---

## 1. Streaming & recording (edge node — `src/asmana/stream_server.py`)
- [ ] **P1 — 10-minute rolling buffer.** Segment the recording (e.g. 10–30 s
  chunks) and prune to a bounded ~10 min window instead of one growing file.
- [ ] **P1 — Smaller codec.** MJPG is ~44 KB/frame (~390 MB for 5.4 min).
  Evaluate H.264 (`avc1`/`mp4v`) if the container's OpenCV build supports the
  writer; fall back to MJPG.
- [ ] **P2 — Record all sensors,** not just color (IR L/R, depth) — multi-stream
  session, one file per sensor or a muxed container.
- [ ] **P2 — Per-panel snapshot button** (small camera icon on each panel) to
  grab a single sensor without switching modes.
- [ ] **P3 — Real YOLO detector** in the color panel. The detection controls
  (Auto-record, Attach Frame to Clip, Use Capture Timestamp, Push Confidence)
  are currently labeled placeholders carried over from the POTHOLE reference.
- [ ] **P3 — Live 3D point-cloud web viewer** (three.js/WebGL) so the browser
  shows the cloud, not just color/depth; consider WebRTC for low-latency,
  many-viewer fan-out.
- [ ] **P2 — Mac-side point-cloud loop** (optional): poll `/cloud.ply` and
  re-render on an interval for a live 3D view on the workstation.

## 2. Sensors / telemetry (manifest placeholders already reserved)
- [ ] **P2 — GY-85 (IMU)** accel/gyro/mag → into the capture manifest
  (`sensors.gy85`).
- [ ] **P2 — NEO-6M (GPS)** lat/lon/fix → `sensors.neo6m` (also enables
  GPS-aided odometry for Nav2).
- [ ] **P2 — BMP280 (barometer)** pressure/temp/altitude → `sensors.bmp280`.
- Note: `asmana.capture/1` manifest schema already carries `null` placeholders
  for all three.

## 3. Field-streaming gateway (the "view any device, with permission" goal)
- [ ] **P1 — Gateway service:** authentication + authorization (role-based) and
  **TLS**. The edge server is intentionally **unauthenticated, LAN/dev only** —
  do not expose it publicly until the gateway exists.
- [ ] **P2 — Device registry** + reverse-proxy so permitted users see all field
  cameras in one authenticated view.
- [ ] **P2 — Real object-store credentials/secrets** (MinIO defaults are
  dev-only) and a `ASMANA_S3_ENDPOINT` pointing at the production/remote store.

## 4. Navigation — ROS 2 Nav2 + SLAM (`ros2-nav2-slam`, `ros2_ws/`)
- [ ] **P1 — Build & run `asmana:ros2`** on the now-64-bit Pi; bring up
  `bringup.launch.py` with the D435.
- [ ] **P1 — Odometry source** (`odom -> base_link`): wheel encoders from the
  Freenove 4WD chassis, GPS-aided, or visual-inertial (rtabmap `rgbd_odometry`,
  or RealSense IMU via `robot_localization`). SLAM + Nav2 require it.
- [ ] **P2 — Tune Nav2 params** (robot footprint, velocity limits, costmaps) for
  the physical platform.
- [ ] **P3 — Gazebo/sim bring-up** to exercise Nav2 without hardware.

## 5. Hardware / 3D platform (`platform-3d-model`, `hardware/platform/`)
- [ ] **P1 — Verify dimensions before printing:** Anker brick (`bank_l/bank_w`)
  and RealSense M3 hole spacing (`cam_m3_dx`) against the real units.
- [ ] **P2 — Assemble the rig:** Pi 4 + Ultimate GPS HAT + power bank + Freenove
  4WD chassis on the printed deck.
- [ ] **P3 — Platform extras:** snap-fit/bolt-on lid, wheel/caster mounts for a
  rolling base, split the camera riser into a separate bolt-on part.

## 6. Infrastructure / ops
- [ ] **P1 — Push to a remote** (e.g. GitHub) with all branches + tags
  (`v0.1.0-3d-point-cloud`). Nothing is pushed yet.
- [ ] **P2 — Persist Pi containers across reboots:** add `--restart unless-stopped`
  (or systemd/compose) for `asmana-minio` and `asmana-stream`; they are started
  manually today.
- [ ] **P2 — Consolidate branches:** decide whether to merge
  `add-point-cloud-visualization`, `platform-3d-model`, and `ros2-nav2-slam`
  into `main` (branch-per-feature currently hides files on `git switch`).
- [ ] **P3 — `docs/PI_SETUP.md`** deploy/resume guide (install Docker + udev,
  rsync, build image, run with `--device`) — offered earlier, not yet written.

## 7. Docs / reporting
- [ ] **P2 — Replace placeholder figures** in the 2026.07.15 ROS2/Nav2 WAR with
  the real screenshots (`docs/fig1_adafruit_cart.png`, `docs/fig2_git_history.png`).
- [ ] **P3 — BOM `.xlsx`:** fill real prices for the Raspberry Pi 4 and USB-C PSU
  (currently MSRP estimates); consider adding the RealSense D435 as a line item.
