#!/usr/bin/env bash
# Builds SDL 3 with the video driver in Natives/sdl3, see the README there.
#
#   usage: build_sdl3.sh OUTPUT_DIR [ios|native]
#
# "native" builds for this machine instead, for tests/sdl3.

set -euo pipefail

VERSION=3.4.14
SHA256=30d4aa2b3037718142b32dffd4e72f917ebb6cc5227150e7bb9c45efb2153aeb
URL="https://github.com/libsdl-org/SDL/releases/download/release-$VERSION/SDL3-$VERSION.tar.gz"

SOURCE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$1"
OUTPUT_DIR="$(cd "$1" && pwd)"
TARGET="${2:-ios}"
DOWNLOADS="$SOURCE_DIR/depends/downloads"
ARCHIVE="$DOWNLOADS/SDL3-$VERSION.tar.gz"
WORK_DIR="$SOURCE_DIR/Natives/build/sdl3-$TARGET"

if [ ! -f "$ARCHIVE" ]; then
    mkdir -p "$DOWNLOADS"
    curl --fail --location --silent --show-error --retry 3 --output "$ARCHIVE.part" "$URL"
    mv "$ARCHIVE.part" "$ARCHIVE"
fi
if command -v sha256sum >/dev/null; then
    actual="$(sha256sum "$ARCHIVE" | cut -d ' ' -f 1)"
else
    actual="$(shasum -a 256 "$ARCHIVE" | cut -d ' ' -f 1)"
fi
if [ "$actual" != "$SHA256" ]; then
    echo "[sdl3] ERROR: $ARCHIVE has the SHA-256 $actual, expected $SHA256" >&2
    rm -f "$ARCHIVE"
    exit 1
fi

rm -rf "$WORK_DIR"
mkdir -p "$WORK_DIR/source"
tar -xzf "$ARCHIVE" -C "$WORK_DIR/source" --strip-components 1
patch -d "$WORK_DIR/source" -p1 < "$SOURCE_DIR/Natives/sdl3/sdl3.patch"
mkdir "$WORK_DIR/source/src/video/amethyst"
cp "$SOURCE_DIR"/Natives/sdl3/*.[ch] "$WORK_DIR/source/src/video/amethyst/"

# The game only needs windows, input and messages from SDL. Sound comes from OpenAL and controllers are
# up to the launcher.
options=(
    -DCMAKE_BUILD_TYPE=Release
    -DSDL_SHARED=ON -DSDL_STATIC=OFF -DSDL_TEST_LIBRARY=OFF -DSDL_INSTALL=OFF
    -DSDL_AUDIO=OFF -DSDL_JOYSTICK=OFF -DSDL_HAPTIC=OFF -DSDL_HIDAPI=OFF -DSDL_SENSOR=OFF
    -DSDL_POWER=OFF -DSDL_CAMERA=OFF -DSDL_RENDER=OFF -DSDL_GPU=OFF -DSDL_DIALOG=OFF -DSDL_TRAY=OFF
    -DSDL_OPENGLES=OFF -DSDL_METAL=OFF -DSDL_DUMMYVIDEO=OFF -DSDL_OFFSCREEN=OFF
)
if [ "$TARGET" = ios ]; then
    options+=(
        -DCMAKE_SYSTEM_NAME=iOS
        -DCMAKE_OSX_SYSROOT=iphoneos
        -DCMAKE_OSX_ARCHITECTURES=arm64
        -DCMAKE_OSX_DEPLOYMENT_TARGET=14.0
    )
else
    options+=(
        -DSDL_X11=OFF -DSDL_WAYLAND=OFF -DSDL_KMSDRM=OFF -DSDL_UNIX_CONSOLE_BUILD=ON
        -DSDL_DBUS=OFF -DSDL_IBUS=OFF -DSDL_LIBUDEV=OFF -DSDL_LIBURING=OFF
    )
fi

cmake -S "$WORK_DIR/source" -B "$WORK_DIR/build" "${options[@]}"
cmake --build "$WORK_DIR/build" --parallel

if [ "$TARGET" = ios ]; then
    cp -L "$WORK_DIR/build/libSDL3.dylib" "$OUTPUT_DIR/libSDL3.dylib"
    install_name_tool -id @rpath/lwjgl34/libSDL3.dylib "$OUTPUT_DIR/libSDL3.dylib"
else
    cp -L "$WORK_DIR"/build/libSDL3.so "$OUTPUT_DIR/libSDL3.so"
fi
echo "[sdl3] Built $OUTPUT_DIR"
