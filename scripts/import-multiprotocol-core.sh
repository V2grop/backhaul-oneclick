#!/usr/bin/env bash
set -Eeuo pipefail

die(){ printf '[ERROR] %s\n' "$*" >&2; exit 1; }
[[ $# -eq 1 ]] || die "Usage: $0 /path/to/backhaul-multiprotocol-preview.zip"
archive="$1"
[[ -f "$archive" ]] || die "Archive not found: $archive"
command -v unzip >/dev/null 2>&1 || die "Install unzip first."
command -v tar >/dev/null 2>&1 || die "tar is required."
root="$(git rev-parse --show-toplevel 2>/dev/null)" || die "Run this from inside a cloned Git repository."
target="$root/multiprotocol-core"
[[ ! -e "$target" ]] || die "$target already exists; refusing to overwrite it."
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
unzip -q "$archive" -d "$tmp" || die "Could not extract ZIP."
mapfile -t roots < <(find "$tmp" -mindepth 1 -maxdepth 1 -type d)
[[ ${#roots[@]} -eq 1 ]] || die "Expected exactly one source directory in archive."
src="${roots[0]}"
[[ -f "$src/go.mod" && -f "$src/vendor/modules.txt" ]] || die "Go module or vendored dependencies are missing."
for path in cmd/backhaul/main.go internal/config/config.go internal/core/core.go internal/transport/transport.go internal/ipx internal/tun internal/wire; do
  [[ -e "$src/$path" ]] || die "Required protocol source is missing: $path"
done
grep -q 'XWSMUX / XTCPMUX optimization preview' "$src/README.md" || die "This is not the optimized preview archive."
mkdir -p "$root"
mv "$src" "$target"
printf '[OK] Imported complete multi-protocol source to %s\n' "$target"
printf 'Review docs/xwsmux-xtcpmux-optimization.md before building.\n'
