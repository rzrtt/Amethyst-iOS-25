"""Downloads Minecraft the way the launcher does, into the same folders."""

import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request

VERSION = os.environ.get('MINECRAFT_VERSION') or '26.4.1'
MANIFEST = 'https://piston-meta.mojang.com/mc/game/version_manifest_v2.json'
ASSETS = 'https://resources.download.minecraft.net/'
FABRIC = 'https://meta.fabricmc.net/v2/versions/loader/{}/{}/profile/json'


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


def is_for(library, system):
    rules = library.get('rules')
    return not rules or any(rule['action'] == 'allow' and rule.get('os', {}).get('name', system) == system for rule in rules)


def download(directory, system, wanted=lambda name: True):
    """Returns the version file and the paths of the libraries for which wanted(name) is true, without sounds
    and music, which make up most of the assets"""
    with open(fetch(MANIFEST, f'{directory}/version_manifest.json')) as file:
        entry = next(version for version in json.load(file)['versions'] if version['id'] == VERSION)
    with open(fetch(entry['url'], f'{directory}/versions/{VERSION}/{VERSION}.json', entry['sha1'])) as file:
        version = json.load(file)

    client = version['downloads']['client']
    downloads = [(client['url'], f'{directory}/versions/{VERSION}/{VERSION}.jar', client['sha1'])]
    for library in version['libraries']:
        if is_for(library, system) and wanted(library['name']):
            artifact = library['downloads']['artifact']
            downloads.append((artifact['url'], f"{directory}/libraries/{artifact['path']}", artifact['sha1']))
    libraries = [path for _, path, _ in downloads]

    index = version['assetIndex']
    with open(fetch(index['url'], f"{directory}/assets/indexes/{index['id']}.json", index['sha1'])) as file:
        objects = json.load(file)['objects']
    for name, item in objects.items():
        if '/sounds/' not in name:
            path = f"{item['hash'][:2]}/{item['hash']}"
            downloads.append((ASSETS + path, f'{directory}/assets/objects/{path}', item['hash']))
    with concurrent.futures.ThreadPoolExecutor(32) as pool:
        list(pool.map(lambda item: fetch(*item), downloads))
    return version, libraries


def add_fabric(directory, loader):
    """Returns the profile file of the mod loader and the paths of its libraries"""
    with open(fetch(FABRIC.format(VERSION, loader), f'{directory}/fabric-{loader}-{VERSION}.json')) as file:
        profile = json.load(file)
    libraries = []
    for library in profile['libraries']:
        group, artifact, version = library['name'].split(':')
        path = f"{group.replace('.', '/')}/{artifact}/{version}/{artifact}-{version}.jar"
        libraries.append(fetch(library['url'] + path, f'{directory}/libraries/{path}', library.get('sha1')))
    return profile, libraries


def arguments(directory, version, game_directory):
    return ['--username', 'Tester', '--version', VERSION, '--gameDir', game_directory, '--assetsDir', f'{directory}/assets',
            '--assetIndex', version['assetIndex']['id'], '--uuid', '0' * 32, '--accessToken', '0', '--versionType', 'release']


class Game:
    """The game in a directory of its own. What takes the place of the launcher there reads the input from a pipe, one
    command per line."""

    def __init__(self, directory, options=()):
        self.directory = directory
        shutil.rmtree(directory, ignore_errors=True)
        os.makedirs(directory)
        with open(f'{directory}/options.txt', 'w') as file:
            file.write('\n'.join(['onboardAccessibility:false', 'guiScale:2', 'tutorialStep:none', 'pauseOnLostFocus:false',
                                  'soundCategory_master:0.0', *options]))
        for link in os.environ.get('MODS', '').split():
            fetch(link, f"{directory}/mods/{link.rsplit('/', 1)[-1]}")
        self.pipe_path = f'{directory}/pipe'
        os.mkfifo(self.pipe_path)
        self.log_path = f'{directory}/game.log'
        self.position = 0

    def add_shaderpack(self, link):
        """For Iris"""
        name = urllib.parse.unquote(link.rsplit('/', 1)[-1])
        fetch(link, f'{self.directory}/shaderpacks/{name}')
        os.makedirs(f'{self.directory}/config', exist_ok=True)
        with open(f'{self.directory}/config/iris.properties', 'w') as file:
            file.write(f'enableShaders=true\nshaderPack={name}\n')

    def start(self, command, environment=None):
        with open(self.log_path, 'w') as log:
            self.process = subprocess.Popen(command, cwd=self.directory, stdout=log, stderr=subprocess.STDOUT,
                                            env={**os.environ, **(environment or {})})
        # For reading as well, otherwise this waits forever if the game does not even start
        self.pipe = os.fdopen(os.open(self.pipe_path, os.O_RDWR), 'w', buffering=1)

    def send(self, *commands):
        for command in commands:
            self.pipe.write(command + '\n')
            time.sleep(0.15)

    def press(self, *keys):
        self.send(*[f'key {key} 1' for key in keys], *[f'key {key} 0' for key in reversed(keys)])

    def click(self, x, y):
        self.send(f'motion {x} {y}', 'button 1 1', 'button 1 0')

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

    def print_log(self, lines=120):
        with open(self.log_path, errors='replace') as log:
            print('--- end of the log\n' + ''.join(log.readlines()[-lines:]))
