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

apt-get update -qq
apt-get install -y -qq --no-install-recommends binutils gcc libc6-dev >/dev/null

python -m pip install -q --upgrade pip
python -m pip install -q "pyinstaller>=6,<7" psutil .

VERSION=$(python -c "import labdoo_rtk; print(labdoo_rtk.__version__)")
OUT=labdoo-rtk-client-$VERSION-linux-$ARCH

pyinstaller --noconfirm --clean --onefile \
    --name labdoo-rtk-client \
    --collect-submodules zeroconf \
    --collect-submodules websockets \
    --distpath build/dist-$ARCH --workpath build/work-$ARCH --specpath build \
    packaging/pyinstaller/client_entry.py

rm -rf "build/$OUT"
mkdir -p "build/$OUT" dist
cp "build/dist-$ARCH/labdoo-rtk-client" "build/$OUT/"
cp packaging/client/install.sh packaging/client/labdoo-rtk-client.init packaging/client/labdoo-client.ini "build/$OUT/"
chmod 0755 "build/$OUT/install.sh" "build/$OUT/labdoo-rtk-client.init"
tar -C build -czf "dist/$OUT.tar.gz" "$OUT"
"build/$OUT/labdoo-rtk-client" --version
echo "built dist/$OUT.tar.gz"
