#!/bin/sh
# Build the Linux client binary inside a Debian 11 (bullseye) container so
# the result runs on antiX 21 and newer (glibc 2.31).
#
#   docker run --rm -v "$PWD:/src" -w /src python:3.11-slim-bullseye \
#       sh packaging/build-client-linux.sh x86_64
#   docker run --rm --platform linux/386 -v "$PWD:/src" -w /src \
#       python:3.11-slim-bullseye sh packaging/build-client-linux.sh i686

set -e
ARCH=${1:-$(uname -m)}

install_build_deps() {
    apt-get update -qq && \
        apt-get install -y -qq --no-install-recommends binutils gcc libc6-dev >/dev/null
}
if ! install_build_deps; then
    # Debian 11 is end of life, its packages move to archive.debian.org
    echo "using archive.debian.org"
    rm -f /etc/apt/sources.list.d/*
    printf '%s\n' \
        "deb http://archive.debian.org/debian bullseye main" \
        "deb http://archive.debian.org/debian bullseye-updates main" \
        "deb http://archive.debian.org/debian-security bullseye-security main" \
        > /etc/apt/sources.list
    echo 'Acquire::Check-Valid-Until "false";' > /etc/apt/apt.conf.d/99archive
    install_build_deps
fi

# CI mounts a cache at /root/.cache/pip; the python image may disable it
unset PIP_NO_CACHE_DIR
export PIP_CACHE_DIR=/root/.cache/pip
# pip ignores a cache directory that belongs to another user (the mount
# belongs to the CI runner user); the workflow gives it back afterwards
mkdir -p "$PIP_CACHE_DIR" && chown -R "$(id -u):$(id -g)" "$PIP_CACHE_DIR"
python -m pip install -q --upgrade pip
python -m pip install -q "pyinstaller>=6,<7" psutil "prompt_toolkit>=3.0.36" .
echo "pip cache: $(du -sh "$PIP_CACHE_DIR" 2>/dev/null | cut -f1)"

VERSION=$(python -c "import labdoo_rtk; print(labdoo_rtk.__version__)")
OUT=labdoo-rtk-client-$VERSION-linux-$ARCH

pyinstaller --noconfirm --clean --onefile \
    --name labdoo-rtk-client \
    --collect-submodules zeroconf \
    --collect-submodules websockets \
    --collect-submodules prompt_toolkit \
    --distpath build/dist-$ARCH --workpath build/work-$ARCH --specpath build \
    packaging/pyinstaller/client_entry.py

rm -rf "build/$OUT"
mkdir -p "build/$OUT" dist
cp "build/dist-$ARCH/labdoo-rtk-client" "build/$OUT/"
cp packaging/client/install.sh packaging/client/labdoo-rtk-client.init packaging/client/labdoo-client.ini \
   packaging/client/labdoo-rtk-log packaging/client/desktop-startup.sh "build/$OUT/"
chmod 0755 "build/$OUT/install.sh" "build/$OUT/labdoo-rtk-client.init" \
   "build/$OUT/labdoo-rtk-log" "build/$OUT/desktop-startup.sh"
tar -C build -czf "dist/$OUT.tar.gz" "$OUT"
"build/$OUT/labdoo-rtk-client" --version
echo "built dist/$OUT.tar.gz"
