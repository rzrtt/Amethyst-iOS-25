#!/usr/bin/env python3
"""Collects the libraries that Minecraft 26.3 and later needs, except for SDL (build_sdl3.sh).

  usage: fetch_lwjgl34.py OUTPUT_DIR

  OUTPUT_DIR/libs_lwjgl34/*.jar            Java part of LWJGL
  OUTPUT_DIR/Frameworks/lwjgl34/*.dylib    its native libraries, JNA and MoltenVK

LWJGL and JNA are the files that Mojang ships for Macs with Apple chips. They only use functions that iOS
has as well, so changing the paths of the system frameworks and the platform in the header (see payload in
the Makefile) is enough. OpenAL is the exception, the launcher has an own build of it.
"""

import hashlib
import io
import os
import re
import struct
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'depends', 'downloads')
MINECRAFT = 'https://libraries.minecraft.net/'
LWJGL = 'org/lwjgl/{0}/{1}/{0}-{1}'
VERSION = '3.4.3-mojang'
FREETYPE_VERSION = '3.4.3-mojang-2.15.0'

# Name, version, SHA-256 of the Java and of the native jar, native library
MODULES = [
    ('lwjgl', VERSION, '5ded9391e6116e10dc8fbd1b50ba91473a98fea026f50722d7b26cb592405814',
     '828e09fbab1e6c31c863ac4ab67a02811ccad902e469f3de8ae3cc023e82e46c', 'liblwjgl.dylib'),
    ('lwjgl-freetype', FREETYPE_VERSION, 'bc04687e8fd103456c45e4febd3f325b4d9703a01b3b6c642277a6f7287b1829',
     'b06e865989de732a2f4144b45536fb16e8e4874001fb42ef1ce7ed22c5f70f4c', 'libfreetype.dylib'),
    ('lwjgl-openal', VERSION, '7a64c91c3fa6922cc930cc204f54771d24f34135696ea64187ca42931a0b7eb1', None, None),
    ('lwjgl-opengl', VERSION, '7bfb60797eb58b01e00247d8ce342617368c1cbf116f61e2ec8a724a778491ad',
     'd90f3cebc27d906f9248d37adf914631863836bff154ea8a0b1deef4e7614d4b', 'liblwjgl_opengl.dylib'),
    ('lwjgl-sdl', VERSION, '270e155a6ea965c238c452c3441084274a6de79921c4072e9bc27c35a7a6fc58', None, None),
    ('lwjgl-shaderc', VERSION, '8066a8236308b058aa0bfb463fc0721ecbf1ebc3897962492936619f0c6788e9',
     'f7013c610d9c6861130d35c539c29e66f86086b26c18bde73fe6331356bf1d0f', 'libshaderc.dylib'),
    ('lwjgl-spvc', VERSION, '38bce461aa9f38b3f2143f94101fe305ccea05c66443f996edb0ea119255fda3',
     '4eb6070cf4bb3804601d98a8ab4b6281b32cc09bf7bd0ca3e3721383047a60b2', 'libspirv-cross.dylib'),
    ('lwjgl-stb', VERSION, '069a6658eefae96f1fd96aa13d1da4d89fc5c6c4bfee7916a9451f25a0596b74',
     '77da86bb4aa37d20bfdd65457b57d2f7668aa8103802772e905b2a2c74644e6f', 'liblwjgl_stb.dylib'),
    ('lwjgl-vma', VERSION, '4a6cdc34d1da2aa74d27f945cd3c3a4c85413fce7b13332c01c0fcbe9fc3f083',
     '596dde2fae5a37c64ccd2cdaa616e67b744ab4d7e23fbf86b27231daf7e01d1d', 'liblwjgl_vma.dylib'),
    ('lwjgl-vulkan', VERSION, '464ba94eac4419d7fbc39c43ad905058406b4b190c17e43ba497afd9045c5e69', None, None),
]
JNA = (MINECRAFT + 'net/java/dev/jna/jna/5.19.1-mojang/jna-5.19.1-mojang.jar',
       '2ce5fab1e6e4b45533c9894e50c6067274b1540e045b31174de546dbc5f4cd78')
MOLTENVK = ('https://github.com/KhronosGroup/MoltenVK/releases/download/v1.4.2/MoltenVK-ios.tar',
            'b5d947b1660e6e9fed40b9cd2387e160aaab9e80b775c0cef7e14059405178c1')
MH_WEAK_DEFINES, MH_BINDS_TO_WEAK, LC_DYLD_INFO_ONLY = 0x8000, 0x10000, 0x80000022


def download(url, sha256):
    path = os.path.join(CACHE, '-'.join(url.split('/')[-2:]))  # some names are the same for every version
    if not os.path.exists(path):
        print('[lwjgl34] Downloading ' + url)
        os.makedirs(CACHE, exist_ok=True)
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read()
        with open(path + '.part', 'wb') as file:
            file.write(data)
        os.replace(path + '.part', path)
    with open(path, 'rb') as file:
        data = file.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        os.remove(path)
        sys.exit(f'[lwjgl34] ERROR: {url} has the SHA-256 {digest}, expected {sha256}')
    return data


def copy_jar(data, path):
    """Leaves out the classes for Java 25 and later. They call native code through java.lang.foreign, for
    which the JVM would have to generate code. The ones below use JNI like all versions before. Also leaves
    out the checksums of the libraries, which are different after signing."""
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as target:
        for entry in source.infolist():
            version = re.match(r'META-INF/versions/(\d+)/', entry.filename)
            if not (entry.is_dir() or entry.filename.endswith('.sha1') or version and int(version.group(1)) >= 25):
                target.writestr(entry, source.read(entry))


def read_native(data, name):
    with zipfile.ZipFile(io.BytesIO(data)) as jar:
        matches = [entry for entry in jar.namelist() if entry.rsplit('/', 1)[-1] == name]
        if len(matches) != 1:
            sys.exit(f'[lwjgl34] ERROR: expected one {name}, found {matches}')
        return jar.read(matches[0])


def use_own_functions(data):
    """If several libraries contain the same inline function of C++, dyld makes all of them use the first one. The first
    one of glslang is in MobileGlues, which has an older version, and libshaderc crashes with that. Without the list of
    these functions every library uses its own, their addresses are in there as well."""
    flags, = struct.unpack_from('<I', data, 24)
    if data[:4] != b'\xcf\xfa\xed\xfe' or not flags & MH_WEAK_DEFINES:
        return data
    data = bytearray(data)
    struct.pack_into('<I', data, 24, flags & ~(MH_WEAK_DEFINES | MH_BINDS_TO_WEAK))
    position = 32
    for _ in range(struct.unpack_from('<I', data, 16)[0]):
        command, size = struct.unpack_from('<2I', data, position)
        if command == LC_DYLD_INFO_ONLY:
            struct.pack_into('<2I', data, position + 24, 0, 0)  # weak_bind_off, weak_bind_size
            return data
        position += size
    sys.exit('[lwjgl34] ERROR: the list of shared functions has an unknown format')


def write_native(data, path):
    with open(path, 'wb') as file:
        file.write(use_own_functions(data))
    os.chmod(path, 0o755)
    if sys.platform != 'darwin':
        print(f'[lwjgl34] WARNING: {path} still has the paths of macOS')
        return

    # Its own name first: dyld takes two libraries with the same one for the same library, and
    # libspirv-cross would collide with the one of MobileGlues.
    arguments = ['-id', '@rpath/lwjgl34/' + os.path.basename(path)]
    dependencies = subprocess.run(['otool', '-L', path], check=True, capture_output=True, text=True).stdout
    for dependency in re.findall(r'^\s+(\S+) \(', dependencies, re.MULTILINE):
        # IOKit is the only framework that has such a path on iOS, too
        framework = re.fullmatch(r'(/System/Library/Frameworks/(\w+)\.framework)/Versions/\w+/\2', dependency)
        if framework and framework.group(2) != 'IOKit':
            arguments += ['-change', dependency, f'{framework.group(1)}/{framework.group(2)}']
    subprocess.run(['install_name_tool', *arguments, path], check=True)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    jars = os.path.join(sys.argv[1], 'libs_lwjgl34')
    natives = os.path.join(sys.argv[1], 'Frameworks', 'lwjgl34')
    os.makedirs(jars, exist_ok=True)
    os.makedirs(natives, exist_ok=True)

    for name, version, java_sha256, native_sha256, library in MODULES:
        url = MINECRAFT + LWJGL.format(name, version)
        copy_jar(download(url + '.jar', java_sha256), os.path.join(jars, name + '.jar'))
        if library:
            data = download(url + '-natives-macos-arm64.jar', native_sha256)
            write_native(read_native(data, library), os.path.join(natives, library))

    # Tools that sign apps only look for .dylib
    data = download(*JNA)
    with zipfile.ZipFile(io.BytesIO(data)) as jar:
        write_native(jar.read('com/sun/jna/darwin-aarch64/libjnidispatch.jnilib'),
                     os.path.join(natives, 'libjnidispatch.dylib'))

    with tarfile.open(fileobj=io.BytesIO(download(*MOLTENVK))) as tar:
        member = 'MoltenVK/MoltenVK/dynamic/MoltenVK.xcframework/ios-arm64/MoltenVK.framework/MoltenVK'
        write_native(tar.extractfile(member).read(), os.path.join(natives, 'libMoltenVK.dylib'))
    print('[lwjgl34] Done')


if __name__ == '__main__':
    main()
