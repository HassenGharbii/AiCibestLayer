# tx2 (camera line crossing, YOLOX-Nano on the GPU) for Jetson TX2 / JetPack 4.6.
#
# Base = NVIDIA's L4T PyTorch image for L4T r32.6.1 (= JetPack 4.6): Ubuntu
# 18.04, Python 3.6, CUDA 10.2 and a GPU build of torch. It only runs on a
# Jetson, with the NVIDIA container runtime (`runtime: nvidia` in compose).
# Ubuntu 18.04's glibc never uses clone3(), so the old-kernel/Docker 20.10.7
# thread problem seen with Debian bookworm does not apply here.
#
# Build context = repo root (the image also needs ../frontend):
#   docker build -f tx2/Dockerfile -t cdgx/tx2:<version> .
# The build needs internet (base image, pip, model weights). The Jetson in the
# train does not: build elsewhere, then `docker save` / `docker load`
# (see deploy/build-images.sh and deploy/install.sh).
ARG BASE_IMAGE=nvcr.io/nvidia/l4t-pytorch:r32.6.1-pth1.9-py3
FROM ${BASE_IMAGE}

# OPENBLAS_CORETYPE: numpy 1.19.5 crashes with "Illegal instruction" on Jetson
# (and under QEMU emulation at build time) unless OpenBLAS is told which CPU
# kernel to use. Seen on the real Jetson as signal=ILL when tx2 ran without it.
#
# No PIP_* variables here: the base image ships Ubuntu 18.04's pip 9, which
# crashes (Exception in _build_session) when PIP_NO_CACHE_DIR is set. The pip
# flags are passed on each command line instead, which every pip version accepts.
# LANG/LC_ALL: the image has no locale, so Python 3.6 reads files as ASCII and
# pip died on a non-ASCII character in requirements.txt (UnicodeDecodeError).
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    OPENBLAS_CORETYPE=ARMV8

# libpq-dev/gcc: in case no psycopg2 wheel exists for aarch64/py3.6 and pip
# has to build it. python3-opencv: only installed if the base has no cv2.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libpq-dev gcc python3-dev curl \
 && (python3 -c "import cv2" 2>/dev/null || apt-get install -y --no-install-recommends python3-opencv) \
 && rm -rf /var/lib/apt/lists/*

# pip 21.3.1 is the last pip for Python 3.6 and understands manylinux2014 wheels.
RUN python3 -m pip install --no-cache-dir --upgrade "pip<22"

WORKDIR /opt/cdgx

COPY tx2/requirements.txt tx2/requirements.txt
RUN python3 -m pip install --no-cache-dir --disable-pip-version-check -r tx2/requirements.txt

# yolox: `pip install yolox` runs its setup.py, which does `import torch`; that
# fails in a plain `docker build` on JetPack 4.x (the CUDA libraries, e.g.
# libcurand.so.10, are only mounted at run time). We only need its pure-Python
# model code (yolox.exp / yolox.models), so unpack the pinned sdist ourselves.
# `yolox/exp/default` is a symlink to ../../exps/default in the sdist: replace
# it with a real copy so yolox.exp.default.yolox_nano can be imported.
ENV YOLOX_SDIST=https://files.pythonhosted.org/packages/f8/a1/08f57037146540133673aecca2c371064d567928beaebc69611e4c7745b0/yolox-0.3.0.tar.gz \
    YOLOX_SHA256=1b8ee68846434408c40074f0806259fe3b9387181e562dbc435ea666533d8d08
RUN SP=/usr/local/lib/python3.6/dist-packages \
 && curl -fsSL -o /tmp/yolox.tar.gz "$YOLOX_SDIST" \
 && echo "$YOLOX_SHA256  /tmp/yolox.tar.gz" | sha256sum -c - \
 && tar -xzf /tmp/yolox.tar.gz -C /tmp \
 && cp -r /tmp/yolox-0.3.0/yolox "$SP/yolox" \
 && rm -rf "$SP/yolox/exp/default" \
 && cp -r /tmp/yolox-0.3.0/exps/default "$SP/yolox/exp/default" \
 && touch "$SP/yolox/exp/default/__init__.py" \
 && test -f "$SP/yolox/exp/default/yolox_nano.py" \
 && rm -rf /tmp/yolox.tar.gz /tmp/yolox-0.3.0

# Weights baked into the image: the Jetson has no internet to download them.
RUN mkdir -p tx2/weights \
 && curl -fsSL -o tx2/weights/yolox_nano.pth \
    https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_nano.pth

# OpenCV. The base image has an EMPTY `cv2` folder, so `import cv2` succeeds
# without providing anything (the apt install above was skipped, and the
# detector then died with "module 'cv2' has no attribute 'resize'"). Test for a
# real function instead of the bare import, and install Ubuntu's build if needed.
RUN python3 -c "import cv2; cv2.resize" 2>/dev/null \
 || (apt-get update \
     && apt-get install -y --no-install-recommends python3-opencv \
     && rm -rf /var/lib/apt/lists/*)

COPY tx2/__init__.py tx2/__init__.py
COPY tx2/app tx2/app
COPY frontend frontend

# Fails the build now rather than on the train if an import is missing.
# torch/yolox are not imported here: on JetPack 4.x the CUDA libraries are
# mounted from the host by the NVIDIA runtime only when the container runs,
# so `import torch` fails during a plain `docker build`. The detector imports
# them lazily, and deploy/install.sh checks them on the Jetson.
RUN python3 -c "import cv2, fastapi, psycopg2; cv2.resize; cv2.VideoCapture; from tx2.app import main"

EXPOSE 8000
CMD ["python3", "-m", "uvicorn", "tx2.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
