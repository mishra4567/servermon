#!/usr/bin/env bash
# servermon installer for a Linux server.
#
#   Run it from the project folder:   sudo bash install.sh
#   Options:
#     --domain monitor.example.com   add HTTPS with Caddy (the domain must point at this server; ports 80 and 443 open)
#     --docker | --native            how to run it (default: Docker if it is running, otherwise native)
#     --yes                          ask no questions, use the defaults
#
# It is safe to run again: it updates the code and keeps your .env (your key and settings).
set -euo pipefail

INSTALL_DIR="${INSTALL_DIR:-/opt/servermon}"    # where servermon lives on the server
BIN_DIR="${BIN_DIR:-/usr/local/bin}"            # where the "servermon" command is placed
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOMAIN=""
YES=0
NEW_KEY=""
MODE=""
DATA_DIR="${DATA_DIR:-/var/lib/servermon}"

say()  { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33mWARNING:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }
interactive() { [ "$YES" -eq 0 ] && [ -t 0 ]; }

# ---------- options ----------
while [ $# -gt 0 ]; do
  case "$1" in
    --domain) DOMAIN="${2:-}"; [ -n "$DOMAIN" ] || die "--domain needs a name, for example --domain monitor.example.com"; shift 2 ;;
    --yes|-y) YES=1; shift ;;
    --docker) MODE=docker; shift ;;
    --native) MODE=native; shift ;;
    -h|--help) sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "Unknown option: $1 (try --help)" ;;
  esac
done
if [ -n "$DOMAIN" ] && ! [[ "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}$ ]]; then
  die "'$DOMAIN' does not look like a domain name."
fi

# ---------- checks ----------
[ "$(uname -s)" = "Linux" ] || die "This installer is for Linux servers."
[ "$(id -u)" -eq 0 ] || die "Run it with sudo:  sudo bash install.sh"
for item in app cli Dockerfile pyproject.toml docker-compose.yml docker-compose.https.yml; do
  [ -e "$SRC/$item" ] || die "'$item' not found next to install.sh. Run the installer from the servermon project folder."
done

# ---------- how to run it ----------
has_docker() { command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; }
if [ -z "$MODE" ]; then
  if [ -n "$DOMAIN" ] || [ -f "$INSTALL_DIR/Caddyfile" ]; then MODE=docker
  elif [ -f "$INSTALL_DIR/.native" ]; then MODE=native
  elif has_docker; then MODE=docker
  else MODE=native; fi
fi
[ "$MODE" = docker ] || [ -z "$DOMAIN" ] || die "--domain (HTTPS) currently needs Docker mode."
say "Install mode: $MODE"

if [ "$MODE" = docker ]; then
if ! command -v docker >/dev/null 2>&1; then
  say "Docker is not installed."
  REPLY="y"
  if interactive; then read -r -p "Install Docker now with the official script from get.docker.com? [Y/n] " REPLY || true; fi
  [[ "${REPLY:-y}" =~ ^[Nn] ]] && die "Docker is required. Install it, then run this script again."
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker >/dev/null 2>&1 || true
fi
docker compose version >/dev/null 2>&1 || die "The Docker Compose plugin is missing (package: docker-compose-plugin). Install it and run this script again."
docker info >/dev/null 2>&1 || die "Docker is installed but not running. Try: sudo systemctl start docker"
else
  if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then INIT=systemd
  elif command -v rc-service >/dev/null 2>&1; then INIT=openrc
  else die "Native mode needs systemd or OpenRC. Try --docker."; fi

  say "Installing system packages"
  if command -v apt-get >/dev/null 2>&1; then apt-get update -qq && apt-get install -y -qq python3 python3-venv python3-pip
  elif command -v dnf >/dev/null 2>&1; then dnf install -y -q python3 python3-pip; dnf install -y -q python3.11 || true
  elif command -v yum >/dev/null 2>&1; then yum install -y -q python3 python3-pip; yum install -y -q python3.11 || true
  elif command -v zypper >/dev/null 2>&1; then zypper -n install python3 python3-pip; zypper -n install python311 || true
  elif command -v pacman >/dev/null 2>&1; then pacman -S --noconfirm --needed python python-pip
  elif command -v apk >/dev/null 2>&1; then apk add python3 py3-pip coreutils gcc musl-dev python3-dev linux-headers
  else warn "Unknown package manager. Using the Python that is already installed."; fi

  PY=""
  for c in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then PY="$c"; break; fi
  done
  [ -n "$PY" ] || die "Python 3.10+ with venv was not found. Install it, or use --docker."
fi

# ---------- copy the program files ----------
say "Installing to $INSTALL_DIR"
mkdir -p "$INSTALL_DIR"
if [ "$(cd "$INSTALL_DIR" && pwd)" != "$SRC" ]; then
  for item in app cli Dockerfile pyproject.toml docker-compose.yml docker-compose.https.yml; do
    rm -rf "${INSTALL_DIR:?}/$item"
    cp -a "$SRC/$item" "$INSTALL_DIR/"
  done
  for script in install.sh uninstall.sh; do   # keep the scripts too, for later updates and removal
    if [ -f "$SRC/$script" ]; then cp -a "$SRC/$script" "$INSTALL_DIR/"; fi
  done
  find "$INSTALL_DIR" -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
fi

# ---------- settings file (.env) ----------
ENV_FILE="$INSTALL_DIR/.env"
gen_key() { openssl rand -hex 32 2>/dev/null || head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'; }

if [ -f "$ENV_FILE" ]; then
  say "Keeping your existing $ENV_FILE (key and settings are not changed)."
else
  say "Creating $ENV_FILE with a new random API key"
  NEW_KEY="$(gen_key)"
  ( umask 077
    {
      echo "SERVERMON_API_KEY=$NEW_KEY"
      echo "SERVERMON_CORS_ORIGINS=http://127.0.0.1:5500,http://localhost:5500,http://127.0.0.1:3000,http://localhost:3000"
    } > "$ENV_FILE" )

  # Optional Gmail alerts: from environment variables, or ask.
  user="${SERVERMON_SMTP_USER:-}"; pass="${SERVERMON_SMTP_PASSWORD:-}"; to="${SERVERMON_ALERT_TO:-}"
  if [ -z "$user" ] && interactive; then
    read -r -p "Set up Gmail alerts now? (needs an App Password) [y/N] " a || true
    if [[ "${a:-n}" =~ ^[Yy] ]]; then
      read -r -p "  Gmail address: " user
      read -r -s -p "  App password (16 characters, typing is hidden): " pass; echo
      read -r -p "  Send alerts to [$user]: " to
    fi
  fi
  pass="${pass// /}"
  if [ -n "$user" ] && [ -n "$pass" ]; then
    { echo "SERVERMON_SMTP_USER=$user"; echo "SERVERMON_SMTP_PASSWORD=$pass"; echo "SERVERMON_ALERT_TO=${to:-$user}"; } >> "$ENV_FILE"
    say "Gmail alerts saved. Check them later with:  servermon alerts --test"
  fi
fi
chmod 600 "$ENV_FILE"   # only root can read the key and the mail password

# ---------- HTTPS (optional) ----------
if [ -n "$DOMAIN" ]; then
  say "Adding HTTPS for $DOMAIN (Caddy)"
  printf '%s {\n    reverse_proxy 127.0.0.1:8080\n}\n' "$DOMAIN" > "$INSTALL_DIR/Caddyfile"
  grep -q '^COMPOSE_FILE=' "$ENV_FILE" || echo "COMPOSE_FILE=docker-compose.yml:docker-compose.https.yml" >> "$ENV_FILE"
fi
FILES="-f docker-compose.yml"
[ -f "$INSTALL_DIR/Caddyfile" ] && FILES="-f docker-compose.yml -f docker-compose.https.yml"

# ---------- build and start ----------
if [ "$MODE" = docker ]; then
  # stop a native install first, so port 8080 is free
  if [ -f "$INSTALL_DIR/.native" ]; then
    systemctl disable --now servermon >/dev/null 2>&1 || true
    rc-service servermon stop >/dev/null 2>&1 || true
    rc-update del servermon >/dev/null 2>&1 || true
    rm -f "$INSTALL_DIR/.native" /etc/systemd/system/servermon.service /etc/init.d/servermon
  fi
  say "Building and starting servermon (the first build takes a minute or two)"
  # shellcheck disable=SC2086
  ( cd "$INSTALL_DIR" && docker compose $FILES up -d --build )
  mkdir -p "$BIN_DIR"
  cat > "$BIN_DIR/servermon" <<'WRAP'
#!/bin/sh
# servermon command: runs the CLI inside the servermon container.
if [ -t 0 ] && [ -t 1 ]; then T="-it"; else T="-i"; fi
exec docker exec $T servermon servermon "$@"
WRAP
else
  if command -v docker >/dev/null 2>&1; then docker rm -f servermon >/dev/null 2>&1 || true; fi
  say "Installing Python packages"
  "$PY" -m venv "$INSTALL_DIR/venv"
  "$INSTALL_DIR/venv/bin/pip" install -q --upgrade "$INSTALL_DIR"
  mkdir -p "$DATA_DIR"; chmod 700 "$DATA_DIR"
  sed -i 's/\r$//' "$ENV_FILE"
  cat > "$INSTALL_DIR/run.sh" <<RUN
#!/bin/sh
export SERVERMON_DATA="$DATA_DIR" SERVERMON_DOCS="\${SERVERMON_DOCS:-0}"
export SERVERMON_TRUSTED_PROXIES="\${SERVERMON_TRUSTED_PROXIES:-127.0.0.1}"
exec "$INSTALL_DIR/venv/bin/uvicorn" app.main:app --host "\${SERVERMON_HOST:-127.0.0.1}" --port "\${SERVERMON_PORT:-8080}"
RUN
  chmod 755 "$INSTALL_DIR/run.sh"
  touch "$INSTALL_DIR/.native"

  if [ "$INIT" = systemd ]; then
    cat > /etc/systemd/system/servermon.service <<UNIT
[Unit]
Description=servermon
After=network.target

[Service]
EnvironmentFile=$ENV_FILE
ExecStart=$INSTALL_DIR/run.sh
Restart=always
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT
    systemctl daemon-reload
    systemctl enable -q servermon
    systemctl restart servermon
  else
    cat > /etc/init.d/servermon <<RC
#!/sbin/openrc-run
supervisor=supervise-daemon
command="$INSTALL_DIR/run.sh"
output_log="/var/log/servermon.log"
error_log="/var/log/servermon.log"
start_pre() {
  while IFS='=' read -r k v; do
    case "\$k" in SERVERMON_*) export "\$k=\$v" ;; esac
  done < "$ENV_FILE"
}
RC
    chmod 755 /etc/init.d/servermon
    rc-update add servermon default >/dev/null
    rc-service servermon restart
  fi

  mkdir -p "$BIN_DIR"
  cat > "$BIN_DIR/servermon" <<WRAP
#!/bin/sh
get() { sed -n "s/^\$1=//p" "$ENV_FILE" | tr -d '\r' | head -n 1; }
SERVERMON_API_KEY="\$(get SERVERMON_API_KEY)"
PORT="\$(get SERVERMON_PORT)"
export SERVERMON_API_KEY SERVERMON_URL="http://127.0.0.1:\${PORT:-8080}"
exec "$INSTALL_DIR/venv/bin/servermon" "\$@"
WRAP
fi
chmod 755 "$BIN_DIR/servermon"

# ---------- wait until it answers ----------
say "Waiting for servermon to answer"
ok=0
PORT=8080
if [ "$MODE" = docker ]; then CHECK=(docker exec servermon python); LOGS="cd $INSTALL_DIR && sudo docker compose logs -f servermon"
else
  CHECK=("$INSTALL_DIR/venv/bin/python")
  p="$(sed -n 's/^SERVERMON_PORT=//p' "$ENV_FILE" | head -n 1)"; PORT="${p:-8080}"
  if [ "$INIT" = systemd ]; then LOGS="sudo journalctl -u servermon -f"; else LOGS="sudo tail -f /var/log/servermon.log"; fi
fi
for _ in $(seq 1 40); do
  if "${CHECK[@]}" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:$PORT/api/health', timeout=2)" >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
if [ "$ok" -ne 1 ]; then
  warn "servermon did not answer within 80 seconds. See the log:  $LOGS"
  exit 1
fi

# ---------- done ----------
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"; IP="${IP:-YOUR_SERVER_IP}"
echo
say "servermon is running."
if [ -n "$NEW_KEY" ]; then
  echo
  echo "  Your API key (shown only now; it is also saved in $ENV_FILE):"
  echo
  echo "    $NEW_KEY"
  echo
  echo "  Copy it somewhere safe. You need it to log in to the dashboard."
fi
cat <<MSG

  Use the command line:     sudo servermon status        (also: disks, ps, storage, history, alerts)
  See the log:              $LOGS
  Update later:             copy the newer project folder to the server and run:  sudo bash install.sh
  Remove:                   sudo bash $INSTALL_DIR/uninstall.sh

  The API listens only on 127.0.0.1:$PORT of this server (nobody outside can reach it).
  To open the dashboard from your own computer, run this on YOUR computer and keep it open:
      ssh -L 8080:127.0.0.1:$PORT YOUR_USER@$IP
  then log in with API address http://127.0.0.1:8080 and the key above.
MSG
if [ -n "$DOMAIN" ]; then
  echo "  HTTPS: your API address is https://$DOMAIN  (allow ports 80 and 443 in your firewall: sudo ufw allow 80/tcp && sudo ufw allow 443/tcp)"
fi
