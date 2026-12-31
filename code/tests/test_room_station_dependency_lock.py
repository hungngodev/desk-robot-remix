"""Ensure room station source pins and resolved dependencies cannot drift silently."""

import configparser
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, call

import pytest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / 'scripts'))
from verify_room_station_dependencies import (  # noqa: E402
    install_transitives,
    verify_inventory,
    verify_xiao_toolchain,
)

LOCK = json.loads((CODE / 'toolchain-lock.json').read_text())['room_station']


def test_room_station_source_pins():
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(CODE / 'firmware/room_station/platformio.ini')
    target = LOCK['xiao_nrf52840']
    assert ini['env']['platform'] == f"{target['platform']['url']}#{target['platform']['commit']}"
    assert ini['env']['board'] == target['board'] == 'seeed-xiao-afruitnrf52-nrf52840'
    assert ini['env']['framework'] == 'arduino'
    direct = LOCK['direct_libraries']
    assert all(re.fullmatch(r'[0-9a-f]{40}', item['commit']) for item in direct.values())
    assert set(ini['env']['lib_deps'].split()) == {
        f"{item['url']}#{item['commit']}" for item in direct.values()
    }
    assert len(ini['env']['lib_deps'].split()) == len(direct)
    assert not (direct.keys() & LOCK['transitive_libraries'].keys())
    assert {line.strip() for line in ini['env']['platform_packages'].splitlines() if line.strip()} == {
        f'{name} @ {version}' for name, version in target['platform_packages'].items()
    }
    assert not any(section.startswith('env:feather_') for section in ini.sections())


def test_xiao_station_target_pins():
    ini = configparser.ConfigParser(interpolation=configparser.ExtendedInterpolation())
    ini.read(CODE / 'firmware/room_station/platformio.ini')
    target = LOCK['xiao_nrf52840']
    assert re.fullmatch(r'[0-9a-f]{40}', target['platform']['commit'])
    assert re.fullmatch(r'[0-9a-f]{40}', target['core']['commit'])
    options = ini['env']
    assert options['platform'] == f"{target['platform']['url']}#{target['platform']['commit']}"
    assert options['board'] == target['board'] == 'seeed-xiao-afruitnrf52-nrf52840'
    assert options['framework'] == 'arduino'
    assert {line.strip() for line in options['platform_packages'].splitlines() if line.strip()} == {
        f'{name} @ {version}' for name, version in target['platform_packages'].items()
    }
    for profile in ('bench', 'full'):
        profile_options = ini[f'env:xiao_nrf52840_room_{profile}']
        assert not {'platform', 'board', 'framework', 'platform_packages', 'lib_deps'} & profile_options.keys()


def test_builder_guide_only_offers_installed_station_targets():
    station = CODE / 'firmware/room_station'
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(station / 'platformio.ini')
    targets = {s[4:] for s in ini.sections() if s.startswith('env:')}
    guide = (station / 'README.md').read_text()
    assert set(re.findall(r'\b\w+_nrf52840_room_\w+', guide)) == targets


def test_dock_source_pins():
    lock = json.loads((CODE / 'toolchain-lock.json').read_text())['dock']
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(CODE / 'firmware/dock/platformio.ini')
    assert ini['env']['platform'] == f"atmelavr@{lock['atmelavr']}"
    direct = lock['direct_libraries']
    assert all(re.fullmatch(r'[0-9a-f]{40}', item['commit']) for item in direct.values())
    assert set(ini['env']['lib_deps'].split()) == {
        f"{item['url']}#{item['commit']}" for item in direct.values()
    }


@pytest.mark.parametrize('fault', ['none', 'revision', 'compiler', 'source', 'board'])
def test_xiao_resolved_toolchain(tmp_path, fault):
    target = copy.deepcopy(LOCK['xiao_nrf52840'])
    xiao_core = tmp_path / 'packages/framework-arduinoadafruitnrf52@src-reviewed'
    for storage, name, source in [
        ('platforms', 'SeeedStudio', target['platform']),
        ('packages', 'framework-arduinoadafruitnrf52', target['core']),
    ]:
        directory = xiao_core if storage == 'packages' else tmp_path / storage / name
        directory.mkdir(parents=True)
        metadata = {'name': name, 'version': f"{source['version']}+sha.{source['commit'][:8]}",
                    'spec': {'uri': f"git+{source['url']}#{source['commit']}"}}
        if fault == 'revision' and storage == 'packages':
            metadata['spec']['uri'] = f"git+{source['url']}#main"
        (directory / '.piopm').write_text(json.dumps(metadata))
    for name, version in target['platform_packages'].items():
        if version.startswith('https://'):
            continue
        directory = tmp_path / 'packages' / name.split('/', 1)[1]
        directory.mkdir()
        if fault == 'compiler' and 'toolchain-' in name:
            version = '99.0.0'
        (directory / '.piopm').write_text(json.dumps({
            'name': directory.name, 'version': version, 'spec': {'owner': 'platformio'},
        }))
    legacy = tmp_path / 'packages/framework-arduinoadafruitnrf52'
    legacy.mkdir()
    (legacy / '.piopm').write_text(json.dumps({
        'name': legacy.name, 'version': '1.10601.0', 'spec': {'owner': 'platformio'},
    }))
    paths = {xiao_core / path: path
             for path in target['source_sha256']}
    for path, relative in paths.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('reviewed source')
        target['source_sha256'][relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    board = tmp_path / 'platforms/SeeedStudio/boards' / f"{target['board']}.json"
    board.parent.mkdir()
    board.write_text('reviewed board')
    target['platform']['board_manifest_sha256'] = hashlib.sha256(board.read_bytes()).hexdigest()
    if fault == 'source':
        next(iter(paths)).write_text('unexpected source')
    elif fault == 'board':
        board.write_text('unexpected board')
    if fault == 'none':
        assert verify_xiao_toolchain(tmp_path, target) == xiao_core
    else:
        with pytest.raises(ValueError):
            verify_xiao_toolchain(tmp_path, target)


def _locked_inventory_packages(lock):
    owners = lock['transitive_registry_owners']
    assert owners.keys() == lock['transitive_libraries'].keys()
    packages = []
    for name, item in lock['direct_libraries'].items():
        packages.append({
            'name': name,
            'version': f"{item['version']}+sha.{item['commit'][:7]}",
            'spec': {'uri': f"git+{item['url']}#{item['commit']}"},
        })
    packages.extend(
        {'name': name, 'version': version, 'spec': {'owner': owners[name]}}
        for name, version in lock['transitive_libraries'].items()
    )
    return packages


@pytest.mark.parametrize(
    'fault',
    [
        'none', 'missing', 'extra', 'duplicate', 'version',
        'uri', 'sha', 'owner', 'missing_owner_spec', 'lock_owner_missing',
    ],
)
def test_room_station_resolved_inventory(tmp_path, fault):
    lock = copy.deepcopy(LOCK)
    packages = _locked_inventory_packages(lock)
    if fault == 'missing':
        packages.pop()
    elif fault == 'extra':
        packages.append({'name': 'Unexpected', 'version': '1.0.0'})
    elif fault == 'duplicate':
        packages.append(packages[0])
    elif fault == 'version':
        packages[-1]['version'] = '99.0.0'
    elif fault == 'uri':
        packages[0]['spec']['uri'] = 'git+https://example.com/wrong.git#main'
    elif fault == 'sha':
        packages[0]['version'] = '1.1.0+sha.0000000'
    elif fault == 'owner':
        packages[-1]['spec']['owner'] = 'wrong-owner'
    elif fault == 'missing_owner_spec':
        packages[-1].pop('spec', None)
    elif fault == 'lock_owner_missing':
        lock['transitive_registry_owners'].pop(next(iter(lock['transitive_registry_owners'])))
    for index, item in enumerate(packages):
        package = tmp_path / str(index)
        package.mkdir()
        (package / '.piopm').write_text(json.dumps(item))
    if fault == 'none':
        verify_inventory(tmp_path, lock)
    else:
        with pytest.raises(ValueError):
            verify_inventory(tmp_path, lock)
    if fault == 'lock_owner_missing':
        with pytest.raises(ValueError, match='Registry owners'):
            install_transitives(['xiao_nrf52840_room_full'], lock)


def test_room_station_notice_inventory():
    direct = LOCK['direct_libraries']
    for item in direct.values():
        base = f"{item['url'].removesuffix('.git')}/blob/{item['commit']}/"
        assert all(url.startswith(base) for url in [item['notice'], *item.get('additional_notices', [])])
    notices = LOCK['transitive_notice_sources']
    assert notices.keys() == LOCK['transitive_libraries'].keys()
    assert all(re.fullmatch(r'https://github\.com/[^/]+/[^/]+/blob/[0-9a-f]{40}/.+', url)
               for url in notices.values())


def test_room_station_cli_keeps_preinstall_separate_from_verification(tmp_path, monkeypatch, capsys):
    import verify_room_station_dependencies as station

    ini = configparser.ConfigParser(interpolation=None)
    ini.read(CODE / 'firmware/room_station/platformio.ini')
    envs = [s.removeprefix('env:') for s in ini.sections() if s.startswith('env:')]
    install, verify = '--install-transitives', '--verify-adapted-drivers'
    calls = Mock()
    calls.core.return_value = tmp_path / 'xiao'
    monkeypatch.setattr(station, 'install_transitives', calls.install)
    monkeypatch.setattr(station, 'verify_inventory', calls.inventory)
    monkeypatch.setattr(station, 'verify_xiao_toolchain', calls.core)
    monkeypatch.setattr(subprocess, 'run', calls.driver)

    def run(*flags):
        calls.reset_mock()
        monkeypatch.setattr(sys, 'argv', ['verify', '--core-dir', str(tmp_path), *flags, *envs])
        station.main()

    for flags in ((install, verify), (verify, install)):
        with pytest.raises(SystemExit) as exc:
            run(*flags)
        assert exc.value.code == 2 and not calls.mock_calls
    with pytest.raises(SystemExit) as exc:
        run('--help')
    assert exc.value.code == 0 and not calls.mock_calls
    help_text = capsys.readouterr().out.lower()
    assert 'before' in help_text and 'after' in help_text

    run(install)
    assert calls.mock_calls == [call.install(envs, LOCK, core_dir=tmp_path)]
    run()
    inventory = CODE / 'firmware/room_station/.pio/libdeps'
    expected = [call.inventory(inventory / env, LOCK) for env in envs]
    expected.append(call.core(tmp_path, LOCK['xiao_nrf52840']))
    assert calls.mock_calls == expected
    run(verify)
    for env in envs:
        core = (tmp_path / 'xiao' if env.startswith('xiao_') else
                tmp_path / 'packages/framework-arduinoadafruitnrf52')
        expected.append(call.driver([
            sys.executable, str(CODE / 'firmware/room_station/verify_adapted_drivers.py'),
            '--framework', str(core), '--environment', env,
        ], check=True))
    assert calls.mock_calls == expected


@pytest.mark.parametrize(("environment", "known"), [
    ("xiao_nrf52840_room_bench", True),
    ("unknown_profile", False),
    ("private/path", False),
])
def test_room_station_cli_reports_missing_profile_inventory(
    tmp_path, monkeypatch, capsys, environment, known,
):
    import verify_room_station_dependencies as station

    (tmp_path / 'toolchain-lock.json').write_text(json.dumps({'room_station': LOCK}))
    ini = tmp_path / 'firmware/room_station/platformio.ini'
    ini.parent.mkdir(parents=True)
    ini.write_text('[env:xiao_nrf52840_room_bench]\n', encoding='utf-8')
    monkeypatch.setattr(station, 'CODE', tmp_path)
    monkeypatch.setattr(sys, 'argv', ['verify', '--verify-adapted-drivers', environment])
    with pytest.raises(SystemExit) as exc:
        station.main()
    assert exc.value.code == 1
    out, err = capsys.readouterr()
    assert not out
    assert str(tmp_path) not in err
    expected = (
        "Room station dependency inventory is missing. "
        "Follow the locked preinstall and build steps in code/firmware/room_station/README.md."
    )
    if known:
        expected += (
            " After preinstall, build from the repository root: "
            f"uvx --from platformio=={LOCK['platformio']} "
            f"pio run -d code/firmware/room_station -e {environment}"
        )
    assert err == expected + '\n'


def test_room_station_cli_names_incomplete_inventory(tmp_path):
    script = tmp_path / 'scripts/verify_room_station_dependencies.py'
    script.parent.mkdir()
    script.write_bytes((CODE / 'scripts' / script.name).read_bytes())
    (tmp_path / 'toolchain-lock.json').write_text(json.dumps({'room_station': LOCK}))
    root = tmp_path / 'firmware/room_station/.pio/libdeps'
    complete, incomplete = 'xiao_nrf52840_room_bench', 'xiao_nrf52840_room_full'
    packages = _locked_inventory_packages(LOCK)
    for name, inventory in ((complete, packages), (incomplete, packages[:-1])):
        for index, item in enumerate(inventory):
            directory = root / name / str(index)
            directory.mkdir(parents=True)
            (directory / '.piopm').write_text(json.dumps(item), encoding='utf-8')

    result = subprocess.run(
        [sys.executable, str(script), complete, incomplete],
        capture_output=True, text=True, timeout=10,
    )

    assert result.returncode == 1
    assert result.stdout.splitlines() == [f'Room station library inventory verified: {complete}']
    assert result.stderr == (
        f'Room station dependency inventory is incomplete for {incomplete}. '
        f'Missing libraries: {[packages[-1]["name"]]}. '
        'Follow the locked preinstall and build steps in code/firmware/room_station/README.md.\n'
    )


@pytest.mark.parametrize("explicit", [False, True], ids=["inherit", "override"])
@pytest.mark.parametrize("ambient", [False, True], ids=["unset", "ambient"])
def test_room_station_preinstall_uses_selected_core_directory(
    tmp_path, monkeypatch, explicit, ambient,
):
    import verify_room_station_dependencies as station

    requested = str(tmp_path / 'alternate core')
    inherited = str(tmp_path / 'existing core') if ambient else None
    if inherited is None:
        monkeypatch.delenv('PLATFORMIO_CORE_DIR', raising=False)
    else:
        monkeypatch.setenv('PLATFORMIO_CORE_DIR', inherited)
    monkeypatch.setenv('ROOM_STATION_ENV_SENTINEL', 'inherited')
    run = Mock()
    monkeypatch.setattr(subprocess, 'run', run)
    args = ['verify', '--install-transitives', 'xiao_nrf52840_room_bench']
    if explicit:
        args.extend(['--core-dir', requested])
    monkeypatch.setattr(sys, 'argv', args)

    station.main()

    assert run.call_count == 1
    command = run.call_args.args[0]
    assert command[:6] == ['uvx', '--from', f"platformio=={LOCK['platformio']}",
                           'pio', 'pkg', 'install']
    assert run.call_args.kwargs['check'] is True
    child_env = run.call_args.kwargs.get('env')
    if explicit:
        assert child_env is not None
        assert child_env['PLATFORMIO_CORE_DIR'] == requested
        assert child_env['ROOM_STATION_ENV_SENTINEL'] == 'inherited'
    else:
        assert child_env is None
    assert os.getenv('PLATFORMIO_CORE_DIR') == inherited


def test_room_station_preinstalls_exact_transitives(monkeypatch):
    run = Mock()
    monkeypatch.setattr(subprocess, 'run', run)
    environments = ['xiao_nrf52840_room_bench', 'xiao_nrf52840_room_full']
    install_transitives(environments, LOCK)
    run.assert_called_once()
    (command,), kwargs = run.call_args
    assert kwargs == {'check': True, 'env': None}
    assert command[:6] == ['uvx', '--from', f"platformio=={LOCK['platformio']}", 'pio', 'pkg', 'install']
    assert '--no-save' in command and '--skip-dependencies' in command
    assert [command[i + 1] for i, arg in enumerate(command) if arg == '-e'] == environments
    specs = [command[i + 1] for i, arg in enumerate(command) if arg == '-l']
    owners = LOCK['transitive_registry_owners']
    versions = LOCK['transitive_libraries']
    assert owners.keys() == versions.keys()
    assert len(specs) == len(versions)
    assert set(specs) == {f'{owners[name]}/{name}@{version}' for name, version in versions.items()}


def test_room_station_preinstall_requires_complete_owners(monkeypatch):
    run = Mock()
    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(ValueError, match='Registry owners'):
        install_transitives(['bench'], {**LOCK, 'transitive_registry_owners': {}})
    run.assert_not_called()


def test_room_station_root_lgpl_notice_matches_lock():
    root = CODE.parent
    notices = (root / 'THIRD_PARTY_NOTICES.md').read_text()
    assert 'ld2410' not in LOCK['direct_libraries']
    assert 'ncmreynolds/ld2410' in notices
    assert 'no longer compiles or links' in notices
    assert '(code/toolchain-lock.json)' in notices
    assert '(docs/licenses/ld2410-LGPL-2.1.txt)' in notices
    assert (root / 'docs/licenses/ld2410-LGPL-2.1.txt').is_file()
