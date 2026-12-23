#!/bin/bash
# DataPiler's update zip, made on Linux as .github/workflows/release.yml makes a release's, with EldenNet's reader in it
# (DP45): the committed source, DataPiler.exe, the toolchain's notices, the reader's package and the manifest.
#
#     tools/release.sh <EldenNet-Devkit-Library.zip> <empty or new folder for the result>
#
# It needs mingw-w64, zip and unzip, and a clean work tree. What it makes: <folder>/DataPiler-<version>.zip and its .sha256.
set -e
root=$(cd "$(dirname "$0")/.." && pwd); reader=$(realpath "$1"); mkdir -p "$2"; out=$(cd "$2" && pwd)
test -z "$(ls -A "$out")" || { echo "release.sh: $out is not empty" >&2; exit 2; }
test -z "$(git -C "$root" status --porcelain)" || { echo "release.sh: commit the work tree first" >&2; exit 2; }
version=$(tr -d '\r' < "$root/datapiler/__init__.py" | sed -n 's/^VERSION = "\([0-9][0-9.]*\)"$/\1/p'); app=DataPiler-$version
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT; mkdir -p "$work/build" "$work/unpacked"

# the exe, as BUILD.md says
cp "$root"/launcher-src/{launcher.cpp,app.rc,app.manifest,app.ico} "$work/build/"; cd "$work/build"
x86_64-w64-mingw32-windres app.rc -O coff -o app.res
x86_64-w64-mingw32-g++ -std=c++17 -O2 -municode -mwindows -static -s -Wl,--no-insert-timestamp launcher.cpp app.res \
  -o DataPiler.exe -lshell32 -lole32
file -b DataPiler.exe | grep -Eq '^PE32\+ executable .*\(GUI\).*x86-64'
strings -a -el DataPiler.exe | grep -qx "$version.0"

# the committed source, and in its folder what a release adds
cd "$work"
git -C "$root" archive --format=zip --prefix=DataPiler/ -o "$out/$app.zip" HEAD
(cd unpacked && unzip -q "$out/$app.zip"); app_dir=$work/unpacked/DataPiler
cp build/DataPiler.exe "$app_dir/"; notes=$app_dir/THIRD-PARTY-NOTICES.txt
printf '%s\n\n' "DataPiler.exe is linked statically with Debian's MinGW-w64 toolchain. These are the notices of the runtime parts inside it, copied from the toolchain that built it (NOTICE, section 4)." > "$notes"
for d in mingw-w64-common gcc-mingw-w64-base; do
  printf '==== %s/copyright ====\n\n' $d >> "$notes"; tr -d '\r' < /usr/share/doc/$d/copyright >> "$notes"; printf '\n\n' >> "$notes"
done
python3 -I "$root/tools/reader.py" "$reader" "$app_dir"
python3 -I "$root/tools/manifest.py" "$app_dir"
(cd unpacked && zip -X -q -r "$out/$app.zip" DataPiler/DataPiler.exe DataPiler/THIRD-PARTY-NOTICES.txt DataPiler/reader \
  DataPiler/manifest.sha256)

# what came out, checked as DataPiler's own Update checks it
rm -rf again && mkdir again && (cd again && unzip -q "$out/$app.zip" && cd DataPiler && sha256sum -c --strict --quiet manifest.sha256)
python3 -I "$root/update-helper.py" --check-zip "$out/$app.zip" --version "$version"
(cd "$out" && sha256sum "$app.zip" | tee "$app.zip.sha256")
