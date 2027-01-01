FROM ubuntu:24.04

ARG BLENDER_VERSION=5.2.6

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl xz-utils ffmpeg python3 python3-venv \
        libegl1 libgl1 libglvnd0 libvulkan1 libx11-6 libxext6 libxi6 libxxf86vm1 libxfixes3 libxrender1 \
        libxkbcommon0 libsm6 libice6 \
    && rm -rf /var/lib/apt/lists/*

RUN set -eu; \
    base="https://download.blender.org/release/Blender${BLENDER_VERSION%.*}"; \
    file="blender-${BLENDER_VERSION}-linux-x64.tar.xz"; \
    mkdir -p /opt/blender /tmp/dl; cd /tmp/dl; \
    curl -fsSL --retry 3 -O "$base/$file"; \
    curl -fsSL --retry 3 "$base/blender-${BLENDER_VERSION}.sha256" | grep " $file\$" > checksum; \
    sha256sum -c checksum; \
    tar -xJf "$file" -C /opt/blender --strip-components=1; \
    rm -rf /tmp/dl; \
    /opt/blender/blender -b --version

COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

# Blender keeps its config and shader cache in HOME; the container runs as an arbitrary user.
RUN mkdir -p /home/app /data /assets && chmod 1777 /home/app /data /assets
ENV HOME=/home/app PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /srv
COPY app app
COPY render render
COPY scripts scripts

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
