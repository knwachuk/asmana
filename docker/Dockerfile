# ASMaNA — arm64 Linux container for headless RealSense point-cloud capture.
#
# Build (from repo root):
#   docker build -f docker/Dockerfile -t asmana:arm64 .
#
# Run on an arm64 LINUX host with the camera attached (USB passthrough works):
#   docker run --rm -it --privileged \
#       -v "$(pwd)/output:/app/output" \
#       --device /dev/bus/usb \
#       asmana:arm64 python -m asmana.capture_point_cloud --auto
#
# On macOS/Windows Docker Desktop there is NO USB passthrough, so the live
# camera is unavailable inside the container; the image still builds and runs
# for offline/.bag processing and CI.
#
# python:3.12-slim is multi-arch; on an arm64 host Docker pulls the arm64 variant.
# NOTE: must be trixie (glibc 2.41), NOT bookworm (glibc 2.36). Intel's aarch64
# pyrealsense2 wheel is tagged manylinux2014 but actually requires GLIBC_2.38,
# so it fails to import on bookworm.
FROM python:3.12-slim-trixie

# Runtime libraries:
#   libusb-1.0-0  -> pyrealsense2 USB backend
#   libglib2.0-0  -> OpenCV
#   libgomp1      -> OpenMP used by numpy/opencv
#   usbutils      -> lsusb, for debugging device visibility
RUN apt-get update && apt-get install -y --no-install-recommends \
        libusb-1.0-0 \
        libglib2.0-0 \
        libgomp1 \
        usbutils \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install pinned deps first for layer caching.
COPY docker/requirements-docker.txt docker/requirements-docker.txt
RUN pip install --no-cache-dir -r docker/requirements-docker.txt

# Install the asmana package WITHOUT its declared deps (open3d has no aarch64
# wheel); the runtime deps are already provided by requirements-docker.txt.
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps -e .

RUN mkdir -p /app/output
VOLUME ["/app/output"]

# Default: report whether a camera is visible. Override with a capture command.
CMD ["python", "-m", "asmana.realsense_camera"]
