#!/usr/bin/env python3
"""Starts the finished app in the iPad simulator of a Mac with an Apple chip and lets it launch Minecraft.

  usage: run.py AngelAuraAmethyst.app WORK_DIR

MINECRAFT_VERSION selects another version than the newest. With ONLY_LAUNCHER it ends before the game.

The app is built for devices. Changing the platform in the header of all its libraries is enough to run it in
the simulator as well, only MoltenVK has another version for it. Its GPU lacks functions that the game needs. Minecraft
26.3 and later loads and runs anyway with gpu.c, although nobody sees it, and everything before ends with the first draw.
OpenGL ES is too old there, and there is no microphone, so this only tests what happens without one.
"""

import concurrent.futures
import glob
import io
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'tests'))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import fetch_lwjgl34  # noqa: E402
from minecraft import VERSION, download  # noqa: E402

BUNDLE_ID = 'org.catsruledogs.amethyst'
# One for Minecraft 26.3 and later, one for everything before
MOLTENVK = {
    'lwjgl34/libMoltenVK.dylib': (
        'https://github.com/KhronosGroup/MoltenVK/releases/download/v1.4.2/MoltenVK-all.tar',
        '562a15a29bc358446a56a4091c5f7e08f604184187c1d34f712148b61ef17276'),
    'libMoltenVK.dylib': (
        'https://github.com/KhronosGroup/MoltenVK/releases/download/v1.2.9/MoltenVK-all.tar',
        '3430941f9f5c4526da9a2c8527d57897fff7f7352740584bcec6a7f7a4504f50')
}
PLAYER = 'Tester'
ONLY_LAUNCHER = bool(os.environ.get('ONLY_LAUNCHER'))


def run(*command, check=True):
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    if check and result.returncode:
        sys.exit(f"{' '.join(command)} failed:\n{result.stdout}")
    return result.stdout


def is_macho(path):
    with open(path, 'rb') as file:
        return file.read(4) in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe')


def compile_library(source, path, *options):
    run('xcrun', '--sdk', 'iphonesimulator', 'clang', '-arch', 'arm64', '-mios-simulator-version-min=14.0', '-dynamiclib',
        *options, '-o', path, os.path.join(os.path.dirname(os.path.abspath(__file__)), source))


def convert(app, target):
    """Turns the app for devices into one for the simulator, with Java 25 only"""
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(app, target, symlinks=True)
    for runtime in glob.glob(f'{target}/java_runtimes/*'):
        if not runtime.endswith('java-25-openjdk'):
            shutil.rmtree(runtime)
    for library, archive in {} if ONLY_LAUNCHER else MOLTENVK.items():
        path = f'{target}/Frameworks/{library}'
        with tarfile.open(fileobj=io.BytesIO(fetch_lwjgl34.download(*archive))) as tar:
            name = 'MoltenVK/MoltenVK/dynamic/MoltenVK.xcframework/ios-arm64_x86_64-simulator/MoltenVK.framework/MoltenVK'
            with open(path, 'wb') as file:
                file.write(tar.extractfile(name).read())
            for member in tar.getmembers():
                if library.startswith('lwjgl34/') and member.isfile() and member.name.startswith('MoltenVK/MoltenVK/include/'):
                    header = f'{target}.headers/{member.name}'
                    os.makedirs(os.path.dirname(header), exist_ok=True)
                    with open(header, 'wb') as file:
                        file.write(tar.extractfile(member).read())
        run('lipo', path, '-thin', 'arm64', '-output', path)
        if library.startswith('lwjgl34/'):
            os.rename(path, path.replace('.dylib', '-real.dylib'))
            compile_library('gpu.c', path, '-O2', '-I', f'{target}.headers/MoltenVK/MoltenVK/include',
                            '-install_name', '@rpath/lwjgl34/libMoltenVK.dylib')
    libraries = [os.path.join(directory, file) for directory, _, files in os.walk(target) for file in files]
    libraries = [path for path in libraries if not os.path.islink(path) and is_macho(path)]

    def change(path):
        run('vtool', '-arch', 'arm64', '-set-build-version', '7', '14.0', '16.0', '-replace', '-output', path, path)
        if path != os.path.join(target, 'AngelAuraAmethyst'):  # signed with the whole app below
            run('codesign', '--force', '--sign', '-', path)

    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        list(pool.map(change, libraries))
    # macOS refuses to start something with the entitlements for devices that is not signed by Apple
    entitlements = target + '.entitlements'
    with open(entitlements, 'wb') as file:
        plistlib.dump({'com.apple.security.get-task-allow': True}, file)
    run('codesign', '--force', '--sign', '-', '--entitlements', entitlements, target)
    print(f'Converted {len(libraries)} libraries', flush=True)


def debug(pid, *expressions):
    """Runs code on the main thread of the app. Attaching a debugger also permits JIT, like on a device."""
    commands = [argument for expression in expressions for argument in ('-o', f'expression -l objc -- {expression}')]
    output = run('lldb', '--batch', '-p', str(pid), '-o', 'process handle -p true -s false -n false SIGSEGV SIGBUS SIGUSR2',
                 *commands, '-o', 'detach', check=False)
    print('\n'.join(line for line in output.splitlines() if re.match(r'error|\((?!lldb)', line)), flush=True)
    return output


def result(output, name):
    match = re.search(rf'^\([^)]*\) \{name} = (\S+)', output, re.MULTILINE)
    return match and match.group(1)


def is_running(pid):
    return subprocess.run(['kill', '-0', str(pid)], stderr=subprocess.DEVNULL).returncode == 0


def launch(device, log):
    """Starts the launcher and waits until it is ready"""
    run('xcrun', 'simctl', 'terminate', device, BUNDLE_ID, check=False)
    if os.path.exists(log):
        os.remove(log)
    pid = int(run('xcrun', 'simctl', 'launch', device, BUNDLE_ID).rsplit(':', 1)[1])
    end = time.time() + 120
    while time.time() < end:
        time.sleep(2)
        if os.path.exists(log):
            with open(log, errors='replace') as file:
                if '[VersionList] Got' in file.read():
                    time.sleep(3)
                    return pid
        assert is_running(pid), 'the launcher has ended'
    sys.exit('the launcher does not get ready')


def screenshot(device, path):
    run('xcrun', 'simctl', 'io', device, 'screenshot', path, check=False)


def check_crashes(device, app, log, work):
    """What used to end the app in version 2.1.3"""
    run('xcrun', 'simctl', 'privacy', device, 'revoke', 'microphone', BUNDLE_ID)
    pid = launch(device, log)
    screenshot(device, f'{work}/1-launcher.png')

    # A mod opens the microphone although it is turned off in the launcher, then although iOS denies it
    output = debug(pid,
                   f'void *$library = (void *)dlopen("{app}/Frameworks/libaudio_capture.dylib", 2)',
                   'long long (*$open)(void *, void *, float, unsigned char) = (long long (*)(void *, void *, float, unsigned char))'
                   'dlsym($library, "Java_com_apple_ios_audio_NativeAudioCapture_init")',
                   'long long $disabled = $open(0, 0, 48000.0f, 0)', '$disabled',
                   '(BOOL)[(id)[(id)NSClassFromString(@"AVAudioSession") sharedInstance] '
                   'setCategory:@"AVAudioSessionCategoryPlayAndRecord" error:(id *)0]',
                   'long long $denied = $open(0, 0, 48000.0f, 0)', '$denied')
    assert result(output, '$disabled') == '0' and result(output, '$denied') == '0', output

    # iOS lays out the window in the middle of the sign-in, for example because the sheet for a passkey closes
    output = debug(pid,
                   '(id)[(id)[(id)NSClassFromString(@"MicrosoftAuthenticator") alloc] initWithInput:@"code"]',
                   'id $split = (id)[(id)[(id)NSClassFromString(@"UIWindow") mainWindow] rootViewController]',
                   '(void)[(id)[(id)[(id)[$split viewControllers] objectAtIndex:(long)0] topViewController] updateAccountInfo]')
    assert 'error:' not in output, output

    # Xbox Live declines the account and says why, which arrives as a string
    debug(pid,
          'id $accounts = (id)[[(id)NSClassFromString(@"AccountListViewController") alloc] init]',
          '(void)[(id)currentVC() presentViewController:$accounts animated:NO completion:(id)0]',
          '(void)[$accounts callbackMicrosoftAuth:(id)localize(@"login.msa.error.xsts.noxboxacc", (id)0) success:(BOOL)0 forCell:(id)0]')
    time.sleep(4)
    screenshot(device, f'{work}/2-declined-account.png')
    assert is_running(pid), 'the app has crashed'
    print('ok    microphone turned off, microphone denied, layout during sign-in, declined account', flush=True)


def create_ipad():
    """The newest iPad with the newest iOS that go together"""
    def installed(kind):
        return json.loads(subprocess.check_output(['xcrun', 'simctl', 'list', kind, '--json']))[kind]

    systems = [runtime for runtime in installed('runtimes') if runtime['isAvailable'] and '.iOS-' in runtime['identifier']]
    systems.sort(key=lambda runtime: [int(number) for number in runtime['version'].split('.')], reverse=True)
    models = [model for model in installed('devicetypes') if model['name'].startswith('iPad')]
    models.sort(key=lambda model: model.get('minRuntimeVersion', 0), reverse=True)
    for system in systems:
        for model in models:
            created = subprocess.run(['xcrun', 'simctl', 'create', 'Amethyst', model['identifier'], system['identifier']],
                                     capture_output=True, text=True)
            if not created.returncode:
                print(f"{model['name']}, iOS {system['version']}", flush=True)
                return created.stdout.strip().splitlines()[-1]
    sys.exit(f"no iPad for iOS {[system['version'] for system in systems]} in {[model['name'] for model in models]}")


def collect(device, documents, work, start):
    """Copies everything that explains a failure"""
    time.sleep(10)  # macOS needs a moment to write a crash report
    game = f'{documents}/instances/default'
    reports = [path for path in glob.glob(os.path.expanduser('~/Library/Logs/DiagnosticReports/*.ips')) if os.path.getmtime(path) > start]
    for path in [f'{documents}/latestlog.txt', *reports, *glob.glob(f'{game}/crash-reports/*'), *glob.glob(f'{game}/hs_err*'),
                 *glob.glob(f'{documents}/hs_err*'), *glob.glob(f'{game}/screenshots/*')]:
        if os.path.exists(path):
            shutil.copy(path, work)
    with open(f'{work}/system.log', 'w') as file:
        file.write(run('xcrun', 'simctl', 'spawn', device, 'log', 'show', '--style', 'compact', '--last', '3m', '--predicate',
                       f'processImagePath CONTAINS "AngelAura" OR eventMessage CONTAINS "{BUNDLE_ID}"', check=False)[-400000:])
    print('Collected ' + ', '.join(sorted(os.listdir(work))))


def main():
    app, work = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    os.makedirs(work, exist_ok=True)
    simulator_app = f'{work}/simulator/AngelAuraAmethyst.app'
    convert(app, simulator_app)

    run('sudo', '-n', 'DevToolsSecurity', '-enable', check=False)
    device = create_ipad()
    run('xcrun', 'simctl', 'boot', device)
    run('xcrun', 'simctl', 'bootstatus', device, '-b')
    run('xcrun', 'simctl', 'install', device, simulator_app)
    documents = run('xcrun', 'simctl', 'get_app_container', device, BUNDLE_ID, 'data').strip() + '/Documents'
    game = f'{documents}/instances/default'
    if not ONLY_LAUNCHER:
        download(game, 'osx', lambda name: not name.startswith('org.lwjgl:'))
    os.makedirs(game, exist_ok=True)
    os.makedirs(f'{documents}/accounts', exist_ok=True)
    with open(f'{documents}/accounts/{PLAYER}.json', 'w') as file:
        json.dump({'username': PLAYER, 'profileId': '00000000-0000-0000-0000-000000000000'}, file)
    with open(f'{game}/options.txt', 'w') as file:
        file.write('onboardAccessibility:false\nguiScale:2\ntutorialStep:none\npreferredGraphicsBackend:"vulkan"\n')

    start = time.time()
    try:
        play(device, simulator_app, documents, work)
    finally:
        collect(device, documents, work, start)


def check_background(device, log, work):
    """A game has to stand still while another app is on the screen, otherwise Vulkan loses its device"""
    def wait(*texts, start=0):
        """Returns the length of the log once it contains all of this after the start"""
        end = time.time() + 60
        while True:
            with open(log, errors='replace') as file:
                content = file.read()
            if all(text in content[start:] for text in texts):
                return len(content)
            assert time.time() < end, f'no {texts} in:\n{content[start:][-2000:]}'
            time.sleep(0.5)

    library = f'{work}/game.dylib'
    compile_library('game.c', library)
    pid = launch(device, log)
    debug(pid, f'(void *)dlopen("{library}", 2)')
    wait('[game] key 87 1', '[game] mouse button 0 1')

    run('xcrun', 'simctl', 'launch', device, 'com.apple.Preferences')
    paused = wait('[Input] The game pauses in the background')
    time.sleep(4)
    screenshot(device, f'{work}/3-other-app.png')
    with open(log, errors='replace') as file:
        assert '[game]' not in file.read()[paused:], 'the game goes on in the background'

    run('xcrun', 'simctl', 'launch', device, BUNDLE_ID)
    back = wait('[game] key 87 0', '[game] mouse button 0 0', start=paused)
    wait('[game] round', start=back)
    assert is_running(pid), 'the app has ended'
    print('ok    the game pauses in the background and goes on afterwards', flush=True)


def check_return(device, pid, log, work):
    """If the GPU has something left to do once another app is on the screen, it gives up after some seconds"""
    run('xcrun', 'simctl', 'launch', device, 'com.apple.Preferences')
    time.sleep(20)
    run('xcrun', 'simctl', 'launch', device, BUNDLE_ID)
    time.sleep(10)
    screenshot(device, f'{work}/5-back.png')
    with open(log, errors='replace') as file:
        text = file.read()
    assert '[SDL] The game pauses in the background' in text, 'the game does not pause'
    assert is_running(pid) and 'Lost VkDevice' not in text, 'the game has lost its GPU in the background'
    print('ok    the game goes on after another app was on the screen', flush=True)


def play(device, simulator_app, documents, work):
    game = f'{documents}/instances/default'
    log = f'{documents}/latestlog.txt'
    os.environ['SIMCTL_CHILD_JIT_FLAGS'] = '0'
    os.environ['SIMCTL_CHILD_ALSOFT_DRIVERS'] = 'null'  # the Macs of build services have no audio, iOS ends the app then
    check_crashes(device, simulator_app, log, work)
    check_background(device, log, work)
    if ONLY_LAUNCHER:
        return
    pid = launch(device, log)
    print(debug(pid,
                f'(id)[(id)NSClassFromString(@"BaseAuthenticator") loadSavedName:@"{PLAYER}"]',
                f'id $metadata = (id)parseJSONFromFile(@"{game}/versions/{VERSION}/{VERSION}.json")',
                '(void)[(id)NSClassFromString(@"MinecraftResourceUtils") tweakVersionJson:$metadata]',
                '(void)UIKit_launchMinecraftSurfaceVC((id)[(id)NSClassFromString(@"UIWindow") mainWindow], $metadata)')[-3000:])

    with open(f'{game}/versions/{VERSION}/{VERSION}.json') as file:
        uses_sdl = 'lwjgl-sdl' in file.read()
    milestones = ['Calling JLI_Launch', f'Launching Minecraft {re.escape(VERSION)}', 'Setting user: ']
    if uses_sdl:
        milestones += ['SDL revision: ', r'\[gpu\] Created the device: 0', 'Created window using SDL video driver: amethyst',
                       r'Created: \S+ minecraft:textures/atlas/blocks']
    else:
        milestones += [r'Backend library: LWJGL version 3\.3', 'Using graphics backend Vulkan',
                       r'does not support drawing with a non-zero base vertex|Created: \S+ minecraft:textures/atlas/blocks']
    reached = 0
    end = time.time() + 300
    while time.time() < end and reached < len(milestones):
        time.sleep(3)
        with open(log, errors='replace') as file:
            text = file.read()
        while reached < len(milestones) and re.search(milestones[reached], text):
            print(f'ok    {milestones[reached]}', flush=True)
            reached += 1
        if not is_running(pid):
            print('The app has ended')
            break
    time.sleep(10)
    screenshot(device, f'{work}/4-game.png')
    if uses_sdl and reached == len(milestones):
        check_return(device, pid, log, work)

    with open(log, errors='replace') as file:
        print('--- end of the log\n' + ''.join(file.readlines()[-150:]))
    sys.exit(reached < len(milestones))


if __name__ == '__main__':
    main()
