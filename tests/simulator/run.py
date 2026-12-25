#!/usr/bin/env python3
"""Starts the finished app in the iPad simulator of a Mac with an Apple chip and lets it launch Minecraft.

  usage: run.py AngelAuraAmethyst.app WORK_DIR

MINECRAFT_VERSION selects another version than the newest.

The app is built for devices. Changing the platform in the header of all its libraries is enough to run it in
the simulator as well. Graphics are limited there, so this is about everything before that: whether iOS loads
all libraries, whether Java starts and whether the game finds the launcher through SDL.
"""

import concurrent.futures
import glob
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'tests'))
from minecraft import VERSION, download  # noqa: E402

BUNDLE_ID = 'org.catsruledogs.amethyst'
PLAYER = 'Tester'
GLFW_KEY_F2 = 291


def run(*command, check=True):
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    if check and result.returncode:
        sys.exit(f"{' '.join(command)} failed:\n{result.stdout}")
    return result.stdout


def is_macho(path):
    with open(path, 'rb') as file:
        return file.read(4) in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe')


def convert(app, target):
    """Turns the app for devices into one for the simulator, with Java 25 only"""
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(app, target, symlinks=True)
    for runtime in glob.glob(f'{target}/java_runtimes/*'):
        if not runtime.endswith('java-25-openjdk'):
            shutil.rmtree(runtime)
    libraries = [os.path.join(directory, file) for directory, _, files in os.walk(target) for file in files]
    libraries = [path for path in libraries if not os.path.islink(path) and is_macho(path)]

    def change(path):
        run('vtool', '-arch', 'arm64', '-set-build-version', '7', '14.0', '16.0', '-replace', '-output', path, path)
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


def launch(device, seconds):
    run('xcrun', 'simctl', 'terminate', device, BUNDLE_ID, check=False)
    pid = int(run('xcrun', 'simctl', 'launch', device, BUNDLE_ID).rsplit(':', 1)[1])
    time.sleep(seconds)
    return pid


def screenshot(device, path):
    run('xcrun', 'simctl', 'io', device, 'screenshot', path, check=False)


SESSION = ['id $session = (id)[(id)NSClassFromString(@"AVAudioSession") sharedInstance]',
           '(BOOL)[$session setCategory:@"AVAudioSessionCategoryPlayAndRecord" error:(id *)0]']


def check_crashes(device, app, work):
    """What used to end the app in version 2.1.3"""
    run('xcrun', 'simctl', 'privacy', device, 'revoke', 'microphone', BUNDLE_ID)
    pid = launch(device, 20)
    screenshot(device, f'{work}/1-launcher.png')
    assert is_running(pid), 'the launcher has ended'

    # A mod opens the microphone although it is turned off in the launcher, then although iOS denies it
    output = debug(pid,
                   f'void *$library = (void *)dlopen("{app}/Frameworks/libaudio_capture.dylib", 2)',
                   'long long (*$open)(void *, void *, float, unsigned char) = (long long (*)(void *, void *, float, unsigned char))'
                   'dlsym($library, "Java_com_apple_ios_audio_NativeAudioCapture_init")',
                   'long long $disabled = $open(0, 0, 48000.0f, 0)', '$disabled', *SESSION,
                   'long long $denied = $open(0, 0, 48000.0f, 0)', '$denied')
    assert result(output, '$disabled') == '0' and result(output, '$denied') == '0', output

    # Xbox Live declines the account and says why, which arrives as a string
    debug(pid,
          'id $accounts = (id)[[(id)NSClassFromString(@"AccountListViewController") alloc] init]',
          '(void)[(id)currentVC() presentViewController:$accounts animated:NO completion:(id)0]',
          '(void)[$accounts callbackMicrosoftAuth:(id)localize(@"login.msa.error.xsts.noxboxacc", (id)0) success:(BOOL)0 forCell:(id)0]')
    time.sleep(4)
    screenshot(device, f'{work}/2-declined-account.png')
    assert is_running(pid), 'the app has crashed'
    print('ok    the app survived a disabled and a denied microphone and a declined account', flush=True)


def try_microphone(device, app, log):
    """Records like a mod, from a thread of its own. Only tells what happened, as not every Mac lets the
    simulator use a microphone."""
    run('xcrun', 'simctl', 'privacy', device, 'grant', 'microphone', BUNDLE_ID)
    pid = launch(device, 8)
    output = debug(pid,
                   f'(void *)dlopen("{app}/Frameworks/libaudio_capture.dylib", 2)', *SESSION,
                   '(BOOL)[$session setActive:YES error:(id *)0]',
                   'long $capture = (long)[(id)NSClassFromString(@"AudioCapture") alloc]', '$capture',
                   'SEL $init = (SEL)sel_registerName("initWithSampleRate:bigEndian:")',
                   'id $call = (id)[(id)NSClassFromString(@"NSInvocation") invocationWithMethodSignature:(id)[(id)$capture methodSignatureForSelector:$init]]',
                   '(void)[$call setTarget:(id)$capture]', '(void)[$call setSelector:$init]',
                   'double $rate = 48000', '(void)[$call setArgument:(void *)&$rate atIndex:(long)2]',
                   'BOOL $bigEndian = 0', '(void)[$call setArgument:(void *)&$bigEndian atIndex:(long)3]',
                   'id $thread = (id)[(id)[(id)NSClassFromString(@"NSOperationQueue") alloc] init]',
                   '(void)[$thread setMaxConcurrentOperationCount:(long)1]',
                   '(void)[$thread addOperation:(id)[(id)[(id)NSClassFromString(@"NSInvocationOperation") alloc] initWithInvocation:$call]]',
                   '(void)[$thread addOperation:(id)[(id)[(id)NSClassFromString(@"NSInvocationOperation") alloc] '
                   'initWithTarget:(id)$capture selector:(SEL)sel_registerName("start") object:(id)0]]')
    time.sleep(15)
    if is_running(pid):
        output = debug(pid, f'unsigned long $bytes = (unsigned long)[(id){result(output, "$capture")} available]', '$bytes')
        print(f"The microphone delivered {result(output, '$bytes')} bytes", flush=True)
    else:
        print('The app ended while it used the microphone', flush=True)
    with open(log, errors='replace') as file:
        print(''.join(line for line in file if '[AudioCapture]' in line), flush=True)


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
    download(game, 'osx', lambda name: not name.startswith('org.lwjgl:'))
    os.makedirs(f'{documents}/accounts', exist_ok=True)
    with open(f'{documents}/accounts/{PLAYER}.json', 'w') as file:
        json.dump({'username': PLAYER, 'profileId': '00000000-0000-0000-0000-000000000000'}, file)
    with open(f'{game}/options.txt', 'w') as file:
        file.write('onboardAccessibility:false\nguiScale:2\ntutorialStep:none\n')

    start = time.time()
    try:
        play(device, simulator_app, documents, work)
    finally:
        collect(device, documents, work, start)


def play(device, simulator_app, documents, work):
    game = f'{documents}/instances/default'
    log = f'{documents}/latestlog.txt'
    os.environ['SIMCTL_CHILD_JIT_FLAGS'] = '0'
    check_crashes(device, simulator_app, work)
    try_microphone(device, simulator_app, log)
    pid = launch(device, 8)
    print(debug(pid,
                f'(id)[(id)NSClassFromString(@"BaseAuthenticator") loadSavedName:@"{PLAYER}"]',
                f'id $metadata = (id)parseJSONFromFile(@"{game}/versions/{VERSION}/{VERSION}.json")',
                '(void)[(id)NSClassFromString(@"MinecraftResourceUtils") tweakVersionJson:$metadata]',
                '(void)UIKit_launchMinecraftSurfaceVC((id)[(id)NSClassFromString(@"UIWindow") mainWindow], $metadata)')[-3000:])

    with open(f'{game}/versions/{VERSION}/{VERSION}.json') as file:
        uses_sdl = 'lwjgl-sdl' in file.read()
    milestones = ['Calling JLI_Launch', f'Launching Minecraft {re.escape(VERSION)}', 'Setting user: ',
                  'Created window using SDL video driver: amethyst' if uses_sdl else r'Backend library: LWJGL version 3\.3',
                  r'Created: \d+x\d+x\d+ minecraft:textures/atlas/blocks']
    reached = 0
    end = time.time() + 420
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
    time.sleep(15)
    screenshot(device, f'{work}/3-game.png')
    if reached == len(milestones):
        debug(pid, f'(void)CallbackBridge_nativeSendKey({GLFW_KEY_F2}, 0, 1, 0)', f'(void)CallbackBridge_nativeSendKey({GLFW_KEY_F2}, 0, 0, 0)')
        time.sleep(8)
    screenshot(device, f'{work}/4-game.png')

    with open(log, errors='replace') as file:
        print('--- end of the log\n' + ''.join(file.readlines()[-150:]))
    sys.exit(reached < len(milestones))


if __name__ == '__main__':
    main()
