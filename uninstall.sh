#!/usr/bin/env bash
# Removes servermon from this server.
#   sudo bash uninstall.sh            stops and removes the containers and the "servermon" command, KEEPS your data and .env
#   sudo bash uninstall.sh --purge    also deletes the data (history, scan, alert state), the .env (key!) and /opt/servermon
#   --yes                             ask no questions
set -euo pipefail

main() {
  INSTALL_DIR="${INSTALL_DIR:-/opt/servermon}"
  BIN_DIR="${BIN_DIR:-/usr/local/bin}"
  PURGE=0; YES=0
  for a in "$@"; do
    case "$a" in
      --purge) PURGE=1 ;;
      --yes|-y) YES=1 ;;
      -h|--help) sed -n '2,6p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
      *) echo "Unknown option: $a" >&2; exit 1 ;;
    esac
  done
  [ "$(id -u)" -eq 0 ] || { echo "Run it with sudo:  sudo bash uninstall.sh" >&2; exit 1; }

  if [ "$YES" -eq 0 ] && [ -t 0 ]; then
    msg="Stop and remove servermon (your data and .env are kept)?"
    [ "$PURGE" -eq 1 ] && msg="Stop and DELETE servermon, its data and your API key?"
    read -r -p "$msg [y/N] " r || true
    [[ "${r:-n}" =~ ^[Yy] ]] || { echo "Nothing changed."; exit 0; }
  fi

  if [ -d "$INSTALL_DIR" ] && command -v docker >/dev/null 2>&1; then
    FILES="-f docker-compose.yml"
    [ -f "$INSTALL_DIR/Caddyfile" ] && FILES="-f docker-compose.yml -f docker-compose.https.yml"
    DOWN="down"; [ "$PURGE" -eq 1 ] && DOWN="down -v"   # -v also removes the data volumes
    # shellcheck disable=SC2086
    ( cd "$INSTALL_DIR" && docker compose $FILES $DOWN ) || true
  fi
  if [ -f "$INSTALL_DIR/.native" ]; then
    systemctl disable --now servermon >/dev/null 2>&1 || true
    rc-service servermon stop >/dev/null 2>&1 || true
    rc-update del servermon >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/servermon.service /etc/init.d/servermon
    systemctl daemon-reload >/dev/null 2>&1 || true
    if [ "$PURGE" -eq 1 ]; then rm -rf "${DATA_DIR:-/var/lib/servermon}"; fi
  fi
  rm -f "$BIN_DIR/servermon"
  if [ "$PURGE" -eq 1 ]; then rm -rf "${INSTALL_DIR:?}"; echo "servermon was removed, including its data and key."
  else echo "servermon was stopped. Your files are still in $INSTALL_DIR (add --purge to delete them)."; fi
}

main "$@"
exit