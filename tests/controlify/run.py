#!/usr/bin/env python3
"""Can the SDL classes of Controlify call native code with the Java of the app? Runs them in the iPad simulator.

usage: run.py APP WORK     APP is the unpacked AngelAuraAmethyst.app for devices"""
import concurrent.futures, glob, hashlib, io, json, os, shutil, subprocess, sys, tarfile, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
CONTROLIFY = ('https://api.modrinth.com/v2/project/controlify/version/4.1.0%2Bmc26.4', 'controlify-4.1.0+mc26.4-universal.jar')
SDL = 'fda4ece2775c80faf42e548c1631b4dd91b74469'  # the version that the classes in Controlify belong to
SDL_OPTIONS = ('-DCMAKE_BUILD_TYPE=Release -DSDL_SHARED=ON -DSDL_STATIC=OFF -DSDL_TEST_LIBRARY=OFF -DSDL_INSTALL=OFF -DSDL_JOYSTICK=ON '
               '-DSDL_VIDEO=OFF -DSDL_AUDIO=OFF -DSDL_HAPTIC=OFF -DSDL_HIDAPI=OFF -DSDL_SENSOR=OFF -DSDL_POWER=OFF -DSDL_CAMERA=OFF '
               '-DSDL_RENDER=OFF -DSDL_GPU=OFF -DSDL_DIALOG=OFF -DSDL_TRAY=OFF -DCMAKE_SYSTEM_NAME=iOS '
               '-DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_OSX_DEPLOYMENT_TARGET=14.0').split()


def run(*command, check=True, **options):
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', **options)
    if check and result.returncode:
        sys.exit(f"{' '.join(command)[:300]} failed:\n{result.stdout[-6000:]}")
    return result.stdout


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'test'}), timeout=120) as response:
        return response.read()


def relabel(path, platform=('7', '14.0', '16.0')):
    run('vtool', '-arch', 'arm64', '-set-build-version', *platform, '-replace', '-output', path, path)
    run('codesign', '--force', '--sign', '-', path)


def build_sdl(work, system):
    build = f'{work}/build-{system}'
    run('cmake', '-S', f'{work}/SDL-{SDL}', '-B', build, f'-DCMAKE_OSX_SYSROOT={system}', *SDL_OPTIONS)
    run('cmake', '--build', build, '--parallel')
    path = f'{work}/{system}/libSDL3.dylib'
    os.makedirs(os.path.dirname(path), exist_ok=True)
    shutil.copy(os.path.realpath(f'{build}/libSDL3.dylib'), path)
    return path


def create_ipad():
    def installed(kind):
        return json.loads(subprocess.check_output(['xcrun', 'simctl', 'list', kind, '--json']))[kind]
    systems = [s for s in installed('runtimes') if s['isAvailable'] and '.iOS-' in s['identifier']]
    systems.sort(key=lambda s: [int(n) for n in s['version'].split('.')], reverse=True)
    models = [m for m in installed('devicetypes') if m['name'].startswith('iPad')]
    models.sort(key=lambda m: m.get('minRuntimeVersion', 0), reverse=True)
    for system in systems:
        for model in models:
            made = subprocess.run(['xcrun', 'simctl', 'create', 'Probe', model['identifier'], system['identifier']], capture_output=True, text=True)
            if not made.returncode:
                print(f"{model['name']}, iOS {system['version']}", flush=True)
                return made.stdout.strip().splitlines()[-1]
    sys.exit('no iPad simulator')


def main():
    app, work = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    os.makedirs(f'{work}/classes', exist_ok=True)
    java = f'{app}/java_runtimes/java-25-openjdk'
    # Must be the one that players get, only its label changes
    print('libjvm', hashlib.sha256(open(f'{java}/lib/server/libjvm.dylib', 'rb').read()).hexdigest())

    file = next(f for f in json.loads(get(CONTROLIFY[0]))['files'] if f['filename'] == CONTROLIFY[1])
    data = get(file['url'])
    assert hashlib.sha512(data).hexdigest() == file['hashes']['sha512']
    jar = zipfile.ZipFile(io.BytesIO(data))
    for name in jar.namelist():
        if name.startswith('META-INF/embeddedJars/sdl-'):
            open(f"{work}/{'api' if 'sdl-api' in name else 'ffm'}.jar", 'wb').write(jar.read(name))
    open(f'{work}/mappings.txt', 'wb').write(jar.read('assets/controlify/controller/gamecontrollerdb-sdl3.txt'))
    open(f'{work}/libSDL3-macos.dylib', 'wb').write(jar.read('darwin-aarch64/libSDL3.dylib'))

    tarfile.open(fileobj=io.BytesIO(get(f'https://github.com/libsdl-org/SDL/archive/{SDL}.tar.gz'))).extractall(work, filter='data')
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        device_sdl, sdl = pool.map(lambda system: build_sdl(work, system), ('iphoneos', 'iphonesimulator'))
        list(pool.map(relabel, [p for p in glob.glob(f'{java}/lib/**/*.dylib', recursive=True) if not os.path.islink(p)]))
    relabel(f'{work}/libSDL3-macos.dylib')  # the launcher does the same on devices, see dyld_patch_platform.m
    run('codesign', '--force', '--sign', '-', sdl)
    print('SDL for devices:\n' + run('otool', '-L', device_sdl) + run('vtool', '-show-build', device_sdl), flush=True)

    home = os.environ['JAVA_HOME']
    classpath = f'{work}/classes:{work}/api.jar:{work}/ffm.jar'
    run(f'{home}/bin/javac', '-encoding', 'UTF-8', '-cp', classpath, '-d', f'{work}/classes', f'{HERE}/Probe.java')
    host = f'{work}/host'
    run('xcrun', '--sdk', 'iphonesimulator', 'clang', '-arch', 'arm64', '-mios-simulator-version-min=14.0', '-fobjc-arc', '-O1',
        '-I', f'{home}/include', '-I', f'{home}/include/darwin', '-framework', 'Foundation', '-Wl,-stack_size,0x100000',  # 1 MB like on devices
        '-o', host, f'{HERE}/host.m')
    run('codesign', '--force', '--sign', '-', host)

    device = create_ipad()
    run('xcrun', 'simctl', 'boot', device)
    run('xcrun', 'simctl', 'bootstatus', device, '-b')
    # From JavaLauncher.m
    common = ['-Xms128M', '-Xmx1500M', '-XX:+UnlockExperimentalVMOptions', '-XX:+DisablePrimordialThreadGuardPages', '-XX:+UseParallelGC',
              '-XX:ParallelGCThreads=2', '-XX:-UseCompressedClassPointers', f'-Djava.class.path={classpath}', '-Dstdout.encoding=UTF-8',
              f'-Dprobe.mappings={work}/mappings.txt', f'-Djava.io.tmpdir={work}', f'-XX:ErrorFile={work}/hs_err_%p.log']
    new = ['-XX:StackShadowPages=32', '--enable-native-access=ALL-UNNAMED', '--sun-misc-unsafe-memory-access=allow']
    ours = [f'-Ddev.isxander.sdl.library={sdl}', f'-Dprobe.bundled={work}/libSDL3-macos.dylib']
    mirrored = ['-XX:+MirrorMappedCodeCache']
    rounds = {
        '26.4 with mirrored code cache (like the iPad)': new + ours + mirrored,
        '26.2 with mirrored code cache (like the iPad)': ours + mirrored,
        '26.4 with one mapping': new + ours,
        '26.4, mirrored, interpreter only': new + ours + mirrored + ['-Xint'],
    }
    failed = []
    for name, options in rounds.items():
        print(f'\n=== {name}', flush=True)
        try:
            result = subprocess.run(['xcrun', 'simctl', 'spawn', device, host, f'{java}/lib/server/libjvm.dylib', *common, *options, '--'],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=240)
            output, code = result.stdout, result.returncode
        except subprocess.TimeoutExpired as error:
            output, code = error.stdout or b'', 'timeout'
        output = output.decode(errors='replace')
        print('\n'.join(line[:700] for line in output.splitlines()[:120]))
        print(f'exit code {code}', flush=True)
        if code != 0 or 'PASSED' not in output or ('mirrored' in name and ', r-x' not in output):
            failed.append(name)
    for path in glob.glob(f'{work}/hs_err*') + glob.glob(os.path.expanduser('~/Library/Logs/DiagnosticReports/host*')):
        print(f'\n--- {path}\n' + open(path, errors='replace').read()[:7000])
    run('xcrun', 'simctl', 'shutdown', device, check=False)
    print('\nFailed: ' + ', '.join(failed) if failed else '\nAll rounds passed')
    sys.exit(bool(failed))


main()
