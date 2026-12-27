"""Check the complete PlatformIO library inventory after a room station build."""

import argparse
import configparser
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parents[1]


def package_metadata(directory):
    """Read the metadata location used for registry and Git packages."""
    metadata = next(
        (path for path in (directory / '.git/.piopm', directory / '.piopm') if path.is_file()),
        None,
    )
    if metadata is None:
        raise ValueError(f'Missing package metadata: {directory}')
    return json.loads(metadata.read_text())


def _git_package_revision(actual, version):
    prefix = f'{version}+sha.'
    revision = actual.removeprefix(prefix)
    return revision if actual.startswith(prefix) and len(revision) >= 7 else None


def verify_xiao_toolchain(core_directory, target):
    """Check installed source pins and the reviewed board/peripheral definitions."""
    def find_package(storage, name, version, uri=None):
        matches = []
        for directory in storage.glob(f'{name}*'):
            if not directory.is_dir():
                continue
            item = package_metadata(directory)
            spec = item.get('spec') or {}
            if item['name'] != name or spec.get('uri') != uri:
                continue
            actual = item['version']
            if uri is None:
                correct = actual == version and spec.get('owner') == 'platformio'
            else:
                revision = _git_package_revision(actual, version)
                correct = revision is not None and uri.rsplit('#', 1)[1].startswith(revision)
            if correct:
                matches.append(directory)
        if len(matches) != 1:
            raise ValueError(f'Expected one installed {name} at {uri or version}: {matches}')
        return matches[0]

    source = target['platform']
    platform = find_package(core_directory / 'platforms', 'SeeedStudio', source['version'],
                            f"git+{source['url']}#{source['commit']}")
    source = target['core']
    core = find_package(core_directory / 'packages', 'framework-arduinoadafruitnrf52',
                        source['version'], f"git+{source['url']}#{source['commit']}")
    for name, version in target['platform_packages'].items():
        if not version.startswith('https://'):
            find_package(core_directory / 'packages', name.split('/', 1)[1], version)
    sources = {core / path: digest for path, digest in target['source_sha256'].items()}
    sources[platform / 'boards' / f"{target['board']}.json"] = (
        target['platform']['board_manifest_sha256'])
    for path, expected in sources.items():
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f'Changed XIAO board/peripheral source: {path}')
    return core


def install_transitives(environments, lock, *, core_dir=None):
    """Install the audited registry versions before recursive dependency resolution."""
    versions = lock['transitive_libraries']
    owners = lock['transitive_registry_owners']
    if owners.keys() != versions.keys():
        raise ValueError('Registry owners must cover every locked transitive library')
    command = [
        'uvx', '--from', f"platformio=={lock['platformio']}", 'pio', 'pkg', 'install',
        '-d', str(CODE / 'firmware/room_station'), '--no-save', '--skip-dependencies',
    ]
    for environment in environments:
        command.extend(['-e', environment])
    for name, version in versions.items():
        command.extend(['-l', f'{owners[name]}/{name}@{version}'])
    env = (None if core_dir is None
           else {**os.environ, 'PLATFORMIO_CORE_DIR': str(core_dir)})
    subprocess.run(command, check=True, env=env)


class MissingPinnedLibrariesError(ValueError):
    """A resolved inventory does not yet contain every locked library."""


def verify_inventory(directory, lock):
    """Fail on missing, duplicate, unexpected or differently resolved libraries."""
    expected = lock['direct_libraries'] | lock['transitive_libraries']
    owners = lock.get('transitive_registry_owners') or {}
    if owners.keys() != lock['transitive_libraries'].keys():
        raise ValueError('Registry owners must cover every locked transitive library')
    seen = set()
    for package in sorted(directory.iterdir()):
        if not package.is_dir():
            continue
        item = package_metadata(package)
        name = item['name']
        if name in seen or name not in expected:
            raise ValueError(f'Duplicate or unexpected library: {name}')
        seen.add(name)
        pinned = expected[name]
        if isinstance(pinned, dict):
            uri = f"git+{pinned['url']}#{pinned['commit']}"
            revision = _git_package_revision(item['version'], pinned['version'])
            if ((item.get('spec') or {}).get('uri') != uri
                    or revision is None or not pinned['commit'].startswith(revision)):
                raise ValueError(f'Incorrect Git source or revision for {name}: {item}')
        else:
            actual_owner = (item.get('spec') or {}).get('owner')
            expected_owner = owners[name]
            if item['version'] != pinned or actual_owner != expected_owner:
                raise ValueError(
                    f"Incorrect registry metadata for {name}: "
                    f"{actual_owner}/{item['version']} != {expected_owner}/{pinned}"
                )
    if seen != expected.keys():
        raise MissingPinnedLibrariesError(f'Missing libraries: {sorted(expected.keys() - seen)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--install-transitives', action='store_true',
                      help='Install locked dependencies before the build, without verification')
    mode.add_argument('--verify-adapted-drivers', action='store_true',
                      help='After the build, also check adapted drivers against each selected core')
    parser.add_argument(
        '--core-dir', type=Path,
        help='PlatformIO Core directory for preinstall and verification',
    )
    parser.add_argument('environment', nargs='+')
    args = parser.parse_args()
    lock = json.loads((CODE / 'toolchain-lock.json').read_text())['room_station']
    if args.install_transitives:
        install_transitives(args.environment, lock, core_dir=args.core_dir)
        return
    core_dir = args.core_dir or Path(
        os.environ.get('PLATFORMIO_CORE_DIR', Path.home() / '.platformio'),
    )
    guidance = (
        'Follow the locked preinstall and build steps in '
        'code/firmware/room_station/README.md.'
    )
    for environment in args.environment:
        directory = CODE / 'firmware/room_station/.pio/libdeps' / environment
        named_profile = environment.isascii() and environment.isidentifier()
        try:
            verify_inventory(directory, lock)
        except FileNotFoundError as exc:
            if exc.filename != str(directory):
                raise
            profiles = configparser.ConfigParser(interpolation=None)
            try:
                ini = CODE / 'firmware/room_station/platformio.ini'
                profiles.read_string(ini.read_text(encoding='utf-8'))
            except (OSError, configparser.Error, UnicodeError):
                profiles.clear()
            if named_profile and f'env:{environment}' in profiles:
                guidance += (
                    " After preinstall, build from the repository root: "
                    f"uvx --from platformio=={lock['platformio']} "
                    f"pio run -d code/firmware/room_station -e {environment}"
                )
            parser.exit(1, f'Room station dependency inventory is missing. {guidance}\n')
        except MissingPinnedLibrariesError as exc:
            profile = f' for {environment}' if named_profile else ''
            parser.exit(1, f'Room station dependency inventory is incomplete{profile}. '
                           f'{exc}. {guidance}\n')
        print(f'Room station library inventory verified: {environment}')
    xiao_core = None
    if any(environment.startswith('xiao_nrf52840_room_') for environment in args.environment):
        xiao_core = verify_xiao_toolchain(core_dir, lock['xiao_nrf52840'])
        print('XIAO source pins, compiler/CMSIS and board/peripheral definitions verified')
    if args.verify_adapted_drivers:
        for environment in args.environment:
            core = (xiao_core if environment.startswith('xiao_nrf52840_room_') else
                    core_dir / 'packages/framework-arduinoadafruitnrf52')
            subprocess.run([
                sys.executable, str(CODE / 'firmware/room_station/verify_adapted_drivers.py'),
                '--framework', str(core), '--environment', environment,
            ], check=True)
            print(f'Room station adapted drivers verified: {environment} ({core})')


if __name__ == '__main__':
    main()
