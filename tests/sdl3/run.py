#!/usr/bin/env python3
"""Plays a few seconds of the real Minecraft on Linux, with libSDL3 from scripts/build_sdl3.sh and the same
Java libraries, agent and JVM options that the app uses. host.c takes the place of the launcher.

  usage: run.py vulkan|opengl WORK_DIR

Needs Java 25 in PATH, a C compiler, Mesa with llvmpipe and lavapipe, and the EGL and Vulkan headers. Logs and
screenshots end up in WORK_DIR/<graphics>. The game runs offline with a made-up player name.
"""

import concurrent.futures
import glob
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.request
import zipfile

VERSION = '26.4.1'
MANIFEST = 'https://piston-meta.mojang.com/mc/game/version_manifest_v2.json'
ASSETS = 'https://resources.download.minecraft.net/'
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))

# SDL_scancode.h
KEY_W, KEY_A, KEY_C, KEY_T, KEY_V, KEY_ENTER, KEY_ESCAPE, KEY_F2, KEY_CONTROL = 26, 4, 6, 23, 25, 40, 41, 59, 224


def fetch(url, path, sha1=None):
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(url, timeout=60) as response:
                    data = response.read()
                break
            except OSError:
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)
        if sha1 and hashlib.sha1(data).hexdigest() != sha1:
            raise ValueError(f'{url} is damaged')
        with open(path, 'wb') as file:
            file.write(data)
    return path


def allowed_on_linux(library):
    rules = library.get('rules')
    return not rules or any(rule['action'] == 'allow' and rule.get('os', {}).get('name', 'linux') == 'linux' for rule in rules)


def prepare(work):
    """Returns the class path and the version file"""
    with open(fetch(MANIFEST, f'{work}/manifest.json')) as file:
        entry = next(version for version in json.load(file)['versions'] if version['id'] == VERSION)
    with open(fetch(entry['url'], f'{work}/{VERSION}.json', entry['sha1'])) as file:
        version = json.load(file)

    downloads = [(version['downloads']['client'], f'{work}/client.jar')]
    for library in filter(allowed_on_linux, version['libraries']):
        name, artifact = library['name'], library['downloads']['artifact']
        # The Java part of LWJGL comes from fetch_lwjgl34.py and SDL from build_sdl3.sh
        if name.startswith('org.lwjgl:') and (not name.endswith(':natives-linux') or 'lwjgl-sdl' in name):
            continue
        if name.startswith('com.mojang:text2speech:'):
            continue
        downloads.append((artifact, f"{work}/libraries/{artifact['path']}"))
    classpath = [path for _, path in downloads]

    index = version['assetIndex']
    with open(fetch(index['url'], f"{work}/assets/indexes/{index['id']}.json", index['sha1'])) as file:
        objects = json.load(file)['objects']
    for name, item in objects.items():
        if '/sounds/' not in name or name.endswith('sounds.json'):
            path = f"{item['hash'][:2]}/{item['hash']}"
            downloads.append(({'url': ASSETS + path, 'sha1': item['hash']}, f'{work}/assets/objects/{path}'))
    with concurrent.futures.ThreadPoolExecutor(32) as pool:
        list(pool.map(lambda item: fetch(item[0]['url'], item[1], item[0].get('sha1')), downloads))

    # What the app contains
    subprocess.run([sys.executable, f'{ROOT}/scripts/fetch_lwjgl34.py', f'{work}/lwjgl34'], check=True, stdout=subprocess.DEVNULL)
    classpath += glob.glob(f'{work}/lwjgl34/libs_lwjgl34/*.jar')

    classes = f'{work}/classes'
    shutil.rmtree(classes, ignore_errors=True)
    subprocess.run(['javac', '-nowarn', '--release', '8', '-d', f'{classes}/narrator',
                    *glob.glob(f'{ROOT}/JavaApp/src/launcher/com/mojang/text2speech/*.java')], check=True, stderr=subprocess.DEVNULL)
    classpath.append(f'{classes}/narrator')
    subprocess.run(['javac', '-nowarn', '--release', '8', '-d', f'{classes}/agent',
                    f'{ROOT}/JavaApp/src/patchjna_agent/com/sun/jna/Platform.java',
                    f'{ROOT}/JavaApp/src/patchjna_agent/net/kdt/patchjna/PatchJNAAgent.java'], check=True, stderr=subprocess.DEVNULL)
    os.rename(f'{classes}/agent/com/sun/jna/Platform.class', f'{classes}/agent/com/sun/jna/Platform.class.patch')
    subprocess.run(['jar', '-cfm', f'{work}/agent.jar', f'{ROOT}/JavaApp/src/patchjna_agent.txt', '-C', f'{classes}/agent', '.'], check=True)

    jna = next(path for path in classpath if re.search(r'/jna-\d[^/]*\.jar$', path))
    with zipfile.ZipFile(jna) as jar, open(f'{work}/native/libjnidispatch.so', 'wb') as file:
        file.write(jar.read('com/sun/jna/linux-x86-64/libjnidispatch.so'))
    subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wno-unused-parameter', '-o', f'{work}/native/libhost.so',
                    f'{ROOT}/tests/sdl3/host.c', '-lEGL', '-ldl', '-lpthread'], check=True)
    return classpath, version


class Game:
    def __init__(self, work, graphics):
        classpath, version = prepare(work)
        self.directory = f'{work}/{graphics}'
        shutil.rmtree(self.directory, ignore_errors=True)
        os.makedirs(self.directory)
        with open(f'{self.directory}/options.txt', 'w') as file:
            file.write('\n'.join(['onboardAccessibility:false', 'guiScale:2', 'renderDistance:2', 'simulationDistance:5',
                                  'maxFps:30', 'tutorialStep:none', 'pauseOnLostFocus:false', 'soundCategory_master:0.0']))
        pipe = f'{self.directory}/pipe'
        os.mkfifo(pipe)
        self.log_path = f'{self.directory}/game.log'
        self.position = 0
        # The options of JavaLauncher.m that matter here
        command = [
            'java', '-Xmx2500M', '-XX:+UseParallelGC', '-XX:-UseCompressedClassPointers', '-XX:StackShadowPages=32',
            '--enable-native-access=ALL-UNNAMED', '--sun-misc-unsafe-memory-access=allow',
            '--add-exports=java.base/jdk.internal.misc=ALL-UNNAMED',
            f'-agentpath:{work}/native/libhost.so={work}/native/libSDL3.so,{pipe},{graphics}',
            f'-javaagent:{work}/agent.jar=', '-Damethyst.sdl=true', f'-Djava.library.path={work}/native',
            f'-Djna.boot.library.path={work}/native', '-Djna.nounpack=true', '-Dorg.lwjgl.system.allocator=system',
            '-cp', ':'.join(classpath), version['mainClass'],
            '--username', 'Tester', '--version', VERSION, '--gameDir', self.directory, '--assetsDir', f'{work}/assets',
            '--assetIndex', version['assetIndex']['id'], '--uuid', '0' * 32, '--accessToken', '0', '--versionType', 'release']
        with open(self.log_path, 'w') as log:
            self.process = subprocess.Popen(command, cwd=self.directory, stdout=log, stderr=subprocess.STDOUT)
        self.pipe = open(pipe, 'w', buffering=1)

    def send(self, *commands):
        for command in commands:
            self.pipe.write(command + '\n')
            time.sleep(0.15)

    def press(self, *keys):
        self.send(*[f'key {key} 1' for key in keys], *[f'key {key} 0' for key in reversed(keys)])

    def click(self, x, y):
        self.send(f'motion {x} {y}', 'button 1 1', 'button 1 0')

    def type(self, text):
        self.send(*[f'text {character}' for character in text])

    def wait(self, pattern, timeout):
        """Looks for a new line in the log"""
        end = time.time() + timeout
        while time.time() < end:
            with open(self.log_path, errors='replace') as log:
                log.seek(self.position)
                text = log.read()
            match = re.search(pattern, text)
            if match:
                self.position += len(text[:match.end()].encode(errors='replace'))
                print(f'ok    {match.group(0).strip()}', flush=True)
                return match
            if self.process.poll() is not None:
                raise AssertionError(f'the game ended with {self.process.returncode} while waiting for "{pattern}"')
            time.sleep(0.5)
        raise AssertionError(f'"{pattern}" did not show up within {timeout} s')

    def screenshot(self, name, size, timeout=30):
        before = set(glob.glob(f'{self.directory}/screenshots/*.png'))
        end = time.time() + timeout
        while time.time() < end:
            self.press(KEY_F2)
            time.sleep(3)
            new = set(glob.glob(f'{self.directory}/screenshots/*.png')) - before
            if new:
                path = f'{self.directory}/{name}.png'
                shutil.copy(max(new, key=os.path.getmtime), path)
                with open(path, 'rb') as file:
                    actual = struct.unpack('>II', file.read(24)[16:24])
                assert actual == size, f'{name} is {actual}, expected {size}'
                print(f'ok    screenshot {name} {actual[0]}x{actual[1]}, {os.path.getsize(path)} bytes', flush=True)
                return
            assert self.process.poll() is None, f'the game ended with {self.process.returncode}'
        raise AssertionError(f'no screenshot {name}')

    def play(self, graphics):
        self.wait(r'Created window using SDL video driver: amethyst', 120)
        self.wait(r'\[host\] Vulkan surface' if graphics == 'vulkan' else r'\[host\] OpenGL ready', 60)
        self.screenshot('1-title', (1280, 720), 240)

        # Without worlds, Singleplayer leads straight to the screen that creates one
        self.click(640, 296)
        time.sleep(4)
        self.screenshot('2-create-world', (1280, 720))
        self.click(482, 684)
        self.wait(r'Starting integrated minecraft server', 60)
        self.wait(r'Tester joined the game', 240)
        self.wait(r'\[host\] relative mouse 1', 60)
        time.sleep(10)
        self.screenshot('3-world', (1280, 720), 60)

        self.send(f'key {KEY_W} 1', *['relative 40 4'] * 10, f'key {KEY_W} 0')
        self.screenshot('4-turned', (1280, 720))

        self.press(KEY_T)
        self.wait(r'\[host\] relative mouse 0', 20)
        time.sleep(1)
        # The right edge counts as inside
        self.click(1280, 300)
        self.type('Grüße €')
        self.press(KEY_CONTROL, KEY_A)
        self.press(KEY_CONTROL, KEY_C)
        self.wait(r'\[host\] clipboard Grüße €', 10)
        self.press(KEY_CONTROL, KEY_V)
        self.press(KEY_CONTROL, KEY_V)
        self.press(KEY_ENTER)
        self.wait(r'<Tester> Grüße €Grüße €', 20)
        self.wait(r'\[host\] relative mouse 1', 20)

        self.send('resize 1000 700')
        time.sleep(5)
        self.screenshot('5-resized', (1000, 700))

        self.send('active 0')
        time.sleep(4)
        self.send('active 1')
        time.sleep(2)
        self.screenshot('6-back-from-background', (1000, 700))

        self.press(KEY_ESCAPE)
        self.wait(r'\[host\] relative mouse 0', 20)
        time.sleep(2)
        self.screenshot('7-paused', (1000, 700))


def main():
    graphics, work = sys.argv[1], os.path.abspath(sys.argv[2])
    game = Game(work, graphics)
    try:
        game.play(graphics)
        print('All good')
    except AssertionError as error:
        print(f'FAILED: {error}\n--- end of the log')
        with open(game.log_path, errors='replace') as log:
            print(''.join(log.readlines()[-120:]))
        sys.exit(1)
    finally:
        game.process.kill()


if __name__ == '__main__':
    main()
