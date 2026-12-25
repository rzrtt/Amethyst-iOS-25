"""Downloads Minecraft the way the launcher does, into the same folders."""

import concurrent.futures
import hashlib
import json
import os
import time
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
