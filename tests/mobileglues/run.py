#!/usr/bin/env python3
"""Compares what Minecraft draws with MobileGlues to what it draws with the OpenGL of Mesa, on Linux.

  usage: run.py WORK_DIR ANGLE_DIR libmobileglues.so...

The first round uses Mesa, creates a world and puts the player into the air above it. After that, every library from
CMakeLists.txt gets to draw the same view, on an ANGLE that offers as little as the one on an iPad. ANGLE_DIR contains
libEGL.so and libGLESv2.so for this machine, for example from the archive of Electron.

Needs Java 25 in PATH, a C compiler, Mesa and the EGL and OpenGL ES headers. MINECRAFT_VERSION, FABRIC_LOADER
and MODS (links) select what to play. With SHADERPACK, a link as well, the same follows with this shader pack for
Iris. Logs and pictures end up in WORK_DIR/rounds.
"""

import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.parse
import zipfile
import zlib

HERE = os.path.abspath(os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from minecraft import Game, add_fabric, arguments, download, fetch  # noqa: E402

# GLFW
KEY_T, KEY_ENTER, KEY_F1 = 84, 257, 290
WIDTH, HEIGHT = 1280, 720
WORLD = 'New World'

# From the log of an iPad Pro with an M2
MOBILEGLUES_CONFIG = {
    'enableANGLE': 0, 'enableNoError': 0, 'enableExtGL43': 1, 'enableExtTimerQuery': 1, 'enableExtComputeShader': 0,
    'enableExtDirectStateAccess': 0, 'maxGlslCacheSize': 32, 'multidrawMode': 0, 'angleDepthClearFixMode': 0,
    'customGLVersion': 46, 'fsr1Setting': 0
}

SCENE = [
    '/gamerule advance_time false', '/gamerule advance_weather false', '/gamerule spawn_mobs false',
    '/time set noon', '/weather clear', '/kill @e[type=!player]', '/gamemode spectator',
    '/execute positioned over motion_blocking run tp @s ~ ~20 ~ 0 25'
]


def compile_library(source, output, *options):
    subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wno-unused-parameter', '-o', output, f'{HERE}/{source}',
                    '-Wl,--no-as-needed', *options, '-ldl', '-lpthread'], check=True)


def prepare(work, angle):
    """Returns the class path and the version file"""
    version, classpath = download(work, 'linux')
    version['jvm'] = []
    if os.environ.get('FABRIC_LOADER'):
        profile, libraries = add_fabric(work, os.environ['FABRIC_LOADER'])
        version['mainClass'], version['jvm'] = profile['mainClass'], profile['arguments']['jvm']
        classpath += libraries

    native = f'{work}/native'
    shutil.rmtree(native, ignore_errors=True)
    os.makedirs(f'{native}/gles')
    jar = next(path for path in classpath if re.search(r'/lwjgl-glfw-[^/]*-natives-linux\.jar$', path))
    with zipfile.ZipFile(jar) as archive, open(f'{native}/libglfw.so.3', 'wb') as file:
        file.write(archive.read('linux/x64/org/lwjgl/glfw/libglfw.so'))
    compile_library('window.c', f'{native}/libwindow.so', f'-L{native}', '-l:libglfw.so.3', f'-Wl,-rpath,{native}')

    # MobileGlues looks for libEGL.so and has to find gles.c, so the one of ANGLE gets another name
    shutil.copytree(angle, f'{native}/angle')
    with open(f'{native}/angle/libEGL.so', 'rb') as file:
        library = file.read()
    assert library.count(b'\0libEGL.so\0') == 1
    with open(f'{native}/angle/libAGL.so', 'wb') as file:
        file.write(library.replace(b'\0libEGL.so\0', b'\0libAGL.so\0'))
    compile_library('gles.c', f'{native}/gles/libEGL.so', f'-L{native}/angle', '-l:libAGL.so', '-l:libGLESv2.so',
                    f'-Wl,-rpath,{native}/angle')
    os.symlink('libEGL.so', f'{native}/gles/libGLESv3.so')
    return classpath, version


class Round(Game):
    def __init__(self, work, classpath, version, library=None, world=None, shaderpack=None):
        self.name = os.path.basename(os.path.dirname(library)) if library else 'mesa'
        if shaderpack:
            self.name += '-shaders'
        super().__init__(f'{work}/rounds/{self.name}', ['renderDistance:6', 'simulationDistance:5', 'maxFps:60'])
        native = f'{work}/native'
        environment = {'GLFW_LIBRARY': f'{native}/libglfw.so.3', 'INPUT_PIPE': self.pipe_path, 'EGL_LIBRARY': 'libEGL.so.1'}
        command = ['java', '-Xmx2500M', '--enable-native-access=ALL-UNNAMED', '--sun-misc-unsafe-memory-access=allow',
                   f'-Dorg.lwjgl.glfw.libname={native}/libwindow.so', *version['jvm']]
        if library:
            command.append(f'-Dorg.lwjgl.opengl.libname={library}')
            environment.update(MOBILEGLUES=library, EGL_LIBRARY=f'{native}/gles/libEGL.so',
                               LD_LIBRARY_PATH=f'{native}/gles', MG_DIR_PATH=f'{self.directory}/MG',
                               ANGLE_FEATURE_OVERRIDES_DISABLED='provokingVertex')
            os.mkdir(f'{self.directory}/MG')
            with open(f'{self.directory}/MG/config.json', 'w') as file:
                json.dump(MOBILEGLUES_CONFIG, file)
        command += ['-cp', ':'.join(classpath), version['mainClass'], *arguments(work, version, self.directory),
                    '--width', str(WIDTH), '--height', str(HEIGHT)]
        if shaderpack:
            name = urllib.parse.unquote(shaderpack.rsplit('/', 1)[-1])
            fetch(shaderpack, f'{self.directory}/shaderpacks/{name}')
            os.makedirs(f'{self.directory}/config', exist_ok=True)
            with open(f'{self.directory}/config/iris.properties', 'w') as file:
                file.write(f'enableShaders=true\nshaderPack={name}\n')
        if world:
            shutil.copytree(world, f'{self.directory}/saves/{WORLD}')
            command += ['--quickPlaySingleplayer', WORLD]
        print(f'--- {self.name}', flush=True)
        self.start(command, environment)

    def picture(self, name):
        """Saves what is on the screen and returns its RGB values"""
        path = f'{self.directory}/{name}'
        self.send(f'shot {path}.ppm')
        self.wait(r'\[window\] shot .*', 60)
        with open(f'{path}.ppm', 'rb') as file:
            width, height = map(int, file.readline().split()[1:3])
            pixels = file.read()
        os.remove(f'{path}.ppm')
        rows = b''.join(b'\0' + pixels[y * width * 3:(y + 1) * width * 3] for y in range(height))
        with open(f'{path}.png', 'wb') as file:
            file.write(b'\x89PNG\r\n\x1a\n')
            for kind, data in ((b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)),
                               (b'IDAT', zlib.compress(rows, 6)), (b'IEND', b'')):
                file.write(struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data)))
        return pixels

    def create_world(self):
        self.wait(r'Created: \d+x\d+x\d+ minecraft:textures/atlas/blocks', 240)
        time.sleep(8)
        self.picture('1-title')
        # Without worlds, Singleplayer leads straight to the screen that creates one
        self.click(640, 296)
        time.sleep(5)
        self.click(640, 324)
        time.sleep(1)
        self.picture('2-create-world')
        self.click(482, 687)
        self.wait(r'Tester joined the game', 240)
        time.sleep(10)
        for command in SCENE:
            self.press(KEY_T)
            time.sleep(1)
            self.send(f'text {command}')
            self.press(KEY_ENTER)
            time.sleep(0.5)
        self.picture('3-commands')

    def view(self, seconds=15):
        """The world without the interface, after all chunks had some time to load"""
        self.press(KEY_F1)
        time.sleep(seconds)
        self.send('frames')  # starts counting
        time.sleep(10)
        self.send('frames')
        for _ in range(2):
            self.wait(r'[\d.]+ frames per second', 30)
        return self.picture('4-world')

    def save(self):
        """Ends the game as well, but Mesa hangs when the process exits"""
        self.send('close')
        self.wait(r'All dimensions are saved', 90)
        time.sleep(3)
        self.process.kill()

    def errors(self):
        """Except GL_INVALID_ENUM, the game tries a few things that OpenGL ES does not have"""
        with open(self.log_path, errors='replace') as log:
            return re.findall(r'^\[ANGLE\] error (?!0x500).*|.*Failed to create shader rendering pipeline.*', log.read(), re.MULTILINE)


def tiles(pixels, size=20):
    """The average colour of every square"""
    colours = []
    for top in range(0, HEIGHT, size):
        for left in range(0, WIDTH, size):
            rows = [pixels[(y * WIDTH + left) * 3:(y * WIDTH + left + size) * 3] for y in range(top, top + size)]
            colours.append([sum(sum(row[channel::3]) for row in rows) / size ** 2 for channel in range(3)])
    return colours


def difference(first, second):
    """The share of the squares that look different"""
    pairs = list(zip(tiles(first), tiles(second)))
    return sum(max(abs(a - b) for a, b in zip(*pair)) > 30 for pair in pairs) / len(pairs)


def main():
    work, angle, *libraries = [os.path.abspath(path) for path in sys.argv[1:]]
    classpath, version = prepare(work, angle)
    good = True
    game = Round(work, classpath, version)
    try:
        game.create_world()
        expected = game.view()
        game.save()
        world = f'{work}/rounds/mesa/saves/{WORLD}'
        # Without clouds the difference is about 0.02. Shader packs draw noise, which is another one in each frame
        views = [(None, 15, 0.01)]
        if os.environ.get('SHADERPACK'):
            views.append((os.environ['SHADERPACK'], 60, 0.1))
        for shaderpack, seconds, limit in views:
            if shaderpack:
                game = Round(work, classpath, version, None, world, shaderpack)
                game.wait(r'Tester joined the game', 240)
                expected = game.view(seconds)
                game.process.kill()
            for library in libraries:
                game = Round(work, classpath, version, library, world, shaderpack)
                game.wait(r'Tester joined the game', 240)
                share = difference(expected, game.view(seconds))
                game.process.kill()
                errors = game.errors()
                print(f'{share:.1%} of the picture differ', *errors, sep='\n', flush=True)
                good &= share < limit and not errors
    except AssertionError as error:
        print(f'FAILED: {error}')
        game.print_log()
        good = False
    finally:
        game.process.kill()
    print('All good' if good else 'FAILED')
    sys.exit(not good)


if __name__ == '__main__':
    main()
