# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Tiny non-runnable wheel structures. No downloads, installations or imports."""

import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile, ZipInfo

from glt.bundle import build, verify
from glt.recording import RecordingError


PURE = 'py3-none-any'
ARM = 'cp314-cp314-manylinux_2_17_aarch64.manylinux2014_aarch64'
ELF = b'\x7fELF\x02\x01\x01' + bytes(9) + b'\x03\x00\xb7\x00' + bytes(44)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def wheel(root, name='glt_telemetry', version='0.1.0.dev0', tag=PURE, *, extra=None, requires='',
          header_tag=None, metadata_name=None, member_link=None, stale_record=False, python='>=3.11', elf=ELF):
    filename = root / f'{name}-{version}-{tag}.whl'
    info = f'{name}-{version}.dist-info'
    tag_head, platforms = (header_tag or tag).rsplit('-', 1)
    tags = ''.join(f'Tag: {tag_head}-{plat}\n' for plat in platforms.split('.'))
    pkg = {'glt_telemetry': 'glt', 'pygame_ce': 'pygame'}.get(name, name)
    payload = {
        f'{pkg}/__init__.py': b'raise RuntimeError("never import")',
        f'{info}/METADATA': (f'Metadata-Version: 2.4\nName: {metadata_name or name.replace("_", "-")}\n'
                             f'Version: {version}\nRequires-Python: {python}\n{requires}\n').encode(),
        f'{info}/WHEEL': (f'Wheel-Version: 1.0\nRoot-Is-Purelib: {str(tag == PURE).lower()}\n{tags}').encode(),
    }
    if pkg == 'glt':
        payload['glt/__main__.py'] = b'# offline\n'
    elif elf is not None:
        payload[f'{pkg}/native.cpython-314-aarch64-linux-gnu.so'] = elf
    payload.update(extra or {})
    record = io.StringIO()
    writer = csv.writer(record)
    for key, raw in payload.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode().rstrip('=')
        writer.writerow([key, 'sha256=' + digest, len(raw)])
    writer.writerow([f'{info}/RECORD', '', ''])
    payload[f'{info}/RECORD'] = record.getvalue().encode()
    if stale_record:
        payload[f'{pkg}/__init__.py'] = b'changed after RECORD'
    with ZipFile(filename, 'w') as z:
        for key, raw in payload.items():
            entry = ZipInfo(key)
            if key == member_link:
                entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(entry, raw)
    filename.chmod(0o600)
    return filename, sha(filename)


class BundleTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.out = self.root / 'candidate'
        self.glt = wheel(self.root)

    def native(self, **options):
        return [self.glt, wheel(self.root, 'pygame_ce', '2.5.6', ARM),
                wheel(self.root, 'dbus_fast', '5.1.0', ARM, **options)]

    def test_exact_private_rehearsal_only_named_wheels_and_external_manifest_pin(self):
        (self.root / 'private.sqlite3').write_bytes(b'never copy me')
        (self.root / '.env').write_text('never copy me')
        result = build(self.out, 'developer', [self.glt])
        manifest = self.out / 'manifest.json'
        self.assertEqual(result['manifest_sha256'], sha(manifest))
        self.assertEqual(result['decision'], 'HOLD')
        self.assertIn('approval', result['pending'])
        self.assertIn('backup_restore', result['pending'])
        self.assertIn('measurements', result['pending'])
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        self.assertEqual(set(self.out.iterdir()), {manifest, self.out / self.glt[0].name})
        for file in self.out.iterdir():
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        data = json.loads(manifest.read_text())
        self.assertEqual(data['target'], 'developer')
        self.assertEqual(data['wheels'][0]['sha256'], self.glt[1])
        self.assertNotIn(str(self.root), manifest.read_text())
        self.assertEqual(verify(self.out, 'developer', sha(manifest)), result)
        for target, pin in [('rocknix', sha(manifest)), ('developer', '0' * 64)]:
            with self.assertRaises(ValueError):
                verify(self.out, target, pin)

    def test_pinned_native_closure_order_independent_and_target_not_host(self):
        pins = self.native(requires='Requires-Dist: orjson; extra == "fast"\n')
        result = build(self.out, 'rocknix', pins, dbus_version='5.1.0')
        backup = self.root / 'fallback'
        again = build(backup, 'rocknix', list(reversed(pins)), dbus_version='5.1.0')
        self.assertEqual(result, again)
        self.assertEqual(verify(backup, 'rocknix', result['manifest_sha256']), result)
        data = json.loads((self.out / 'manifest.json').read_text())
        self.assertEqual([r['name'] for r in data['wheels']], ['dbus-fast', 'glt-telemetry', 'pygame-ce'])
        self.assertIn('cp314', str(data))
        self.assertIn('aarch64', str(data))
        self.assertEqual(result['decision'], 'HOLD')

    def test_requires_reviewed_exact_hash_set_and_metadata(self):
        glt, pygame, dbus = self.native()
        for pins, version in [([glt], '5.1.0'), ([glt, pygame], '5.1.0'), ([glt, dbus], '5.1.0'),
                              ([glt, pygame, dbus], None), ([glt, pygame, dbus], '5.2.0'),
                              ([glt, pygame, dbus, dbus], '5.1.0'),
                              ([glt, pygame, (dbus[0], 'a' * 64)], '5.1.0'),
                              ([glt, wheel(self.root, 'pygame_ce', '2.5.5', ARM), dbus], '5.1.0'),
                              ([glt, pygame, wheel(self.root, 'dbus_fast', '4.0.0', ARM)], '4.0.0')]:
            with self.subTest(version=version), self.assertRaises(ValueError):
                build(self.out, 'rocknix', pins, dbus_version=version)
            self.assertFalse(self.out.exists())
        for options in ({'requires': 'Requires-Dist: another-package>=1\n'},
                        {'requires': 'Requires-Dist: hidden; extra == "test" or python_version >= "3.14"\n'},
                        {'metadata_name': 'other'}, {'python': '>=3.15'}, {'header_tag': PURE}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                build(self.out, 'rocknix', self.native(**options), dbus_version='5.1.0')
            self.assertFalse(self.out.exists())

    def test_vendor_assets_are_scoped_not_a_general_archive_or_html_exception(self):
        pins = self.native()
        examples = {'pygame/examples/README.rst': b'documentation', 'pygame/examples/data/house_lo.opus': b'audio',
                    'pygame/examples/data/purple.qoi': b'image', 'pygame/tests/fixtures/fonts/PyGameMono.sfd': b'font'}
        for path in ('pygame/docs/generated/other.html', 'pygame/docs/generated/_static/legacy_logos.zip',
                     'pygame/docs/generated/_static/private.zip', 'pygame/examples/data/other.opus',
                     'pygame/private.zip', 'pygame/private.html'):
            with self.subTest(path=path):
                pins[1] = wheel(self.root, 'pygame_ce', '2.5.6', ARM, extra=examples | {path: b'not reviewed'})
                with self.assertRaises(ValueError):
                    build(self.out, 'rocknix', pins, dbus_version='5.1.0')
        pins[1] = wheel(self.root, 'pygame_ce', '2.5.6', ARM, extra=examples)
        self.assertEqual(build(self.out, 'rocknix', pins, dbus_version='5.1.0')['decision'], 'HOLD')

    def test_native_abi_and_elf_are_checked_not_just_filenames(self):
        pins = self.native()
        for tag in ('cp313-cp313-manylinux2014_aarch64', 'cp314-cp314t-manylinux2014_aarch64',
                    'cp314-cp314-manylinux_2_28_x86_64', 'cp314-cp314-macosx_11_0_arm64', PURE):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                build(self.out, 'rocknix', [*pins[:2], wheel(self.root, 'dbus_fast', '5.1.0', tag)],
                      dbus_version='5.1.0')
        for elf in (None, b'not a shared object', ELF[:18] + b'\x3e\x00' + ELF[20:]):
            with self.assertRaises(ValueError):
                build(self.out, 'rocknix', self.native(elf=elf), dbus_version='5.1.0')

    def test_unsafe_unlisted_and_aliased_zip_members_rejected_even_with_matching_pin(self):
        for entry in ('../private', 'glt/../payload.py', 'glt//payload.py', '/glt/bad.py', 'glt\\x.py',
                      'glt/Private.sqlite3', 'glt/.env', 'glt/token.pem', 'glt/record.log', 'glt/bad.pth',
                      'glt/credentials.py', 'glt/private.js', 'glt/key.html', 'glt/tests.py',
                      'glt/__INIT__.py', 'other/__init__.py', 'glt/__main__.py/child.py', 'README.md'):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                build(self.out, 'developer', [wheel(self.root, extra={entry: b'not released'})])
            self.assertFalse(self.out.exists())
        for options in ({'member_link': 'glt/__init__.py'}, {'stale_record': True}):
            with self.assertRaises(ValueError):
                build(self.out, 'developer', [wheel(self.root, **options)])

    def test_missing_extra_wrongly_pinned_or_replaced_artifact_rejected(self):
        pin = build(self.out, 'developer', [self.glt])['manifest_sha256']
        extra = self.out / '.env'
        extra.write_bytes(b'not a wheel')
        with self.assertRaises(ValueError):
            verify(self.out, 'developer', pin)
        extra.unlink()
        target = self.out / self.glt[0].name
        target.unlink()
        with self.assertRaises(ValueError):
            verify(self.out, 'developer', pin)
        target.symlink_to(self.glt[0])
        with self.assertRaises((RecordingError, ValueError)):
            verify(self.out, 'developer', pin)
        target.unlink()
        target.touch(mode=0o600)
        target.write_bytes(self.glt[0].read_bytes() + b'changed')
        with self.assertRaises(ValueError):
            verify(self.out, 'developer', pin)
        manifest = self.out / 'manifest.json'
        manifest.write_bytes(manifest.read_bytes().replace(self.glt[1].encode(), sha(target).encode()))
        with self.assertRaises(ValueError):
            verify(self.out, 'developer', pin)

    def test_manifest_cannot_redirect_verification_to_an_outside_file_even_if_rehashed(self):
        build(self.out, 'developer', [self.glt])
        manifest = self.out / 'manifest.json'
        entry = json.loads(manifest.read_text())
        entry['wheels'][0]['filename'] = '../' + self.glt[0].name
        manifest.write_text(json.dumps(entry))
        with self.assertRaises(ValueError):
            verify(self.out, 'developer', sha(manifest))

    def test_rejects_new_active_dependency_and_corrupt_pinned_metadata(self):
        for options in ({'requires': 'Requires-Dist: requests\\n'},
                        {'requires': 'Name: glt-telemetry\\n'},
                        {'requires': 'Requires-Dist: package; python_version < \"3.12\"\\n'}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                build(self.out, 'developer', [wheel(self.root, **options)])
            self.assertFalse(self.out.exists())

    def test_refuses_symlinks_hardlinks_and_existing_destinations(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises((RecordingError, ValueError)):
            build(self.out, 'developer', [(alias / self.glt[0].name, self.glt[1])])
        with self.assertRaises((RecordingError, ValueError)):
            build(alias / 'bundle', 'developer', [self.glt])
        link = self.root / 'second'
        link.hardlink_to(self.glt[0])
        with self.assertRaises((RecordingError, ValueError)):
            build(self.out, 'developer', [self.glt])
        link.unlink()
        self.out.mkdir(mode=0o700)
        with self.assertRaises((RecordingError, ValueError, FileExistsError)):
            build(self.out, 'developer', [self.glt])
        self.assertFalse(list(self.out.iterdir()))

    def test_cli_rehearsal_does_not_execute_the_wheel_and_preserves_metadata_privacy(self):
        args = [sys.executable, '-m', 'glt.bundle']
        built = subprocess.run([*args, 'build', '--target', 'developer', '--output', self.out,
                                '--wheel', *self.glt], capture_output=True, text=True, check=True)
        report = json.loads(built.stdout)
        check = subprocess.run([*args, 'verify', '--target', 'developer', '--bundle', self.out,
                                '--sha256', report['manifest_sha256']], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(check.stdout), report)
        bad = subprocess.run([*args, 'verify', '--target', 'developer', '--bundle', self.root / 'SECRET',
                              '--sha256', report['manifest_sha256']], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        self.assertNotIn('SECRET', bad.stderr)
        self.assertNotIn('Traceback', bad.stderr)
