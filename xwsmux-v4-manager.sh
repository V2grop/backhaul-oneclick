#!/usr/bin/env bash
set -Eeuo pipefail

# XWSMUX V4 Manager
# Management-layer redesign for the existing Backhaul Premium v1.4.0 core.
# This does not alter the XWSMUX wire protocol or claim to change core internals.

VERSION="4.0.0"
REPO="${BACKHAUL_REPO:-V2grop/backhaul-oneclick}"
BRANCH="${BACKHAUL_BRANCH:-codex/xwsmux-v4-redesign}"
BASE="/root/backhaul-core"
LEGACY_MANAGER="${BASE}/backhaul_xwsmux_max.sh"
SERVICE_DIR="/etc/systemd/system"

C0='\033[0m'; C1='\033[1;36m'; C2='\033[1;32m'; C3='\033[1;33m'; C4='\033[1;31m'
say(){ printf "%b\n" "$*"; }
info(){ say "${C1}[INFO]${C0} $*"; }
ok(){ say "${C2}[ OK ]${C0} $*"; }
warn(){ say "${C3}[WARN]${C0} $*"; }
die(){ say "${C4}[FAIL]${C0} $*" >&2; exit 1; }
need_root(){ [[ ${EUID:-$(id -u)} -eq 0 ]] || die "Run as root."; }
have(){ command -v "$1" >/dev/null 2>&1; }

banner(){
  clear 2>/dev/null || true
  say "${C1}╔══════════════════════════════════════════════╗"
  say "║          BACKHAUL · XWSMUX MANAGER           ║"
  say "║                    v${VERSION}                    ║"
  say "╚══════════════════════════════════════════════╝${C0}"
  say "Management-layer redesign | conservative defaults | rollback-first"
  echo
}

fetch_manager(){
  local tmp url
  tmp="$(mktemp)"
  url="https://raw.githubusercontent.com/${REPO}/${BRANCH}/oneclick-xwsmux-max.sh"
  info "Downloading the verified legacy installer/engine..."
  curl -fLsS --retry 3 --connect-timeout 12 "$url" -o "$tmp" || { rm -f "$tmp"; die "Could not download installer."; }
  bash -n "$tmp" || { rm -f "$tmp"; die "Downloaded installer failed Bash syntax validation."; }
  install -o root -g root -m 700 "$tmp" "$LEGACY_MANAGER"
  rm -f "$tmp"
  ok "Installer staged at $LEGACY_MANAGER"
}

discover_services(){
  systemctl list-unit-files --type=service --no-legend 'backhaul-iran*.service' 'backhaul-kharej*.service' 2>/dev/null |
    awk '$1 !~ /watchdog/ {print $1}' | sort -u
}

status_report(){
  local units=0 active=0 unit
  while IFS= read -r unit; do
    [[ -n "$unit" ]] || continue
    units=$((units+1))
    if systemctl is-active --quiet "$unit"; then
      active=$((active+1)); printf "  %-38s %bACTIVE%b\n" "$unit" "$C2" "$C0"
    else
      printf "  %-38s %bINACTIVE%b\n" "$unit" "$C3" "$C0"
    fi
  done < <(discover_services)
  (( units > 0 )) || warn "No Backhaul services were found."
  echo
  info "Services: $units | Active: $active"
}

safe_logs(){
  local unit
  mapfile -t units < <(discover_services)
  (("${#units[@]}" > 0)) || { warn "No Backhaul services found."; return; }
  printf '%s\n' "${units[@]}"
  read -r -p "Service name to inspect: " unit
  [[ " ${units[*]} " == *" $unit "* ]] || { warn "Unknown service."; return; }
  journalctl -u "$unit" -n 100 --no-pager -o short-iso
}

diagnostics(){
  banner
  info "Host and kernel"
  printf "Hostname: %s\nKernel:   %s\nUptime:   %s\n" "$(hostname)" "$(uname -r)" "$(uptime -p 2>/dev/null || true)"
  echo
  info "CPU / memory"
  command -v nproc >/dev/null && printf "CPU threads: %s\n" "$(nproc)"
  free -h 2>/dev/null || true
  echo
  info "TCP congestion control"
  sysctl net.ipv4.tcp_congestion_control net.ipv4.tcp_available_congestion_control 2>/dev/null || true
  echo
  info "Socket summary"
  ss -s 2>/dev/null || true
  echo
  info "Backhaul services"
  status_report
  echo
  info "Listening sockets (first 40)"
  ss -lntup 2>/dev/null | head -n 41 || true
  read -r -p "Press Enter to return..." _
}

network_check(){
  banner
  info "Testing DNS and HTTPS reachability"
  for host in github.com cloudflare.com; do
    if getent ahosts "$host" >/dev/null 2>&1; then
      ok "$host DNS resolves"
    else
      warn "$host DNS lookup failed"
    fi
    if curl -fsSI --connect-timeout 5 "https://$host" >/dev/null 2>&1; then
      ok "$host HTTPS reachable"
    else
      warn "$host HTTPS check failed (may be filtered)"
    fi
  done
  echo
  info "Route to Cloudflare anycast sample"
  if have ip; then ip route get 1.1.1.1 2>/dev/null || true; fi
  read -r -p "Press Enter to return..." _
}

install_flow(){
  banner
  [[ -x "$LEGACY_MANAGER" ]] || fetch_manager
  say "Choose role:"
  say "  1) Iran / Server"
  say "  2) Kharej / Client"
  read -r -p "Selection: " role
  case "$role" in
    1) exec bash "$LEGACY_MANAGER" install server ;;
    2) exec bash "$LEGACY_MANAGER" install client ;;
    *) warn "Invalid selection." ;;
  esac
}

update_engine(){
  banner
  [[ -x "$LEGACY_MANAGER" ]] || fetch_manager
  info "The engine update is handled by the upstream manager with checksum validation and backup."
  exec bash "$LEGACY_MANAGER"
}

main(){
  need_root
  for bin in curl systemctl ss; do have "$bin" || die "Missing required command: $bin"; done
  mkdir -p "$BASE"
  while true; do
    banner
    say "  1) Install / configure XWSMUX tunnel"
    say "  2) Live service status"
    say "  3) Network and host diagnostics"
    say "  4) View service logs"
    say "  5) Open engine manager (updates / tunnel management)"
    say "  0) Exit"
    echo
    read -r -p "Select [0-5]: " choice
    case "$choice" in
      1) install_flow ;;
      2) status_report; read -r -p "Press Enter..." _ ;;
      3) network_check ;;
      4) safe_logs; read -r -p "Press Enter..." _ ;;
      5) update_engine ;;
      0) exit 0 ;;
      *) warn "Invalid option."; sleep 1 ;;
    esac
  done
}

[[ "${BASH_SOURCE[0]}" == "$0" ]] && main "$@"
