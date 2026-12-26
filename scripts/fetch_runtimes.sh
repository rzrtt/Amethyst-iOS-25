#!/usr/bin/env bash
# Installs the Java runtimes into OUTPUT_DIR/java_runtimes.
#
#   usage: fetch_runtimes.sh OUTPUT_DIR
#
# The addresses that the runtimes used to come from are gone. Release 2.1.3 contains all four of them, with
# the patches of scripts/patch_jre*.py already applied, so take them out of there.

set -euo pipefail

SHA256=2c0d01d117b2dc8caa96fef7843429d5c331f4a90be33a9049dada17fe13ab65
URL=https://github.com/catsruledogs/Amethyst-iOS-25/releases/download/2.1.3/AngelAuraAmethyst-2.1.3.ipa

SOURCE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DOWNLOADS="$SOURCE_DIR/depends/downloads"
ARCHIVE="$DOWNLOADS/AngelAuraAmethyst-2.1.3.ipa"
mkdir -p "$DOWNLOADS" "$1"
OUTPUT_DIR="$(cd "$1" && pwd)"

if [ ! -f "$ARCHIVE" ]; then
    curl --fail --location --silent --show-error --retry 3 --output "$ARCHIVE.part" "$URL"
    mv "$ARCHIVE.part" "$ARCHIVE"
fi
actual="$(shasum -a 256 "$ARCHIVE" | cut -d ' ' -f 1)"
if [ "$actual" != "$SHA256" ]; then
    echo "[jre] ERROR: $ARCHIVE has the SHA-256 $actual, expected $SHA256" >&2
    rm -f "$ARCHIVE"
    exit 1
fi

work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT
unzip -q "$ARCHIVE" 'Payload/AngelAuraAmethyst.app/java_runtimes/*' -d "$work_dir"
for version in 8 17 21 25; do
    runtime="$work_dir/Payload/AngelAuraAmethyst.app/java_runtimes/java-$version-openjdk"
    if [ ! -f "$runtime/lib/libjava.dylib" ]; then
        echo "[jre] ERROR: Java $version is incomplete" >&2
        exit 1
    fi
done
rm -rf "$OUTPUT_DIR/java_runtimes"
mv "$work_dir/Payload/AngelAuraAmethyst.app/java_runtimes" "$OUTPUT_DIR/java_runtimes"
echo "[jre] Installed Java 8, 17, 21 and 25"
