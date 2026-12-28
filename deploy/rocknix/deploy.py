# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Build locally; apply or roll back explicitly over already pinned SSH. Never launch the app.

The ZIP is the one that everybody gets: a port to be unzipped into `ports` or put into PortMaster's autoinstall, what
the app itself receives as an update, and what is sent from here.
"""

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'rocknix'))
from dm_release import APP, ENTRY, FOLDER, MANIFEST, Package, sha256  # noqa: E402
TAG = 'cpython-314'  # /usr/bin/python3 on the handheld (ROCKNIX, Python 3.14).
# Checked hash-based bytecode: the card resets mtimes on extraction, and the import system still
# hashes each source, so a .pyc never stands in for other code. KISEKI.sh runs python3 -B, which
# reads these but never writes into the stored release.
COMPILE = '''import json, py_compile, sys
mode = py_compile.PycInvalidationMode[sys.argv[1]]
for source, name, out in json.load(sys.stdin):
    py_compile.compile(source, out, name, doraise=True, invalidation_mode=mode)
'''


def members(root):
    """The files of a release: the folder `kiseki` of the ZIP."""
    # Do not package the operator's settings, sessions, credentials or local dependencies.
    here = root / 'deploy/rocknix'
    yield 'KISEKI.sh', here / 'KISEKI.sh'
    yield 'start.sh', here / 'start.sh'
    if (here / 'runtime').exists():  # Without it a release runs on the system's Python.
        yield 'runtime', here / 'runtime'
        if (here / 'sources.json').exists():
            yield 'sources.json', here / 'sources.json'  # Which source archives belong to it.
    yield 'targets.json', here / 'targets.json'
    yield 'licenses/GPL-3.0.txt', root / 'LICENSE'
    yield 'licenses/NOTICE.txt', root / 'NOTICE'
    for name in ('README.md', 'gameinfo.xml', 'screenshot.png'):
        yield name, here / 'port' / name
    for directory, patterns in (
        ('rocknix', ('*.py', 'courses.json', 'cameras.json', 'cameras-own.json', 'cameras-removed.json', 'passes.json',
                     'data.json', 'splash*.png', 'update-*.pem')),
        ('rocknix/fonts', ('*.ttf', '*.otf', '*.txt')),
        ('src/glt', ('*.py', '*.html', '*.js')),
    ):
        for pattern in patterns:
            for path in sorted((root / directory).glob(pattern)):
                if not path.name.startswith(('test_', '.')):
                    yield path.relative_to(root).as_posix(), path


def bytecode(files, folder, checked=True):
    """Compile every packaged module with the handheld's Python version, so launch skips it."""
    if sys.implementation.cache_tag != TAG:
        raise ValueError(f'Build with the handheld Python ({TAG}), not {sys.implementation.cache_tag}')
    compiled = {}
    for name, path in files.items():
        if name.endswith('.py'):
            module = Path(name)
            compiled[module.parent.joinpath('__pycache__', f'{module.stem}.{TAG}.pyc').as_posix()] = path, name
    jobs = [(str(path), name, str(folder / pyc)) for pyc, (path, name) in compiled.items()]
    # Isolated: no PYTHONOPTIMIZE or similar from the developer's shell changes the release digest. Nor does whether the
    # library of this Python has bytecode of its own, which changes what marshal shares in the result: none is read.
    subprocess.run([sys.executable, '-I', '-S', '-B', '-X', f'pycache_prefix={folder / "none"}', '-c', COMPILE,
                    'CHECKED_HASH' if checked else 'UNCHECKED_HASH'], input=json.dumps(jobs).encode(), check=True)
    return {pyc: folder / pyc for pyc in compiled}


def build(root, output):
    root = root.resolve(strict=True)
    files = dict(members(root))
    for required in (*APP, 'rocknix/splash.png', 'rocknix/splash-update.png'):
        if required not in files:
            raise ValueError(f'Missing {required}')
    port = {name: root / 'deploy/rocknix/port' / name for name in (ENTRY, 'port.json')}
    for path in (*files.values(), *port.values()):
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError('Package inputs must be regular files without symlinks')
    with tempfile.TemporaryDirectory() as folder:
        files |= bytecode(files, Path(folder))
        manifest = ''.join(f'{sha256(path)}  {name}\n' for name, path in sorted(files.items()))
        entries = {FOLDER + name: path.read_bytes() for name, path in files.items()} | {
            FOLDER + MANIFEST: manifest.encode('ascii'), FOLDER + 'port.json': port['port.json'].read_bytes(),
            ENTRY: port[ENTRY].read_bytes()}
    with output.open('xb') as raw, zipfile.ZipFile(raw, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as package:
        for name, data in sorted(entries.items()):
            info = zipfile.ZipInfo(name)  # Dated 1980-01-01: the same bytes from the same commit.
            info.create_system, info.external_attr = 3, 0o100644 << 16
            package.writestr(info, data, zipfile.ZIP_DEFLATED, 9)
    with output.open('rb') as stream:
        Package(stream)  # As the handheld will read it.
    return sha256(output)


def remote(args):
    if not all(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]*', x) for x in (args.host, args.host_key_alias)):
        raise ValueError('Expected host and trusted host key alias, not SSH options')
    if args.action == 'install' and sha256(args.archive) != args.digest:
        raise ValueError('Local archive digest differs from the approved release')
    archives = [args.archive, *([args.runtime] if args.runtime else [])] if args.action == 'install' else []
    shared, script = (HERE.parents[1] / 'rocknix/dm_release.py').read_bytes(), (HERE / 'target.py').read_bytes()
    # Fixed-length framing: all target code and archive bytes stay off the command line.
    loader = ('import sys,types;read=sys.stdin.buffer.read;shared=sys.modules["dm_release"]=types.ModuleType("dm_release");'
              f'exec(compile(read({len(shared)}),"dm_release.py","exec"),shared.__dict__);'
              f'exec(compile(read({len(script)}),"target.py","exec"))')
    parts = [word for i, archive in enumerate(archives)
             for word in ([sha256(archive)] if i else []) + [str(archive.stat().st_size)]]
    command = shlex.join(['/usr/bin/python3', '-IBS', '-c', loader, args.action, args.digest, *parts])
    options = ['StrictHostKeyChecking=yes', 'BatchMode=yes', 'UpdateHostKeys=no', 'ConnectTimeout=5',
               'ConnectionAttempts=1', 'ServerAliveInterval=5', 'ServerAliveCountMax=2', 'ControlPath=none',
               'ProxyJump=none', 'ProxyCommand=none', f'HostKeyAlias={args.host_key_alias}', f'HostName={args.host}']
    with subprocess.Popen(['ssh', '-T', *('-o' + option for option in options), 'root@' + args.host, command],
                          stdin=subprocess.PIPE) as ssh:
        with ssh.stdin as stream:
            stream.write(shared + script)
            for path in archives:
                with path.open('rb') as archive:
                    shutil.copyfileobj(archive, stream)
        return ssh.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('build', help=f'run with the handheld Python ({TAG})').add_argument(
        'archive', type=Path, help='new .zip file outside the checkout')
    for name in ('install', 'rollback'):
        action = actions.add_parser(name)
        action.add_argument('--host', required=True)
        action.add_argument('--host-key-alias', required=True, help='already verified in known_hosts')
        if name == 'install':
            action.add_argument('archive', type=Path)
            action.add_argument('--runtime', type=Path, help='image of the runtime (runtime.py), if it is not there yet')
        action.add_argument('digest', help='approved archive SHA-256' if name == 'install' else 'backup ID')
    args = parser.parse_args()
    if args.action == 'build':
        print(build(HERE.parents[1], args.archive))
        return 0
    return remote(args)


if __name__ == '__main__':
    raise SystemExit(main())
