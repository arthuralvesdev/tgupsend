#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
binary=$(realpath -- "${1:?usage: bash package_linux_appimage.sh PYINSTALLER_BINARY OUTPUT_APPIMAGE}")
output=$(realpath -m -- "${2:?missing output AppImage}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

appdir=$work/tgupsend.AppDir
mkdir -p -- "$appdir/usr/bin" "$(dirname -- "$output")"
install -m 0755 -- "$binary" "$appdir/usr/bin/tgupsend"
install -m 0644 -- "$root/assets/icon.png" "$appdir/tgupsend.png"
sed 's/^Exec=.*/Exec=tgupsend/' "$root/tgupsend.desktop" > "$appdir/tgupsend.desktop"
cat > "$appdir/AppRun" <<'EOF'
#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
executable=$root/usr/bin/tgupsend
for arg do
    case "$arg" in
        -*) ;;
        *) exec "$executable" "$@" ;;
    esac
done
if [ -n "${APPIMAGE:-}" ]; then
    exec "$executable" "$@" "$(dirname -- "$APPIMAGE")/config.json"
fi
exec "$executable" "$@"
EOF
chmod 0755 -- "$appdir/AppRun"

# Verified release asset from github.com/AppImage/appimagetool (release 435944148).
tool=$work/appimagetool.AppImage
curl --fail --silent --show-error --location --retry 3 \
    -H 'Accept: application/octet-stream' \
    https://api.github.com/repos/AppImage/appimagetool/releases/assets/715388534 -o "$tool"
printf '%s  %s\n' e8c1169c4af66c3184d7ee110713d4be04befe671fa358e2c1591ee840553b03 "$tool" | sha256sum -c -
chmod 0755 -- "$tool"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$tool" --no-appstream "$appdir" "$output"
