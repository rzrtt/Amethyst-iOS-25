#!/usr/bin/env bash
# Builds the IPA on the Mac of a build service.

set -euo pipefail
cd "$(dirname "$0")/.."

export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_UPGRADE=1 HOMEBREW_NO_INSTALL_CLEANUP=1
for tool in gmake:make wget:wget ldid:ldid; do
    command -v "${tool%:*}" >/dev/null || brew install "${tool#*:}"
done

# The launcher uses classes that only exist in Java 8
if [[ "$("${JAVA_HOME:-/usr}/bin/javac" -version 2>&1)" != *' 1.8.'* ]]; then
    jdk=zulu8.98.0.201-ca-jdk8.0.514-macosx_aarch64
    mkdir -p depends/downloads
    [ -f "depends/downloads/$jdk.tar.gz" ] ||
        curl --fail --location --silent --show-error --output "depends/downloads/$jdk.tar.gz" "https://cdn.azul.com/zulu/bin/$jdk.tar.gz"
    echo "792935f732653f5c4fd4cdc68e3ade65cb1fa1fda6b6769fc5dd8098b330b298  depends/downloads/$jdk.tar.gz" | shasum -a 256 -c
    tar -xzf "depends/downloads/$jdk.tar.gz" -C depends
    export JAVA_HOME="$PWD/depends/$jdk/Contents/Home"
fi

export SDKPATH="$(xcrun --sdk iphoneos --show-sdk-path)" BOOTJDK="$JAVA_HOME/bin"
export CFLAGS=-Wno-error=implicit-function-declaration CXXFLAGS=-Wno-error=implicit-function-declaration
version="$(plutil -extract CFBundleShortVersionString raw Natives/Info.plist)"
xcodebuild -version

# vtool warns about the signature of every single library, ldid renews it right after
gmake -j"$(sysctl -n hw.ncpu)" dsym package PLATFORM=2 VERSION="$version" 2> >(grep -v 'code signature will be invalid' >&2)
python3 scripts/check_app.py artifacts/Payload/AngelAuraAmethyst.app
