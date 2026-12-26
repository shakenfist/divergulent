"""What a published source distribution must not carry.

Some fixtures contain a real backdoor, and ``MANIFEST.in`` is what keeps them out of the
sdist.  This builds a real one, from a scratch copy of the tree so the checkout is never
written to.
"""

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

import testtools


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURES = 'divergulent/tests/fixtures'
PRUNED = (f'{FIXTURES}/patches', f'{FIXTURES}/uploads')
# A fixture nothing prunes. Its presence shows that the build was offered the fixtures at
# all, without which the absence of the pruned ones would mean nothing.
CONTROL = f'{FIXTURES}/dpkg-query-sample.txt'


def setUpModule():
    if not os.path.exists(os.path.join(ROOT, PRUNED[0])):
        raise unittest.SkipTest('the pruned fixtures are not shipped in the sdist')


def _build_sdist(scratch):
    """Build an sdist of the working tree inside scratch and return its member names."""
    tree = os.path.join(scratch, 'tree')
    os.mkdir(tree)
    for name in ('LICENSE', 'MANIFEST.in', 'README.md', 'pyproject.toml'):
        shutil.copy(os.path.join(ROOT, name), tree)
    shutil.copytree(os.path.join(ROOT, 'divergulent'), os.path.join(tree, 'divergulent'),
                    ignore=shutil.ignore_patterns('__pycache__', '_version.py'))

    # Inherited GIT_* variables (a commit hook sets them) would point git at the real checkout.
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
               GIT_AUTHOR_NAME='test', GIT_AUTHOR_EMAIL='test@example.com',
               GIT_COMMITTER_NAME='test', GIT_COMMITTER_EMAIL='test@example.com',
               SETUPTOOLS_SCM_PRETEND_VERSION='0.0.0')

    # setuptools_scm lists files with "git archive HEAD", so they have to be committed.
    for args in (['init', '-q'], ['add', '-A'], ['commit', '-q', '-m', 'sdist test']):
        subprocess.run(['git', *args], cwd=tree, env=env, check=True, capture_output=True)

    subprocess.run(
        [sys.executable, '-c', 'import sys; from setuptools import build_meta; build_meta.build_sdist(sys.argv[1])',
         scratch],
        cwd=tree, env=env, check=True, capture_output=True, timeout=120)

    archive, = [name for name in os.listdir(scratch) if name.endswith('.tar.gz')]
    with tarfile.open(os.path.join(scratch, archive)) as handle:
        # Drop the leading "divergulent-<version>/" directory.
        return [name.partition('/')[2] for name in handle.getnames()]


class SdistContentsTestCase(testtools.TestCase):
    def test_fixtures_with_live_code_are_not_shipped(self):
        with tempfile.TemporaryDirectory() as scratch:
            names = _build_sdist(scratch)

        self.assertIn(CONTROL, names)
        for pruned in PRUNED:
            self.assertEqual([], [name for name in names if name == pruned or name.startswith(pruned + '/')])
