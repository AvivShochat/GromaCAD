#!/bin/sh
# GromaCAD installer for Linux and macOS (install.ps1 does the same on Windows). No admin rights needed.
#
#   From an unpacked package folder:  sh install.sh
#   Online, one line:                 curl -fsSL <url of this file> | sh
#   The newest develop build instead: curl -fsSL <url of this file> | GROMA_DEVELOP=1 sh
#
# Installs into ~/.local/share/gromacad (Linux) or ~/Library/Application Support/GromaCAD (macOS), adds a
# `gromacad` command in ~/.local/bin and, on Linux, an app-menu entry, then starts GromaCAD. After this,
# GromaCAD updates itself (engine/updater.py). An existing install keeps its documents, exports and settings.
#
# Environment: GROMA_REPO (default AvivShochat/GromaCAD, public), GROMA_TOKEN (only for a private
# release repo; saved for updates), GROMA_DEST (install folder), GROMA_NO_LAUNCH=1 (don't start it),
# GROMA_DEVELOP=1 (take the newest develop build, tag ...-dev.<n>, instead of the newest release).
set -eu

REPO=${GROMA_REPO:-AvivShochat/GromaCAD}
API=${GROMA_UPDATE_API:-https://api.github.com}
# online install (curl ... | sh) from the public releases; GROMA_ONLINE_INSTALL=0 turns it off
ONLINE=${GROMA_ONLINE_INSTALL:-1}
say() { printf '  %s\n' "$*"; }
die() { printf '  GromaCAD setup failed: %s\n' "$*" >&2; exit 1; }
printf '\nGromaCAD setup\n'

case "$(uname -s)" in
  Linux) os=linux
         DEST=${GROMA_DEST:-${XDG_DATA_HOME:-$HOME/.local/share}/gromacad}
         CFG=${XDG_CONFIG_HOME:-$HOME/.config}/gromacad ;;
  Darwin) os=macos                                                       # MAC: the macOS thread owns this
         DEST=${GROMA_DEST:-$HOME/Library/Application Support/GromaCAD}
         CFG="$HOME/Library/Application Support/GromaCAD" ;;
  *) die "this installer is for Linux and macOS; on Windows use install.ps1" ;;
esac
case "$(uname -m)" in
  x86_64|amd64) arch=x64 ;;
  arm64|aarch64) arch=arm64 ;;
  *) die "unsupported processor $(uname -m)" ;;
esac
PLAT=$os-$arch
TOKFILE="$CFG/update-token.txt"
[ -n "${GROMA_TOKEN:-}" ] && { mkdir -p "$CFG"; printf '%s\n' "$GROMA_TOKEN" > "$TOKFILE"; chmod 600 "$TOKFILE"; }

# ---- the package: this folder, or the newest release for this platform
here=
[ -f "$0" ] && here=$(cd "$(dirname "$0")" && pwd)      # not when piped into sh
src=
if [ -n "$here" ] && [ -f "$here/engine/server.py" ] && [ -d "$here/freecad" ]; then
  src=$here
else
  [ "$ONLINE" = 1 ] || die "online install isn't available yet. Download the GromaCAD package for $PLAT
  (GromaCAD-<version>-$PLAT.tar.gz), unpack it, and run: sh GromaCAD/install.sh"
  command -v curl >/dev/null 2>&1 || die "curl is needed to download GromaCAD"
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/groma-install.XXXXXX")
  trap 'rm -rf "$tmp"' EXIT
  auth=
  [ -s "$TOKFILE" ] && auth="Authorization: Bearer $(cat "$TOKFILE")"
  # newest first, pre-releases (experimental) included; drafts are skipped, and so are develop builds
  # (tag ...-dev.<n>); GROMA_DEVELOP=1 takes only those
  get_release() { curl -fsSL -H "Accept: application/vnd.github+json" ${auth:+-H "$auth"} "$API/repos/$REPO/releases?per_page=20" -o "$tmp/release.json"; }
  get_release || die "can't read the newest release of $REPO (no release yet, or no internet connection)"
  # the asset API url that comes just before the whole-package name for this platform, in the first release
  # that is not skipped (tag_name and draft come before a release's assets)
  url=$(tr ',{}' '\n\n\n' < "$tmp/release.json" | awk -v plat="-$PLAT.tar.gz\"" -v dev="${GROMA_DEVELOP:-0}" '
        /"tag_name": *"/ { skip = (($0 ~ /-dev(\.?[0-9]+)?"/) != (dev == "1")) }
        /"draft": *true/ { skip = 1 }
        skip { next }
        /"url": *"[^"]*\/releases\/assets\// { u = $0; sub(/.*"url": *"/, "", u); sub(/".*/, "", u) }
        /"name": *"GromaCAD-/ && index($0, plat) { print u; exit }')
  [ -n "$url" ] || die "the newest release has no GromaCAD package for $PLAT yet"
  say "Downloading the newest GromaCAD for $PLAT ..."
  # curl drops the key when GitHub redirects the download to its file storage
  curl -fL --progress-bar -H "Accept: application/octet-stream" ${auth:+-H "$auth"} "$url" -o "$tmp/pkg.tar.gz" ||
    die "download failed"
  tar -xzf "$tmp/pkg.tar.gz" -C "$tmp"
  src="$tmp/GromaCAD"
  [ -f "$src/engine/server.py" ] || die "the package is incomplete"
fi

# ---- copy: program folders and the FreeCAD runtime are replaced, user data folders stay
mkdir -p "$DEST"
if [ "$(cd "$src" && pwd)" != "$(cd "$DEST" && pwd)" ]; then
  say "Installing into $DEST ..."
  for d in engine ui plugins mcp scripts docs licenses freecad; do
    if [ -d "$src/$d" ]; then
      rm -rf "$DEST/$d.new"
      cp -R "$src/$d" "$DEST/$d.new"
      rm -rf "$DEST/$d"
      mv "$DEST/$d.new" "$DEST/$d"
    fi
  done
  for f in "$src"/*; do
    [ -f "$f" ] && cp "$f" "$DEST/"
  done
fi
for d in documents exports; do mkdir -p "$DEST/$d"; done
chmod +x "$DEST/scripts/gromacad" 2>/dev/null || true

# ---- command and app-menu entry
mkdir -p "$HOME/.local/bin"
ln -sf "$DEST/scripts/gromacad" "$HOME/.local/bin/gromacad"
if [ "$os" = linux ]; then
  apps=${XDG_DATA_HOME:-$HOME/.local/share}/applications
  mkdir -p "$apps"
  cat > "$apps/gromacad.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=GromaCAD
Comment=Parametric CAD with simulation and an AI interface
Exec="$DEST/scripts/gromacad" %f
Icon=$DEST/ui/groma.png
Terminal=false
Categories=Graphics;Engineering;3DGraphics;
MimeType=application/vnd.gromacad.project+zip;
StartupWMClass=GromaCAD
EOF
  # server mode: runs in a terminal that shows the address and access code for other computers
  cat > "$apps/gromacad-server.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=GromaCAD Server
Comment=Let other computers on your network use GromaCAD from a browser
Exec="$DEST/scripts/gromacad" --server
Icon=$DEST/ui/groma.png
Terminal=true
Categories=Graphics;Engineering;3DGraphics;
EOF
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$apps" >/dev/null 2>&1 || true
  # double-clicking a .groma file opens GromaCAD: mime type, file icon, default app (engine/fileassoc.py)
  for py in "$DEST/freecad/bin/python3" "$DEST/freecad/bin/python" python3; do
    if [ -x "$py" ] || command -v "$py" >/dev/null 2>&1; then
      GROMA_ROOT="$DEST" "$py" "$DEST/engine/fileassoc.py" ensure --root "$DEST" >/dev/null 2>&1 && break
    fi
  done
fi
if [ "$os" = macos ]; then
  # MAC: ~/Applications/GromaCAD.app, a small wrapper that starts the installed launcher (Dock, Launchpad, Spotlight)
  APP="$HOME/Applications/GromaCAD.app"
  mkdir -p "$HOME/Applications"
  rm -rf "$APP.new"
  mkdir -p "$APP.new/Contents/MacOS" "$APP.new/Contents/Resources"
  cat > "$APP.new/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>GromaCAD</string>
  <key>CFBundleDisplayName</key><string>GromaCAD</string>
  <key>CFBundleIdentifier</key><string>app.gromacad.GromaCAD</string>
  <key>CFBundleExecutable</key><string>GromaCAD</string>
  <key>CFBundleIconFile</key><string>groma</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
EOF
  cat > "$APP.new/Contents/MacOS/GromaCAD" <<EOF
#!/bin/sh
exec "$DEST/scripts/gromacad" "\$@"
EOF
  chmod +x "$APP.new/Contents/MacOS/GromaCAD"
  [ -f "$DEST/ui/groma.icns" ] && cp "$DEST/ui/groma.icns" "$APP.new/Contents/Resources/groma.icns"
  rm -rf "$APP"
  mv "$APP.new" "$APP"
  # downloaded files may carry the quarantine mark that makes macOS refuse to start them
  xattr -dr com.apple.quarantine "$DEST" "$APP" 2>/dev/null || true
  touch "$APP"
  say "Added GromaCAD to ~/Applications (open it from Launchpad or Spotlight)"
fi

build=$(sed -n 's/.*"build": *"\([^"]*\)".*/\1/p' "$DEST/version.json" 2>/dev/null | head -n 1)
say "Installed GromaCAD ${build:-} in $DEST"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) say "(add ~/.local/bin to your PATH to start it with the gromacad command)" ;; esac
if [ "${GROMA_NO_LAUNCH:-}" != 1 ]; then
  say "Starting GromaCAD ..."
  "$DEST/scripts/gromacad" || true
fi
printf '\n'
