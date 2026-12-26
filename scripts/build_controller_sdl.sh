#!/usr/bin/env bash
# Builds a second SDL 3 that only reads controllers, for the mod Controlify. See Natives/sdl3/README.md.
#
#   usage: build_controller_sdl.sh OUTPUT_DIR [iphoneos|iphonesimulator]

set -euo pipefail

# Controlify 4.1.0 looks up every function of this very version when it starts, no release has all of them
COMMIT=fda4ece2775c80faf42e548c1631b4dd91b74469
SHA256=b5f862bcc2bb968eb6d92aeec33cb4fcc47ec0286c21fe92ce93e9ec09d52db2
URL="https://github.com/libsdl-org/SDL/archive/$COMMIT.tar.gz"

SOURCE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$1"
OUTPUT_DIR="$(cd "$1" && pwd)"
SDK="${2:-iphoneos}"
DOWNLOADS="$SOURCE_DIR/depends/downloads"
ARCHIVE="$DOWNLOADS/SDL-$COMMIT.tar.gz"
WORK_DIR="$SOURCE_DIR/Natives/build/sdl3-controllers-$SDK"

if [ ! -f "$ARCHIVE" ]; then
    mkdir -p "$DOWNLOADS"
    curl --fail --location --silent --show-error --retry 3 --output "$ARCHIVE.part" "$URL"
    mv "$ARCHIVE.part" "$ARCHIVE"
fi
actual="$(shasum -a 256 "$ARCHIVE" | cut -d ' ' -f 1)"
if [ "$actual" != "$SHA256" ]; then
    echo "[sdl3] ERROR: $ARCHIVE has the SHA-256 $actual, expected $SHA256" >&2
    rm -f "$ARCHIVE"
    exit 1
fi

rm -rf "$WORK_DIR"
mkdir -p "$WORK_DIR/source"
tar -xzf "$ARCHIVE" -C "$WORK_DIR/source" --strip-components 1
patch -d "$WORK_DIR/source" -p1 < "$SOURCE_DIR/Natives/sdl3/controllers.patch"

cmake -S "$WORK_DIR/source" -B "$WORK_DIR/build" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_SYSTEM_NAME=iOS -DCMAKE_OSX_SYSROOT="$SDK" -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_OSX_DEPLOYMENT_TARGET=14.0 \
    -DSDL_SHARED=ON -DSDL_STATIC=OFF -DSDL_TEST_LIBRARY=OFF -DSDL_INSTALL=OFF \
    -DSDL_JOYSTICK=ON -DSDL_VIRTUAL_JOYSTICK=ON \
    -DSDL_VIDEO=OFF -DSDL_AUDIO=OFF -DSDL_HAPTIC=OFF -DSDL_HIDAPI=OFF -DSDL_SENSOR=OFF -DSDL_POWER=OFF \
    -DSDL_CAMERA=OFF -DSDL_RENDER=OFF -DSDL_GPU=OFF -DSDL_DIALOG=OFF -DSDL_TRAY=OFF -DSDL_NOTIFICATION=OFF
cmake --build "$WORK_DIR/build" --parallel

cp -L "$WORK_DIR/build/libSDL3.dylib" "$OUTPUT_DIR/libSDL3-controllers.dylib"
install_name_tool -id @rpath/libSDL3-controllers.dylib "$OUTPUT_DIR/libSDL3-controllers.dylib"
echo "[sdl3] Built $OUTPUT_DIR/libSDL3-controllers.dylib"
