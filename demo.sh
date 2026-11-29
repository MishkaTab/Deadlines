#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -c 'import sys; sys.exit("Python 3.11 or later is required") if sys.version_info < (3,11) else None'
if ! command -v npm >/dev/null || ! node -e 'const [major,minor] = process.versions.node.split(".").map(Number); process.exit(major > 22 || major === 22 && minor >= 13 ? 0 : 1)' 2>/dev/null; then
  # Keep a verified Node distribution inside this checkout on hosts without npm.
  node_version=v22.17.1
  case "$(uname -s)" in Darwin) platform=darwin ;; Linux) platform=linux ;; *) echo "Install Node.js 22.13+ with npm"; exit 1 ;; esac
  case "$(uname -m)" in arm64|aarch64) arch=arm64 ;; x86_64) arch=x64 ;; *) echo "Install Node.js 22.13+ with npm"; exit 1 ;; esac
  node_dir=".runtime/node-$node_version-$platform-$arch"
  archive="node-$node_version-$platform-$arch.tar.gz"
  if [[ ! -x "$node_dir/bin/npm" ]]; then
    mkdir -p .runtime
    temp_dir=$(mktemp -d .runtime/node-install.XXXXXX)
    trap 'rm -rf "$temp_dir"' EXIT
    curl -fsSL --retry 3 "https://nodejs.org/dist/$node_version/$archive" -o "$temp_dir/$archive"
    curl -fsSL --retry 3 "https://nodejs.org/dist/$node_version/SHASUMS256.txt" -o "$temp_dir/sums"
    python3 - "$temp_dir" "$archive" <<'PY'
import hashlib, pathlib, sys
directory, name = pathlib.Path(sys.argv[1]), sys.argv[2]
expected = dict(line.split()[::-1] for line in (directory / "sums").read_text().splitlines())
with (directory / name).open("rb") as archive:
    if hashlib.file_digest(archive, "sha256").hexdigest() != expected[name]:
        raise SystemExit("Node archive checksum mismatch")
PY
    mkdir "$temp_dir/node"
    tar -xzf "$temp_dir/$archive" --strip-components=1 -C "$temp_dir/node"
    mv "$temp_dir/node" "$node_dir"
    rm -rf "$temp_dir"
    trap - EXIT
  fi
  export PATH="$PWD/$node_dir/bin:$PATH"
fi
python3 -m venv .venv
.venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt
npm ci --no-fund --no-audit
npm run build
exec node scripts/demo.mjs
