#!/usr/bin/env bash
# Build the CDGX AI server images and pack everything the Jetson needs into
# one offline bundle (the Jetson in the train has no internet).
#
# Run on a machine WITH internet and Docker, from the repo root:
#   ./deploy/build-images.sh 1.0.0
#
# Best on a Jetson (arm64). On an x86 PC it also works through QEMU
# emulation (docker buildx + binfmt), only slower: the first time run
#   docker run --privileged --rm tonistiigi/binfmt --install arm64
#
# Output: deploy/dist/cdgx-<version>.tar.gz, containing
#   images.tar            the 3 Docker images (tx2, mqtt-service, postgres)
#   docker-compose.yml, .env.example, db-init/, install.sh, check.sh
set -euo pipefail

VERSION="${1:?usage: $0 <version>   e.g. $0 1.0.0}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIST="$ROOT/deploy/dist"
STAGE="$DIST/cdgx-$VERSION"
POSTGRES_IMAGE="postgres:16-alpine"
TX2_IMAGE="cdgx/tx2:$VERSION"
MQTT_IMAGE="cdgx/mqtt-service:$VERSION"

cd "$ROOT"

if [ "$(uname -m)" = "aarch64" ]; then
  build() { docker build "$@"; }
  docker pull "$POSTGRES_IMAGE"
else
  echo ">> Not an arm64 machine: cross-building for linux/arm64 with buildx (slow)."
  build() { docker buildx build --platform linux/arm64 --load "$@"; }
  docker pull --platform linux/arm64 "$POSTGRES_IMAGE"
fi

echo ">> Building $TX2_IMAGE"
build -f tx2/Dockerfile -t "$TX2_IMAGE" .

echo ">> Building $MQTT_IMAGE"
build -t "$MQTT_IMAGE" bridge/mqtt-service

echo ">> Packing bundle"
rm -rf "$STAGE"
mkdir -p "$STAGE"
docker save "$TX2_IMAGE" "$MQTT_IMAGE" "$POSTGRES_IMAGE" -o "$STAGE/images.tar"
cp docker-compose.yml .env.example "$STAGE/"
cp -r db-init "$STAGE/"
cp deploy/install.sh deploy/check.sh "$STAGE/"
echo "$VERSION" > "$STAGE/VERSION"
tar -C "$DIST" -czf "$DIST/cdgx-$VERSION.tar.gz" "cdgx-$VERSION"
rm -rf "$STAGE"

echo ">> Done: $DIST/cdgx-$VERSION.tar.gz"
echo "   Copy it to the Jetson, then:"
echo "   tar xzf cdgx-$VERSION.tar.gz && cd cdgx-$VERSION && sudo ./install.sh"
