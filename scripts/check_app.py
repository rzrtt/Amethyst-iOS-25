#!/usr/bin/env python3
"""Looks for mistakes in a finished app that would only show up on a device.

  usage: check_app.py AngelAuraAmethyst.app
"""

import os
import re
import struct
import sys
import zipfile

LC_ID_DYLIB, LC_LOAD_DYLIB, LC_REEXPORT_DYLIB, LC_BUILD_VERSION = 0xd, 0xc, 0x8000001f, 0x32
LC_LOAD_WEAK_DYLIB, LC_RPATH, LC_DYLD_INFO_ONLY, LC_DYLD_EXPORTS_TRIE = 0x80000018, 0x8000001c, 0x80000022, 0x80000033
MH_WEAK_DEFINES, EXPORT_SYMBOL_FLAGS_WEAK_DEFINITION = 0x8000, 4
IOS = 2

errors = []


def error(message):
    errors.append(message)
    print('ERROR ' + message)


def read_macho(path):
    """Platform, install name, dependencies, search paths, exported symbols and those of them that dyld merges with the ones
    of other libraries, for an arm64 Mach-O file, None for others"""
    with open(path, 'rb') as file:
        data = file.read()
    if data[:4] == b'\xca\xfe\xba\xbe' and len(data) > 8 and struct.unpack('>I', data[4:8])[0] < 20:
        for i in range(struct.unpack('>I', data[4:8])[0]):
            cpu, _, offset, size, _ = struct.unpack('>5I', data[8 + 20 * i:28 + 20 * i])
            if cpu == 0x100000c:
                data = data[offset:offset + size]
                break
    if data[:4] != b'\xcf\xfa\xed\xfe':
        return None

    result = {'platform': None, 'id': None, 'dependencies': [], 'rpaths': [], 'exports': set(), 'merged': set()}
    position = 32
    for _ in range(struct.unpack('<I', data[16:20])[0]):
        command, size = struct.unpack('<2I', data[position:position + 8])
        if command == LC_BUILD_VERSION:
            result['platform'] = struct.unpack('<I', data[position + 8:position + 12])[0]
        elif command in (LC_ID_DYLIB, LC_LOAD_DYLIB, LC_REEXPORT_DYLIB, LC_LOAD_WEAK_DYLIB, LC_RPATH):
            start = position + struct.unpack('<I', data[position + 8:position + 12])[0]
            name = data[start:data.index(b'\0', start)].decode()
            if command == LC_ID_DYLIB:
                result['id'] = name
            elif command == LC_RPATH:
                result['rpaths'].append(name)
            else:
                result['dependencies'].append((name, command == LC_LOAD_WEAK_DYLIB))
        elif command in (LC_DYLD_INFO_ONLY, LC_DYLD_EXPORTS_TRIE):
            offset, length = struct.unpack('<2I', data[position + (40 if command == LC_DYLD_INFO_ONLY else 8):][:8])
            if length:
                exports = read_exports(data[offset:offset + length])
                result['exports'] = set(exports)
                if struct.unpack('<I', data[24:28])[0] & MH_WEAK_DEFINES:
                    result['merged'] = {name for name in exports if exports[name] & EXPORT_SYMBOL_FLAGS_WEAK_DEFINITION}
        position += size
    return result


def read_exports(trie):
    """Names and flags"""
    def number(position):
        value = shift = 0
        while True:
            byte = trie[position]
            value |= (byte & 127) << shift
            position, shift = position + 1, shift + 7
            if byte < 128:
                return value, position

    names, nodes = {}, [(0, '')]
    while nodes:
        position, prefix = nodes.pop()
        size, position = number(position)
        if size:
            names[prefix] = number(position)[0]
        position += size
        children, position = trie[position], position + 1
        for _ in range(children):
            end = trie.index(b'\0', position)
            label = trie[position:end].decode()
            offset, position = number(end + 1)
            nodes.append((offset, prefix + label))
    return names


def is_found(file, library, directory, app, executable):
    """Whether dyld finds @rpath/file, which a library in a directory needs"""
    places = []
    for owner, loader_path in ((library, directory), (executable, app)):
        for rpath in owner['rpaths']:
            if rpath.startswith('/usr/lib/'):  # part of the system, which does not have files for its libraries
                if file.startswith('libswift'):
                    return True
            elif not rpath.startswith('/'):
                places.append(rpath.replace('@loader_path', loader_path).replace('@executable_path', app))
    # Java loads these itself before it needs them
    if '/java_runtimes/' in directory.replace(os.sep, '/'):
        places += [f'{directory}/server', f'{directory}/jli']
    return any(os.path.exists(os.path.join(place, file)) for place in places)


def main(app):
    executable = read_macho(os.path.join(app, 'AngelAuraAmethyst'))
    install_names = {}
    merged = {}
    count = 0
    for directory, _, files in os.walk(app):
        for name in files:
            path = os.path.join(directory, name)
            relative = os.path.relpath(path, app)
            if os.path.islink(path):
                continue
            library = read_macho(path)
            if not library:
                continue
            count += 1

            if library['platform'] != IOS:
                error(f"{relative} is built for platform {library['platform']}")
            if relative.startswith('Frameworks') and library['id']:
                other = install_names.setdefault(library['id'], relative)
                if other != relative:
                    error(f"{relative} and {other} have the same install name {library['id']}")
                # Fine for the standard library, but others may have different versions of the same function
                shared = {merged.setdefault(name, relative) for name in library['merged'] if 'St3__1' not in name}
                for other in shared - {relative}:
                    error(f'{relative} and {other} would use the same C++ functions, those of the one that is loaded first')
            for dependency, weak in library['dependencies']:
                if re.match(r'/System/.*/Versions/', dependency) and '/IOKit.framework/' not in dependency:
                    error(f'{relative} needs {dependency}, which is a path of macOS')
                elif dependency.startswith('@rpath/') and not weak:
                    if not is_found(dependency[len('@rpath/'):], library, directory, app, executable):
                        error(f'{relative} needs {dependency}, which is missing')
    print(f'Checked {count} libraries')

    for path in ['libs/launcher.jar', 'libs/patchjna_agent.jar', 'libs_lwjgl33/lwjgl.jar', 'libs_lwjgl34/lwjgl.jar',
                 'libs_lwjgl34/lwjgl-sdl.jar', 'libs_lwjgl34/audio.jar', 'Frameworks/libaudio_capture.dylib',
                 'Frameworks/libSDL3-controllers.dylib',
                 'java_runtimes/java-25-openjdk/.amethyst-mirror-mapping']:
        if not os.path.exists(os.path.join(app, path)):
            error(f'{path} is missing')
    if os.path.exists(os.path.join(app, 'libs/lwjgl.jar')):
        error('libs/lwjgl.jar would hide the version of LWJGL that the game needs')

    sdl = read_macho(os.path.join(app, 'Frameworks/lwjgl34/libSDL3.dylib'))
    for name in ('SetHost', 'PushEvent', 'PrepareToLeave', 'SetActive'):
        if f'_AmethystSDL_{name}' not in sdl['exports']:
            error(f'libSDL3.dylib does not export AmethystSDL_{name}, which the launcher needs')
    # LWJGL looks up the functions of a class the first time the class is used
    with zipfile.ZipFile(os.path.join(app, 'libs_lwjgl34/lwjgl-sdl.jar')) as jar:
        for entry in jar.namelist():
            if entry.endswith('$Functions.class'):
                wanted = set(re.findall(rb'\x01\x00[\x05-\x7f](SDL_\w+)', jar.read(entry)))
                missing = sorted(name.decode() for name in wanted if '_' + name.decode() not in sdl['exports']
                                 and not name.endswith(b'registerApp') and not name.endswith(b'RegisterApp'))  # Windows
                if missing:
                    error(f"{entry} needs {', '.join(missing)}, which libSDL3.dylib does not have")

    if errors:
        sys.exit(f'{len(errors)} errors')
    print('No errors')


if __name__ == '__main__':
    main(sys.argv[1])
