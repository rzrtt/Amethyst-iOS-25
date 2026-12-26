#!/usr/bin/env python3
"""Plays a few seconds of the real Minecraft on Linux, with libSDL3 from scripts/build_sdl3.sh and the same
Java libraries, agent and JVM options that the app uses. host.c takes the place of the launcher.

  usage: run.py vulkan|opengl WORK_DIR
         run.py mobileglues WORK_DIR ANGLE_DIR libmobileglues.so

Needs Java 25 in PATH, a C compiler, Mesa with llvmpipe and lavapipe, and the EGL and Vulkan headers. OpenGL comes
from Mesa, or from MobileGlues as in tests/mobileglues. Logs and screenshots end up in WORK_DIR/<graphics>. The
game runs offline with a made-up player name. If FABRIC_LOADER contains a version, the game starts with that mod
loader and the MODS, which are links. SHADERPACK is another link, for Iris.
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
sys.path[:0] = [os.path.join(ROOT, 'tests'), os.path.join(ROOT, 'tests', 'mobileglues')]
import gles  # noqa: E402
from minecraft import Game, add_fabric, arguments, download  # noqa: E402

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
                    f'{ROOT}/tests/sdl3/host.c', '-ldl', '-lpthread'], check=True)
    return classpath, version


class SDLGame(Game):
    def __init__(self, work, graphics, angle=None, mobileglues=None):
        classpath, version = prepare(work)
        super().__init__(f'{work}/{graphics}', ['renderDistance:2', 'simulationDistance:5', 'maxFps:30'])
        if os.environ.get('SHADERPACK'):
            self.add_shaderpack(os.environ['SHADERPACK'])
        environment = {}
        if mobileglues:
            gles.prepare(f'{work}/native', os.path.abspath(angle))
            environment = gles.environment(f'{work}/native', self.directory, os.path.abspath(mobileglues))
        # The options of JavaLauncher.m that matter here
        self.start([
            'java', '-Xmx2500M', '-XX:+UseParallelGC', '-XX:-UseCompressedClassPointers', '-XX:StackShadowPages=32',
            '--enable-native-access=ALL-UNNAMED', '--sun-misc-unsafe-memory-access=allow',
            '--add-exports=java.base/jdk.internal.misc=ALL-UNNAMED',
            f'-agentpath:{work}/native/libhost.so={work}/native/libSDL3.so,{self.pipe_path},{graphics}',
            f'-javaagent:{work}/agent.jar=', '-Damethyst.sdl=true', f'-Djava.library.path={work}/native',
            f'-Djna.boot.library.path={work}/native', '-Djna.nounpack=true', '-Dorg.lwjgl.system.allocator=system',
            '-Drenderpearl.vulkan.allowcpudevice=true',  # only here, lavapipe is one
            *version['jvm'], '-cp', ':'.join(classpath), version['mainClass'], *arguments(work, version, self.directory)],
            environment)

    def type(self, text):
        self.send(*[f'text {character}' for character in text])

    def screenshots(self):
        """Except for those that the game is still writing"""
        finished = set()
        for path in glob.glob(f'{self.directory}/screenshots/*.png'):
            with open(path, 'rb') as file:
                if file.read().endswith(b'IEND\xaeB`\x82'):
                    finished.add(path)
        return finished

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
                return os.path.getsize(path)
            assert self.process.poll() is None, f'the game ended with {self.process.returncode}'
        raise AssertionError(f'no screenshot {name}')

    def open_world(self, graphics):
        surface, backend = ('Vulkan surface', 'vulkan') if graphics == 'vulkan' else ('OpenGL ready', 'opengl')
        for pattern in (r'\[host\] ' + surface, r'Using graphics backend ' + backend,
                        r'Created window using SDL video driver: amethyst'):
            self.position = 0  # in any order
            self.wait('(?i)' + pattern, 120)
        self.wait(r'Created: \d+x\d+x\d+ minecraft:textures/atlas/blocks', 240)
        time.sleep(8)
        self.screenshot('1-title', (1280, 720))

        # Without worlds, Singleplayer leads straight to the screen that creates one
        self.click(640, 296)
        time.sleep(4)
        self.click(640, 324)  # Allow Commands
        self.screenshot('2-create-world', (1280, 720))
        self.click(482, 684)
        self.wait(r'Starting integrated minecraft server', 60)
        self.wait(r'Tester joined the game', 240)
        self.wait(r'\[host\] relative mouse 1', 60)
        time.sleep(10)
        self.screenshot('3-world', (1280, 720), 60)

        self.send(f'key {KEY_W} 1', *['relative 40 4'] * 10, f'key {KEY_W} 0')
        self.screenshot('4-turned', (1280, 720), 60)

    def use_everything(self):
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
        self.send('leave')
        self.wait(r'\[host\] relative mouse 0', 10)
        self.send('active 0')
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

    def look_from_above(self, size):
        """There are blocks in most of the picture, which takes hardly any space without them"""
        for command, answer in (
                ('/gamemode spectator', 'Set own game mode to Spectator Mode'),
                ('/execute positioned over motion_blocking_no_leaves run tp @s ~ ~10 ~ 0 45', 'Teleported Tester to .*'),
                ('/execute at @s run summon cow ^ ^ ^5 {NoAI:1b,NoGravity:1b,Rotation:[90f,0f],CustomName:"Cow",CustomNameVisible:1b}',
                 'Summoned new Cow')):
            self.press(KEY_T)
            self.wait(r'\[host\] relative mouse 0', 20)
            time.sleep(1)
            self.send(*[f'text {command[i:i + 7]}' for i in range(0, len(command), 7)])  # AmethystSDLEvent has no room for more
            self.press(KEY_ENTER)
            self.wait(r'\[host\] relative mouse 1', 30)
            self.wait(answer, 30)
        time.sleep(30 if os.environ.get('SHADERPACK') else 10)
        assert self.screenshot('7-from-above', size, 60) > 100000, 'there are no blocks'
        errors = gles.errors(self.log_path)
        assert not errors, '\n'.join(errors)


def main():
    graphics, work = sys.argv[1], os.path.abspath(sys.argv[2])
    game = SDLGame(work, graphics, *sys.argv[3:])
    try:
        game.open_world(graphics)
        if graphics == 'mobileglues':
            # Too slow for the rest, and that has nothing to do with it
            game.look_from_above((1280, 720))
        else:
            game.use_everything()
            game.look_from_above((1000, 700))
        print('All good')
    except AssertionError as error:
        print(f'FAILED: {error}')
        game.print_log()
        sys.exit(1)
    finally:
        game.process.kill()


if __name__ == '__main__':
    main()
