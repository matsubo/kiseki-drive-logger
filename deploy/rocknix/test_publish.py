# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""publish.py, from a tree and keys made here."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import deploy
import publish


ROOT = deploy.HERE.parents[1]

class Tree(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get('RUNNER_TEMP'))  # There Docker's daemon sees it in CI.
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo, self.out = self.root / 'repo', self.root / 'out'
        shutil.copytree(ROOT, self.repo, ignore=shutil.ignore_patterns('.git', '__pycache__', '*.pem', 'runtime', '*.squashfs', 'node_modules'))
        self.keys, _ = publish.make_keys(self.root / 'secrets', self.repo / 'rocknix')

    def build(self, version, **files):
        """The ZIP of the tree with this version."""
        path = self.repo / 'rocknix/dm_version.py'
        text = path.read_text()
        path.write_text(text.replace(f"'{publish.about_of(text).version}'", f"'{version}'"))
        for name, data in files.items():
            (self.repo / 'rocknix' / f'{name}.py').write_text(data)
        archive = self.root / f'{version}.zip'
        archive.unlink(missing_ok=True)
        deploy.build(self.repo, archive)
        return archive


class Publishing(Tree):
    def test_the_sources_go_out_before_the_image_that_needs_them(self):
        image, folder = self.root / 'image', self.repo / 'deploy/rocknix'
        image.write_bytes(b'an image' * 9)
        (folder / 'runtime').write_text(f'{publish.sha256(image)} 72\n')
        recipe = json.loads((folder / 'sources.json').read_text())[1]
        elsewhere = {**recipe, 'file': 'a' * 64 + '.tar.gz', 'url': 'http://127.0.0.1/x.tar.gz'}
        del elsewhere['path']
        for source, refused in ((recipe, None), (elsewhere, 'https'), ({**recipe, 'path': '../../LICENSE'}, 'beside it'),
                                ({**recipe, 'file': 'a' * 64 + '.tar.gz'}, 'pinned'), ({**recipe, 'file': '../x.tar.gz'}, 'no such archive')):
            with self.subTest(refused):
                shutil.rmtree(self.out, ignore_errors=True)
                (folder / 'sources.json').write_text(json.dumps([source]))
                archive = self.build('1.0.0')
                if refused:
                    self.assertRaisesRegex(ValueError, refused, publish.release, archive, self.repo, image, self.keys[0], self.out)
                    self.assertFalse((self.out / 'v1/stable.json').exists())
                    continue
                names = publish.release(archive, self.repo, image, self.keys[0], self.out)
                self.assertEqual([names[0], names[2]], [f'v1/files/{recipe["file"]}', f'v1/files/{publish.sha256(image)}.squashfs'])
                self.assertEqual((self.out / names[0]).read_bytes(), (folder / recipe['path']).read_bytes())

    def test_a_source_comes_from_our_site_or_from_its_own_and_a_cut_is_no_fault_of_the_release(self):
        data = b'an archive' * 9
        one = {'as': 'x.tar.gz', 'file': hashlib.sha256(data).hexdigest() + '.tar.gz', 'size': 90, 'url': 'https://elsewhere.example/x'}
        for ours, theirs, end in ((data, None, None), (OSError(), data, None), (b'x' * 90, data, None), (data[:9], data, None),
                                  (OSError(), data[:9], OSError), (OSError(), b'x' * 90, ValueError), (OSError(), data + b'x', ValueError)):
            def answer(request, timeout):
                found = theirs if request.full_url == one['url'] else ours
                if isinstance(found, OSError):
                    raise found
                return io.BytesIO(found)
            with self.subTest(end=end), patch.object(publish, 'urlopen', answer):
                if end:
                    self.assertRaises(end, publish.bring, self.repo, one)
                else:
                    self.assertEqual(publish.bring(self.repo, one), data)

    def test_private_data_is_refused_and_nothing_is_written(self):
        archive = self.build('1.0.1', dm_other='WHO = "someone@example.com"\nWHERE = (35.123456, 139.654321)\n'
                                               'LOG = "/Users/someone/log"\nKEY = "krt_' + 'a' * 43 + '"\n')
        with self.assertRaises(ValueError) as refused:
            publish.release(archive, self.repo, None, self.keys[0], self.out)
        for what in ('mail address', 'position', 'folder of a person', 'token'):
            self.assertIn(f'rocknix/dm_other.py: {what}', str(refused.exception))
        self.assertNotIn('someone', str(refused.exception))  # It says where, not what.
        self.assertFalse(self.out.exists())
        with self.assertRaisesRegex(ValueError, 'keys already'):
            publish.make_keys(self.root / 'secrets')


class Repository(unittest.TestCase):
    @unittest.skipUnless((ROOT / '.git').exists(), 'not a checkout')
    def test_what_must_never_become_public_is_in_no_file(self):
        """Not everything that an archive may not hold: tests are full of addresses and positions that are made up."""
        never = {what: publish.PRIVATE[what] for what in ('private key', 'token', 'mail address')} | {
            'internal host': rb'\.(?:home\.arpa|cluster\.local|ts\.net)\b'}
        found = []
        for name in subprocess.run(['git', '-C', ROOT, 'ls-files', '-z'], check=True, capture_output=True, text=True).stdout.split('\0')[:-1]:
            data = (ROOT / name).read_bytes() if (ROOT / name).is_file() else b''
            data = b'' if b'\0' in data else data.replace(b'someone@example.com', b'')
            found += [f'{name}: {what}' for what, pattern in never.items() if re.search(pattern, data)]
        self.assertEqual(found, [])

    def test_the_address_of_this_repository_is_one(self):
        found = {re.search(r'https://github\.com/[\w-]+/kiseki[\w.-]*', (ROOT / name).read_text())[0]
                 for name in ('site/src/open.ts', '.github/ISSUE_TEMPLATE/config.yml', 'deploy/site/pull.py')}
        self.assertEqual(len(found), 1, found)


if __name__ == '__main__':
    unittest.main()
