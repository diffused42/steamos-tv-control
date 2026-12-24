#!/bin/sh
# Builds dist/SteamOS-TV-Control-x86_64.AppImage. Needs Python with the packages from
# requirements-build.txt, mksquashfs, curl, and the X11 libraries listed in ci.yml.
set -eu
cd "$(dirname "$0")/.."

runtime_url=https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
runtime_sum=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d
out=dist/SteamOS-TV-Control-x86_64.AppImage
work=build
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || echo 1700000000)}"

rm -rf "$work" dist
mkdir -p "$work" dist

curl -fsSL --retry 3 -o "$work/runtime" "$runtime_url"
echo "$runtime_sum  $work/runtime" | sha256sum -c -

python3 -m PyInstaller --noconfirm --clean --log-level WARN --onedir --name app \
    --paths src --add-data "$PWD/src/steamos_tv_control/assets:steamos_tv_control/assets" \
    --exclude-module tkinter --exclude-module PySide6.QtNetwork --exclude-module PySide6.QtQml \
    --distpath "$work/pyi" --workpath "$work/tmp" --specpath "$work" \
    packaging/entry.py

dir="$work/AppDir"
mkdir -p "$dir/usr"
mv "$work/pyi/app" "$dir/usr/app"
# Unused parts of Qt.
inner="$dir/usr/app/_internal/PySide6/Qt"
rm -rf "$inner/translations"
for name in eglfs linuxfb minimal minimalegl vkkhrdisplay vnc; do
    rm -f "$inner/plugins/platforms/libq$name.so"
done
rm -rf "$inner/plugins/platformthemes" "$inner/plugins/egldeviceintegrations"
# SteamOS has newer copies, and its graphics drivers need those rather than older ones.
rm -f "$dir"/usr/app/_internal/libstdc++.so.6 "$dir"/usr/app/_internal/libgcc_s.so.1
cp src/steamos_tv_control/assets/icon.svg "$dir/steamos-tv-control.svg"
ln -s steamos-tv-control.svg "$dir/.DirIcon"
cat >"$dir/steamos-tv-control.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=SteamOS TV Control
Comment=Turn the TV on and off with this PC
Exec=AppRun
Icon=steamos-tv-control
Categories=Settings;Utility;
D
cat >"$dir/AppRun" <<'D'
#!/bin/sh
here=$(dirname "$(readlink -f "$0")")
exec "$here/usr/app/app" "$@"
D
chmod +x "$dir/AppRun"
cp LICENSE "$dir/usr/LICENSE"
cp THIRD_PARTY.md "$dir/usr/THIRD_PARTY.md"

# An AppImage is the runtime followed by a squashfs image.
mksquashfs "$dir" "$work/image" -root-owned -noappend -quiet -no-progress -comp zstd \
    -Xcompression-level 19 -b 131072
cat "$work/runtime" "$work/image" >"$out"
chmod +x "$out"
(cd dist && sha256sum SteamOS-TV-Control-x86_64.AppImage >SHA256SUMS)
ls -l dist
