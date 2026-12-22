#!/usr/bin/env bash
# Install the CDGX AI server on a Jetson from a USB stick, with no internet.
#
# The stick holds (all in the same folder as this script):
#   install-offline.sh        this script
#   VERSION                   e.g. 1.0.1
#   cdgx-all-<version>.tar    docker save of cdgx/tx2, cdgx/mqtt-service, postgres:16-alpine
#   docker-compose.yml  .env.example  check.sh  db-init/
#   docker-compose            (optional) the standalone compose program, installed if missing
#
# Usage, on the Jetson, as root:
#   sudo ./install-offline.sh        first run: loads the images, creates /opt/cdgx/.env, asks the basics
#   sudo ./install-offline.sh        run again after editing .env: starts everything and runs check.sh
#
# An update is the same thing with a new stick (new VERSION): .env is kept.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
INSTALL_DIR="${INSTALL_DIR:-/opt/cdgx}"
VERSION="$(tr -d '[:space:]' < "$SRC/VERSION")"
ENV_FILE="$INSTALL_DIR/.env"

say()  { echo ">> $*"; }
fail() { echo "!! $*" >&2; exit 1; }

# set_env KEY VALUE: replace or add KEY=VALUE in .env (no sed: the value may hold any character).
set_env() {
  local key="$1" value="$2"
  { grep -v "^${key}=" "$ENV_FILE" 2>/dev/null || true; printf '%s=%s\n' "$key" "$value"; } > "$ENV_FILE.tmp"
  mv "$ENV_FILE.tmp" "$ENV_FILE"
}
get_env() { grep "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2- || true; }

[ "$(id -u)" -eq 0 ] || fail "Run as root: sudo ./install-offline.sh"

# --- Prerequisites -----------------------------------------------------------------
say "Checking the Jetson"
[ -f /etc/nv_tegra_release ] && head -1 /etc/nv_tegra_release || echo "   (not a Jetson? /etc/nv_tegra_release is missing)"
command -v docker >/dev/null || fail "Docker is not installed (see USB-README.md)."
docker info 2>/dev/null | grep -qi nvidia \
  || fail "The NVIDIA container runtime is missing in Docker (tx2 needs the GPU)."

if ! command -v docker-compose >/dev/null; then
  [ -f "$SRC/docker-compose" ] || fail "docker-compose is not installed and not on the stick."
  say "Installing docker-compose from the stick"
  cp "$SRC/docker-compose" /usr/local/bin/docker-compose
  chmod +x /usr/local/bin/docker-compose
fi
docker-compose version >/dev/null || fail "docker-compose does not run on this machine."

FREE_MB="$(df -Pm / | awk 'NR==2 {print $4}')"
[ "$FREE_MB" -ge 6000 ] || fail "Only ${FREE_MB} MB free on /, need about 6000 MB."

# --- Images + files ------------------------------------------------------------------
# Image files on the stick: cdgx-*.tar (tx2 + mqtt-service, or everything in one file)
# and postgres-*.tar. Every one of them is loaded.
shopt -s nullglob
TARS=("$SRC"/cdgx-*.tar "$SRC"/postgres-*.tar)
[ "${#TARS[@]}" -gt 0 ] || fail "No image file (cdgx-*.tar / postgres-*.tar) next to the script"
NEED_LOAD=0
for img in "cdgx/tx2:$VERSION" "cdgx/mqtt-service:$VERSION" "postgres:16-alpine"; do
  docker image inspect "$img" >/dev/null 2>&1 || NEED_LOAD=1
done
if [ "$NEED_LOAD" -eq 0 ]; then
  say "Images $VERSION already loaded"
else
  for t in "${TARS[@]}"; do
    say "Loading $(basename "$t") (a few minutes)"
    docker load -i "$t"
  done
  for img in "cdgx/tx2:$VERSION" "cdgx/mqtt-service:$VERSION" "postgres:16-alpine"; do
    docker image inspect "$img" >/dev/null 2>&1 || fail "Image $img is still missing after loading the files"
  done
fi

say "Installing files into $INSTALL_DIR"
mkdir -p "$INSTALL_DIR"
cp "$SRC/docker-compose.yml" "$SRC/.env.example" "$SRC/check.sh" "$INSTALL_DIR/"
rm -rf "$INSTALL_DIR/db-init"
cp -r "$SRC/db-init" "$INSTALL_DIR/"
chmod +x "$INSTALL_DIR/check.sh"

# --- First run: create .env ------------------------------------------------------------
if [ ! -f "$ENV_FILE" ]; then
  cp "$INSTALL_DIR/.env.example" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  set_env CDGX_VERSION "$VERSION"
  # Milestone through its REST API (port 443): the TCP port is blocked by the network firewall.
  set_env MILESTONE_MODE rest
  set_env MILESTONE_API_URL "https://192.168.254.197"
  set_env MILESTONE_EVENT_ID_ALARM_HANDLE "4f2baba0-70ff-4f60-bd9e-7c24c80fdfec"
  set_env MILESTONE_EVENT_ID_CALL_BUTTON "da44f265-168f-4024-b267-64a7ffb9085f"
  set_env MILESTONE_VERIFY_TLS false
  echo
  echo "First install: a few settings for THIS train (Enter keeps the value in brackets)."
  read -r -p "Train name (TRAIN_ID) []: " ans;                          set_env TRAIN_ID "${ans:-}"
  read -r -p "Milestone URL [https://192.168.254.197]: " ans;           set_env MILESTONE_API_URL "${ans:-https://192.168.254.197}"
  read -r -p "Milestone user: " ans;                                     set_env MILESTONE_API_USER "${ans:-}"
  # docker-compose reads $ # quotes and spaces in .env specially, which would silently corrupt the password.
  while :; do
    read -r -s -p "Milestone password (hidden): " ans; echo
    case "$ans" in
      *'$'*|*'#'*|*'"'*|*"'"*|*' '*) echo "   Not accepted: no \$ # quotes or spaces in .env passwords (ask for another password).";;
      *) break;;
    esac
  done
  set_env MILESTONE_API_PASSWORD "${ans:-}"
  echo
  echo "Saved in $ENV_FILE. Check it (MQTT broker address, etc.), then run this script again:"
  echo "    nano $ENV_FILE"
  echo "    sudo $SRC/install-offline.sh"
  exit 0
fi

# --- Later runs: update the version, start, check ------------------------------------------
set_env CDGX_VERSION "$VERSION"
[ -n "$(get_env MILESTONE_API_USER)" ] || echo "   warning: MILESTONE_API_USER is empty in .env: alarms will not reach Milestone"

# A tx2 started by hand / by an old systemd unit would hold port 8000.
if systemctl is-active --quiet cdgx-tx2 2>/dev/null; then
  say "Stopping the old cdgx-tx2 systemd service"
  systemctl disable --now cdgx-tx2
fi

say "Starting CDGX $VERSION"
cd "$INSTALL_DIR"
docker-compose up -d --no-build

say "Waiting for the services (30 s)"
sleep 30
bash ./check.sh || { echo; echo "!! Some checks failed: see above, and 'docker logs tx2_service'."; exit 1; }
echo
say "Done. tx2 page: http://<this Jetson>:8000   Add the cameras and counting lines there."
