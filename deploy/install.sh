#!/usr/bin/env bash
# Install or update the CDGX AI server on a Jetson, offline.
#
#   tar xzf cdgx-<version>.tar.gz && cd cdgx-<version> && sudo ./install.sh
#
# - loads the Docker images from images.tar (no internet needed)
# - installs into a FIXED folder (/opt/cdgx by default): the database volume
#   is tied to that folder's project name, so updates keep the data
# - first install: creates /opt/cdgx/.env from .env.example and stops so you
#   can fill in TRAIN_ID / MILESTONE_HOST; run ./install.sh again afterwards
# - update: keeps .env, only changes CDGX_VERSION
# Rollback = run install.sh from the previous bundle.
set -euo pipefail

BUNDLE="$(cd "$(dirname "$0")" && pwd)"
INSTALL_DIR="${INSTALL_DIR:-/opt/cdgx}"
VERSION="$(cat "$BUNDLE/VERSION")"

say()  { echo ">> $*"; }
fail() { echo "!! $*" >&2; exit 1; }

# --- Prerequisites -------------------------------------------------------------
command -v docker >/dev/null || fail "Docker is not installed."
if docker compose version >/dev/null 2>&1; then
  COMPOSE="docker compose"
elif command -v docker-compose >/dev/null; then
  COMPOSE="docker-compose"
else
  fail "Neither 'docker compose' nor 'docker-compose' is available."
fi
docker info 2>/dev/null | grep -qi nvidia \
  || fail "The NVIDIA container runtime is missing (needed by tx2 for the GPU). Install nvidia-container-runtime (JetPack)."

# --- Files -----------------------------------------------------------------------
say "Installing version $VERSION into $INSTALL_DIR"
mkdir -p "$INSTALL_DIR"
cp "$BUNDLE/docker-compose.yml" "$BUNDLE/.env.example" "$BUNDLE/check.sh" "$INSTALL_DIR/"
rm -rf "$INSTALL_DIR/db-init"
cp -r "$BUNDLE/db-init" "$INSTALL_DIR/"
chmod +x "$INSTALL_DIR/check.sh"

ENV_FILE="$INSTALL_DIR/.env"
if [ ! -f "$ENV_FILE" ]; then
  cp "$BUNDLE/.env.example" "$ENV_FILE"
  # Migration from the first manual install (repo folder, other project
  # name): reuse its database volume instead of starting empty.
  OLD_PROJECT="$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' aicibestlayer_db 2>/dev/null || true)"
  if [ -n "$OLD_PROJECT" ] && [ "$OLD_PROJECT" != "$(basename "$INSTALL_DIR")" ]; then
    echo "COMPOSE_PROJECT_NAME=$OLD_PROJECT" >> "$ENV_FILE"
    say "Existing installation found (project '$OLD_PROJECT'): its database will be kept."
  fi
  echo
  echo "First install: edit $ENV_FILE (at least TRAIN_ID and MILESTONE_HOST),"
  echo "then run this script again."
  exit 0
fi

if grep -q '^CDGX_VERSION=' "$ENV_FILE"; then
  sed -i "s/^CDGX_VERSION=.*/CDGX_VERSION=$VERSION/" "$ENV_FILE"
else
  echo "CDGX_VERSION=$VERSION" >> "$ENV_FILE"
fi

# --- Images ----------------------------------------------------------------------
say "Loading Docker images (a few minutes)"
docker load -i "$BUNDLE/images.tar"

# --- Old tx2 outside Docker ---------------------------------------------------------
# Port 8000 held by something that is not our container = the old bare-metal
# tx2 (venv/systemd). Both cannot run at the same time.
if ! docker ps --format '{{.Names}}' | grep -qx tx2_service; then
  if (ss -ltnp 2>/dev/null || netstat -ltnp 2>/dev/null) | grep -q ':8000 '; then
    fail "Port 8000 is already used (old tx2 outside Docker?). Stop and disable it first, e.g.:
   sudo systemctl stop <tx2 service> && sudo systemctl disable <tx2 service>
   (find it with: sudo ss -ltnp | grep :8000)"
  fi
fi

# --- Start -----------------------------------------------------------------------
# Containers of the first manual install have the same names; remove them
# (containers only — the database is in a volume and is kept).
for name in aicibestlayer_db mqtt_bridge_service; do
  project="$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.working_dir" }}' "$name" 2>/dev/null || true)"
  if [ -n "$project" ] && [ "$project" != "$INSTALL_DIR" ]; then
    say "Removing old container $name (from $project); data volumes are kept"
    docker rm -f "$name" >/dev/null
  fi
done

cd "$INSTALL_DIR"
say "Starting services"
$COMPOSE up -d --no-build --remove-orphans

say "Waiting 20 s for the services to start"
sleep 20
./check.sh || true
