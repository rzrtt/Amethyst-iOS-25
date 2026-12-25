#!/usr/bin/env python3
"""Plays a few seconds of the real Minecraft on Linux, with libSDL3 from scripts/build_sdl3.sh and the same
Java libraries, agent and JVM options that the app uses. host.c takes the place of the launcher.

  usage: run.py vulkan|opengl WORK_DIR

Needs Java 25 in PATH, a C compiler, Mesa with llvmpipe and lavapipe, and the EGL and Vulkan headers. Logs and
screenshots end up in WORK_DIR/<graphics>. The game runs offline with a made-up player name. If FABRIC_LOADER
contains a version, the game starts with that mod loader and the MODS, which are links.
"""

import glob
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'tests'))
from minecraft import VERSION, add_fabric, download, fetch  # noqa: E402

# SDL_scancode.h
KEY_W, KEY_A, KEY_C, KEY_T, KEY_V, KEY_ENTER, KEY_ESCAPE, KEY_F2 = 26, 4, 6, 23, 25, 40, 41, 59
KEY_CONTROL = 224


def prepare(work):
    """Returns the class path and the version file"""
    def wanted(name):
        # The Java part of LWJGL comes from fetch_lwjgl34.py and SDL from build_sdl3.sh
        if name.startswith('org.lwjgl:'):
            return name.endswith(':natives-linux') and 'lwjgl-sdl' not in name
        return not name.startswith('com.mojang:text2speech:')

    version, classpath = download(work, 'linux', wanted)
    version['jvm'] = []
    if os.environ.get('FABRIC_LOADER'):
        profile, libraries = add_fabric(work, os.environ['FABRIC_LOADER'])
        version['mainClass'], version['jvm'] = profile['mainClass'], profile['arguments']['jvm']
        classpath += libraries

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
        for link in os.environ.get('MODS', '').split():
            fetch(link, f"{self.directory}/mods/{link.rsplit('/', 1)[-1]}")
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
            '-Drenderpearl.vulkan.allowcpudevice=true',  # only here, lavapipe is one
            *version['jvm'], '-cp', ':'.join(classpath), version['mainClass'],
            '--username', 'Tester', '--version', VERSION, '--gameDir', self.directory, '--assetsDir', f'{work}/assets',
            '--assetIndex', version['assetIndex']['id'], '--uuid', '0' * 32, '--accessToken', '0', '--versionType', 'release']
        with open(self.log_path, 'w') as log:
            self.process = subprocess.Popen(command, cwd=self.directory, stdout=log, stderr=subprocess.STDOUT)
        # For reading as well, otherwise this waits forever if the game does not even start
        self.pipe = os.fdopen(os.open(pipe, os.O_RDWR), 'w', buffering=1)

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

    def screenshots(self):
        return set(glob.glob(f'{self.directory}/screenshots/*.png'))

    def screenshot(self, name, size, timeout=30):
        before = self.screenshots()
        end = time.time() + timeout
        while time.time() < end:
            self.press(KEY_F2)
            time.sleep(3)
            new = self.screenshots() - before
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
        for pattern in (r'\[host\] Vulkan surface' if graphics == 'vulkan' else r'\[host\] OpenGL ready',
                        r'Using graphics backend ' + graphics, r'Created window using SDL video driver: amethyst'):
            self.position = 0  # in any order
            self.wait('(?i)' + pattern, 120)
        self.wait(r'Created: \d+x\d+x\d+ minecraft:textures/atlas/blocks', 240)
        time.sleep(8)
        self.screenshot('1-title', (1280, 720))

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
        self.wait(r'\[host\] relative mouse 1', 20)
        self.wait(r'<Tester> Grüße €Grüße €', 20)

        self.send('resize 1000 700')
        time.sleep(5)
        self.screenshot('5-resized', (1000, 700))

        # What the launcher does when the app leaves the screen: open the menu and stand still. Nobody tells that
        # a key is let go of in the background.
        self.send(f'key {KEY_CONTROL} 1')
        self.press(KEY_ESCAPE)
        self.send('active 0')
        self.wait(r'\[host\] relative mouse 0', 10)
        self.wait(r'\[host\] active 0 done', 10)
        before = self.screenshots()
        self.press(KEY_F2)
        time.sleep(3)
        assert self.screenshots() == before, 'the game goes on in the background'
        self.send('active 1')
        self.wait(r'\[host\] active 1 done', 10)
        time.sleep(3)
        self.screenshot('6-back-from-background', (1000, 700))

        # "Back to Game" with a controller: presses the left button and lets go of something else, because the
        # menu has closed by then
        self.send('motion 500 210', 'button 1 1', 'button 3 0')
        self.wait(r'\[host\] relative mouse 1', 20)
        self.press(KEY_T)
        self.wait(r'\[host\] relative mouse 0', 20)
        time.sleep(1)
        # With Control still down, A would select everything and b replace it
        self.type('aa')
        self.press(KEY_A)
        self.type('b')
        # The next left click has to arrive, it puts the cursor in front of the text
        self.click(9, 684)
        self.type('c')
        self.press(KEY_ENTER)
        self.wait(r'<Tester> caab', 20)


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
