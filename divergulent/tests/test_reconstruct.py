"""Rebuilding a source tree and measuring what two uploads differ by, offline.

The real ``dpkg-source`` and ``diff`` run here, against the committed anacron
upload fixtures and against trees written by hand; nothing is fetched. The
hand-written trees are what pin the measurement's rules -- which files count,
which do not, and what a blank line is worth -- because a rule stated only
against ten real uploads is a rule that the next ten could quietly break.

A fixture upload carries a working root backdoor as inert text. These tests
unpack it and count its lines. Nothing here builds or runs any of it.
"""

import glob
import gzip
import os
import subprocess
import tarfile
import tempfile
from unittest import mock

import testtools

from divergulent import reconstruct
from divergulent.classify import fingerprint, reviewability
from divergulent.reconstruct import OrigChanged, ReconstructionFailure, TreeDelta
from divergulent.sources import snapshot


FIXTURE_DIR = os.path.join(os.path.dirname(__file__), 'fixtures', 'uploads', 'anacron')
ORIG = os.path.join(FIXTURE_DIR, 'anacron_2.3.orig.tar.gz')

# The first captured pair, whose upload introduced the backdoor: enough to tie
# the single-pair behaviour to a real upload.
FIRST_PAIR = ('2.3-45', '2.3-46')
FIRST_PAIR_ADDED = 1502
FIRST_PAIR_REMOVED = 186

# The published increments for every captured upload of anacron, recorded in
# docs/plans/PLAN-patch-increments.md. They are evidence to be reproduced, so a
# disagreement is a fault in the measurement and not in these figures.
PUBLISHED_INCREMENTS = [
    # from        to            added  removed  changed
    ('2.3-45',    '2.3-46',      1502,     186,    1688),
    ('2.3-46',    '2.3-47',         5,       2,       7),
    ('2.3-47',    '2.3-48',         0,       0,       0),
    ('2.3-48',    '2.3-49',         0,       0,       0),
    ('2.3-49',    '2.3-50',         0,       0,       0),
    ('2.3-50',    '2.3-51',        25,      15,      40),
    ('2.3-51',    '2.3-52',         1,       1,       2),
    ('2.3-52',    '2.3-53',         0,       0,       0),
    ('2.3-53',    '2.3-53.1',     183,    1221,    1404),
]


def _dsc(version):
    return os.path.join(FIXTURE_DIR, 'anacron_%s.dsc' % version)


# A pair of consecutive uploads old enough that their checksums are recorded
# in `Files` alone, as MD5s. A reader of the stronger fields alone sees nothing
# to tell these two uploads' tarballs apart.
LEGACY_DIR = os.path.join(os.path.dirname(__file__), 'fixtures', 'uploads', 'adolc')

# A pair spanning the archive's move to stronger checksums: the older upload
# records only an MD5, the newer one an MD5, a SHA-1 and a SHA-256, and the
# upstream tarball is the same in both.
MIXED_DIR = os.path.join(os.path.dirname(__file__), 'fixtures', 'uploads', 'anacron-mixed-digests')
MIXED_PAIR = ('2.3-13.1', '2.3-13.2')
MIXED_ORIG = 'anacron_2.3.orig.tar.gz'
MIXED_ORIG_MD5 = '9fdfc50f5741643332722a9145146278'
LEGACY_PAIR = ('1.8.7-11', '1.10.1-1')
LEGACY_ORIGS = (('adolc_1.8.7.orig.tar.gz', 'cc842b4bae62160b5d307ba3155b2fda'),
                ('adolc_1.10.1.orig.tar.gz', '69479b0f08b8c04edf6f887469b381a3'))


def _fixtures_present():
    return os.path.exists(ORIG) and os.path.exists(_dsc(FIRST_PAIR[0]))


def _legacy_dsc(version):
    return os.path.join(LEGACY_DIR, 'adolc_%s.dsc' % version)


def _mixed_dsc(version):
    return os.path.join(MIXED_DIR, 'anacron_%s.dsc' % version)


class FakeRun:
    """A stand-in for the subprocess seam, so no tool has to be installed.

    ``result`` is returned for every call and ``raises`` is raised instead if
    it is set. Every call's argument list is kept, which is how a test asserts
    that a refusal happened before the tool was reached.
    """

    def __init__(self, returncode=0, stderr=b'', stdout=b'', raises=None):
        self.result = subprocess.CompletedProcess([], returncode, stdout, stderr)
        self.raises = raises
        self.calls = []

    def __call__(self, args, timeout=None):
        self.calls.append(args)
        if self.raises is not None:
            raise self.raises
        return self.result


class ScratchTestCase(testtools.TestCase):
    """A test case that can make throwaway directories and trees in them."""

    def scratch(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return tmp.name

    def write_tree(self, root, files):
        """Write ``{relative path: bytes}`` under ``root`` and return it."""
        os.makedirs(root, exist_ok=True)
        for name, body in files.items():
            path = os.path.join(root, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as handle:
                handle.write(body)
        return root

    def tree_pair(self, before, after):
        """Two trees written side by side, returned as the pair of paths."""
        scratch = self.scratch()
        return (self.write_tree(os.path.join(scratch, 'before'), before),
                self.write_tree(os.path.join(scratch, 'after'), after))

    def delta(self, before, after):
        result = reconstruct.tree_delta(*self.tree_pair(before, after))
        self.assertIsInstance(result, TreeDelta)
        return result


class FixtureBackedTestCase(ScratchTestCase):
    """Base for the tests that read the upload fixtures.

    The fixture directory is pruned from the sdist, so an sdist-based run has
    nothing to read and skips rather than fails.
    """

    def setUp(self):
        super().setUp()
        if not _fixtures_present():
            self.skipTest('upload fixtures are not shipped in the sdist')


class DeclaredSizeTestCase(FixtureBackedTestCase):
    def test_declared_unpacked_bytes_sums_the_tar_headers(self):
        with tarfile.open(ORIG, 'r:*') as archive:
            expected = sum(member.size for member in archive)
        self.assertEqual(expected, reconstruct.declared_unpacked_bytes([ORIG]))

    def test_declared_unpacked_bytes_stops_once_the_limit_is_passed(self):
        total = reconstruct.declared_unpacked_bytes([ORIG], limit=1)
        self.assertGreater(total, 1)
        self.assertLess(total, reconstruct.declared_unpacked_bytes([ORIG]))

    def test_an_archive_of_endless_empty_members_is_bounded(self):
        path = os.path.join(self.scratch(), 'many.tar')
        with tarfile.open(path, 'w') as archive:
            for number in range(5):
                archive.addfile(tarfile.TarInfo('f%d' % number))
        with mock.patch.object(reconstruct, 'MAX_ARCHIVE_MEMBERS', 3):
            self.assertRaises(tarfile.TarError, reconstruct.declared_unpacked_bytes, [path])

    def test_declared_unpacked_bytes_counts_a_non_archive_at_its_own_size(self):
        dsc = _dsc(FIRST_PAIR[0])
        self.assertEqual(os.path.getsize(dsc), reconstruct.declared_unpacked_bytes([dsc]))

    def test_source_archive_paths_lists_the_uploads_other_files(self):
        names = [os.path.basename(path) for path in reconstruct.source_archive_paths(_dsc(FIRST_PAIR[0]))]
        self.assertEqual(['anacron_2.3-45.debian.tar.xz', 'anacron_2.3.orig.tar.gz'], names)


class DscNameTestCase(ScratchTestCase):
    """A ``.dsc`` is third-party text, so the names in it are not path material."""

    def _dsc_naming(self, name):
        scratch = self.scratch()
        path = os.path.join(scratch, 'fake_1-1.dsc')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('Format: 3.0 (quilt)\nSource: fake\nVersion: 1-1\n'
                         'Checksums-Sha256:\n %s 12 %s\n' % ('a' * 64, name))
        with open(os.path.join(scratch, 'escape.tar.xz'), 'wb') as handle:
            handle.write(b'')
        return path

    def test_source_archive_paths_drops_a_name_that_leaves_the_directory(self):
        self.assertEqual([], reconstruct.source_archive_paths(self._dsc_naming('../escape.tar.xz')))

    def test_source_archive_paths_drops_an_absolute_name(self):
        self.assertEqual([], reconstruct.source_archive_paths(self._dsc_naming('/etc/hostname')))


class ReconstructTestCase(FixtureBackedTestCase):
    def test_reconstruct_builds_the_upload_tree(self):
        tree = os.path.join(self.scratch(), 'tree')
        self.assertEqual(tree, reconstruct.reconstruct(_dsc(FIRST_PAIR[0]), tree))
        self.addCleanup(reconstruct.remove_tree, tree)
        self.assertTrue(os.path.exists(os.path.join(tree, 'main.c')))
        self.assertTrue(os.path.exists(os.path.join(tree, 'debian', 'changelog')))

    def test_reconstruct_refuses_a_directory_that_already_exists(self):
        tree = self.write_tree(os.path.join(self.scratch(), 'tree'), {'stale': b''})
        run = FakeRun()
        result = reconstruct.reconstruct(_dsc(FIRST_PAIR[0]), tree, run=run)
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('unpack', result.operation)
        self.assertEqual([], run.calls)

    def test_reconstruct_refuses_an_upload_over_the_size_limit(self):
        run = FakeRun()
        result = reconstruct.reconstruct(_dsc(FIRST_PAIR[0]), os.path.join(self.scratch(), 'tree'),
                                         run=run, max_unpack_bytes=1024)
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('bound', result.operation)
        self.assertIn('1024 byte limit', result.detail)
        self.assertEqual([], run.calls)

    def test_reconstruct_reports_what_a_failed_unpack_said(self):
        run = FakeRun(returncode=1,
                      stderr=b'dpkg-source: info: extracting\ndpkg-source: error: checksum mismatch\n')
        result = reconstruct.reconstruct(_dsc(FIRST_PAIR[0]), os.path.join(self.scratch(), 'tree'), run=run)
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('dpkg-source: error: checksum mismatch', result.detail)

    def test_reconstruct_reports_a_timeout(self):
        run = FakeRun(raises=subprocess.TimeoutExpired(['dpkg-source'], 1))
        result = reconstruct.reconstruct(_dsc(FIRST_PAIR[0]), os.path.join(self.scratch(), 'tree'), run=run)
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('dpkg-source timed out', result.detail)

    def test_reconstruct_leaves_no_tree_behind_when_it_fails(self):
        tree = os.path.join(self.scratch(), 'tree')
        run = FakeRun(returncode=1, stderr=b'dpkg-source: error: no such file\n')
        self.assertIsInstance(reconstruct.reconstruct(_dsc(FIRST_PAIR[0]), tree, run=run), ReconstructionFailure)
        self.assertFalse(os.path.exists(tree))


class TreeDeltaTestCase(ScratchTestCase):
    def test_an_unchanged_tree_counts_nothing(self):
        delta = self.delta({'main.c': b'one\ntwo\n'}, {'main.c': b'one\ntwo\n'})
        self.assertEqual((0, 0, 0), (delta.added, delta.removed, delta.changed))

    def test_packaging_changes_are_not_counted(self):
        delta = self.delta({'main.c': b'one\n', 'debian/changelog': b'old\n',
                            'debian/patches/debian-changes': b'-one\n+two\n'},
                           {'main.c': b'one\n', 'debian/changelog': b'new\nand more\n',
                            'debian/patches/debian-changes': b'-one\n+three\n'})
        self.assertEqual(0, delta.changed)

    def test_the_unpackers_own_state_directory_is_not_counted(self):
        delta = self.delta({'main.c': b'one\n', '.pc/applied-patches': b'debian-changes\n'},
                           {'main.c': b'one\n', '.pc/applied-patches': b'debian-changes\nand-another\n'})
        self.assertEqual(0, delta.changed)

    def test_a_debian_directory_inside_upstream_source_is_counted(self):
        delta = self.delta({'contrib/debian/rules': b'old\n'}, {'contrib/debian/rules': b'new\n'})
        self.assertEqual((1, 1), (delta.added, delta.removed))

    def test_an_added_file_counts_every_line_of_it(self):
        delta = self.delta({}, {'backdoor.c': b'one\ntwo\nthree\n'})
        self.assertEqual((3, 0, 3), (delta.added, delta.removed, delta.changed))

    def test_a_removed_file_counts_every_line_of_it(self):
        delta = self.delta({'backdoor.c': b'one\ntwo\nthree\n'}, {})
        self.assertEqual((0, 3, 3), (delta.added, delta.removed, delta.changed))

    def test_a_changed_line_counts_on_both_sides(self):
        delta = self.delta({'main.c': b'one\ntwo\nthree\n'}, {'main.c': b'one\nTWO\nthree\n'})
        self.assertEqual((1, 1), (delta.added, delta.removed))

    def test_changed_is_added_plus_removed(self):
        delta = self.delta({'main.c': b'one\ntwo\nthree\n'}, {'main.c': b'ONE\nTWO\nthree\nfour\n'})
        self.assertEqual((3, 2), (delta.added, delta.removed))
        self.assertEqual(5, delta.changed)

    def test_added_blank_lines_are_not_counted(self):
        delta = self.delta({'main.c': b'one\ntwo\n'}, {'main.c': b'one\n\n\ntwo\n'})
        self.assertEqual(0, delta.changed)

    def test_removed_blank_lines_are_not_counted(self):
        delta = self.delta({'main.c': b'one\n\n\ntwo\n'}, {'main.c': b'one\ntwo\n'})
        self.assertEqual(0, delta.changed)

    def test_a_blank_line_is_not_counted_beside_one_that_changed(self):
        delta = self.delta({'main.c': b'one\ntwo\n'}, {'main.c': b'one\n\nTWO\n'})
        self.assertEqual((1, 1), (delta.added, delta.removed))

    def test_a_file_without_a_trailing_newline_counts_its_last_line(self):
        delta = self.delta({'main.c': b'one\ntwo'}, {'main.c': b'one\nTWO'})
        self.assertEqual((1, 1), (delta.added, delta.removed))

    def test_a_binary_file_is_counted_as_a_file_rather_than_as_lines(self):
        delta = self.delta({'logo.png': b'\x89PNG\x00one\n'}, {'logo.png': b'\x89PNG\x00two\n'})
        self.assertEqual((0, 0, 0), (delta.added, delta.removed, delta.changed))
        self.assertEqual(1, delta.binary_files)

    def test_a_file_diff_calls_binary_that_the_sniff_missed_is_still_tallied(self):
        before, after = self.tree_pair({'blob': b'one\n'}, {'blob': b'two\n'})
        run = FakeRun(returncode=1, stdout=b'Binary files a/blob and b/blob differ\n')
        result = reconstruct.tree_delta(before, after, run=run)
        self.assertEqual((0, 0, 1), (result.added, result.removed, result.binary_files))

    def test_a_symbolic_link_is_not_followed(self):
        before, after = self.tree_pair({'main.c': b'one\n'}, {'main.c': b'one\n'})
        os.symlink('/etc/hostname', os.path.join(before, 'link'))
        os.symlink('/etc/hosts', os.path.join(after, 'link'))
        result = reconstruct.tree_delta(before, after)
        self.assertEqual(0, result.changed)

    def test_a_link_on_one_side_only_is_not_followed(self):
        secret = os.path.join(self.scratch(), 'secret')
        with open(secret, 'wb') as handle:
            handle.write(b'one\ntwo\nthree\n')
        before, after = self.tree_pair({'main.c': b'one\n', 'foo': b'x\n'}, {'main.c': b'one\n'})
        os.symlink(secret, os.path.join(after, 'foo'))
        result = reconstruct.tree_delta(before, after)
        self.assertEqual((0, 1), (result.added, result.removed))

    def test_a_file_replaced_by_a_directory_counts_as_removed_and_added(self):
        result = self.delta({'doc': b'one\ntwo\n'}, {'doc/index.txt': b'three\n'})
        self.assertEqual((1, 2), (result.added, result.removed))

    def test_a_failed_comparison_is_reported(self):
        before, after = self.tree_pair({'main.c': b'one\n'}, {'main.c': b'two\n'})
        run = FakeRun(returncode=2, stderr=b'diff: main.c: Permission denied\n')
        result = reconstruct.tree_delta(before, after, run=run)
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('compare', result.operation)
        self.assertEqual('diff: main.c: Permission denied', result.detail)


class UploadDeltaTestCase(FixtureBackedTestCase):
    def test_upload_delta_measures_a_captured_pair(self):
        workspace = self.scratch()
        result = reconstruct.upload_delta(_dsc(FIRST_PAIR[0]), _dsc(FIRST_PAIR[1]), workspace=workspace)
        self.assertIsInstance(result, TreeDelta)
        self.assertEqual((FIRST_PAIR_ADDED, FIRST_PAIR_REMOVED), (result.added, result.removed))
        self.assertEqual(FIRST_PAIR_ADDED + FIRST_PAIR_REMOVED, result.changed)

    def test_upload_delta_leaves_nothing_unpacked_behind(self):
        workspace = self.scratch()
        reconstruct.upload_delta(_dsc(FIRST_PAIR[0]), _dsc(FIRST_PAIR[1]), workspace=workspace)
        self.assertEqual([], os.listdir(workspace))

    def test_upload_delta_passes_a_failed_unpack_through(self):
        run = FakeRun(returncode=1, stderr=b'dpkg-source: error: cannot read\n')
        result = reconstruct.upload_delta(_dsc(FIRST_PAIR[0]), _dsc(FIRST_PAIR[1]),
                                          run=run, workspace=self.scratch())
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('dpkg-source: error: cannot read', result.detail)

    def test_the_captured_uploads_all_share_one_upstream_tarball(self):
        digests = reconstruct.orig_digests(_dsc(FIRST_PAIR[0]))
        self.assertEqual(['anacron_2.3.orig.tar.gz'], list(digests))
        self.assertIsNone(reconstruct.compare_origs(_dsc(FIRST_PAIR[0]), _dsc(FIRST_PAIR[1])))


class PublishedIncrementsTestCase(FixtureBackedTestCase):
    def test_every_captured_upload_reproduces_the_published_increments(self):
        prefix, suffix = 'anacron_', '.dsc'
        captured = [os.path.basename(path)[len(prefix):-len(suffix)]
                    for path in sorted(glob.glob(_dsc('*')))]
        versions = snapshot.ordered_versions(captured)

        # Each upload is unpacked once and compared with both its neighbours,
        # which is only a measurement while they all share one upstream tarball.
        for before, after in zip(versions, versions[1:]):
            self.assertIsNone(reconstruct.compare_origs(_dsc(before), _dsc(after)))
        scratch = self.scratch()
        trees = {}
        for version in versions:
            tree = os.path.join(scratch, version)
            self.assertEqual(tree, reconstruct.reconstruct(_dsc(version), tree))
            self.addCleanup(reconstruct.remove_tree, tree)
            trees[version] = tree

        measured = []
        for before, after in zip(versions, versions[1:]):
            delta = reconstruct.tree_delta(trees[before], trees[after])
            self.assertIsInstance(delta, TreeDelta)
            measured.append((before, after, delta.added, delta.removed, delta.changed))
        self.assertEqual(PUBLISHED_INCREMENTS, measured)


class MovedOrigTestCase(ScratchTestCase):
    """A pair whose upstream tarball moved, which has no line count to give."""

    def _upload(self, directory, orig_digest, orig_name='fake_1.orig.tar.gz'):
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, 'fake.dsc')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('Format: 3.0 (quilt)\nSource: fake\nVersion: 1-1\n'
                         'Checksums-Sha256:\n %s 12 %s\n %s 12 fake_1-1.debian.tar.xz\n'
                         % (orig_digest, orig_name, 'b' * 64))
        return path

    def test_a_moved_orig_is_reported_with_both_checksums(self):
        scratch = self.scratch()
        run = FakeRun()
        result = reconstruct.upload_delta(self._upload(os.path.join(scratch, 'before'), 'a' * 64),
                                          self._upload(os.path.join(scratch, 'after'), 'c' * 64),
                                          run=run, workspace=scratch)
        self.assertIsInstance(result, OrigChanged)
        self.assertEqual((('fake_1.orig.tar.gz', 'a' * 64),), result.from_origs)
        self.assertEqual((('fake_1.orig.tar.gz', 'c' * 64),), result.to_origs)
        self.assertEqual('orig-changed', result.kind)
        self.assertFalse(hasattr(result, 'added'))
        self.assertEqual([], run.calls)

    def test_a_renamed_orig_is_a_moved_orig(self):
        scratch = self.scratch()
        result = reconstruct.upload_delta(
            self._upload(os.path.join(scratch, 'before'), 'a' * 64),
            self._upload(os.path.join(scratch, 'after'), 'a' * 64, orig_name='fake_2.orig.tar.gz'),
            run=FakeRun(), workspace=scratch)
        self.assertIsInstance(result, OrigChanged)

    def test_the_same_orig_is_not_a_moved_orig(self):
        scratch = self.scratch()
        run = FakeRun(returncode=1, stderr=b'dpkg-source: error: stopped here\n')
        result = reconstruct.upload_delta(self._upload(os.path.join(scratch, 'before'), 'a' * 64),
                                          self._upload(os.path.join(scratch, 'after'), 'a' * 64),
                                          run=run, workspace=scratch)
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual(1, len(run.calls))


class LegacyChecksumsTestCase(ScratchTestCase):
    """A pair old enough that its checksums live in the legacy field alone.

    The fixtures are the real uploads this was found on: measured as a
    144,154-line increment, when what had actually happened was an upstream
    release.
    """

    def setUp(self):
        super().setUp()
        if not os.path.exists(_legacy_dsc(LEGACY_PAIR[0])):
            self.skipTest('upload fixtures are not shipped in the sdist')

    def test_the_legacy_field_names_the_upstream_tarball(self):
        self.assertEqual({LEGACY_ORIGS[0][0]: {'md5sum': LEGACY_ORIGS[0][1]}},
                         reconstruct.orig_digests(_legacy_dsc(LEGACY_PAIR[0])))
        self.assertEqual({LEGACY_ORIGS[1][0]: {'md5sum': LEGACY_ORIGS[1][1]}},
                         reconstruct.orig_digests(_legacy_dsc(LEGACY_PAIR[1])))

    def test_a_moved_orig_is_seen_when_only_the_legacy_field_is_there(self):
        run = FakeRun()
        result = reconstruct.upload_delta(_legacy_dsc(LEGACY_PAIR[0]), _legacy_dsc(LEGACY_PAIR[1]),
                                          run=run, workspace=self.scratch())
        self.assertIsInstance(result, OrigChanged)
        self.assertEqual((LEGACY_ORIGS[0],), result.from_origs)
        self.assertEqual((LEGACY_ORIGS[1],), result.to_origs)
        self.assertEqual([], run.calls)


class UnreadableChecksumsTestCase(ScratchTestCase):
    """What is not known about an upload's tarballs must not read as agreement."""

    def _dsc(self, name, body):
        path = os.path.join(self.write_tree(os.path.join(self.scratch(), name), {}), 'fake.dsc')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(body)
        return path

    def test_a_dsc_with_no_checksum_field_is_a_failure_rather_than_no_origs(self):
        result = reconstruct.orig_digests(self._dsc('bare', 'Format: 1.0\nSource: fake\n'))
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('checksums', result.operation)

    def test_a_pair_with_no_checksum_field_is_not_measured(self):
        run = FakeRun()
        result = reconstruct.upload_delta(self._dsc('before', 'Format: 1.0\nSource: fake\n'),
                                          self._dsc('after', 'Format: 1.0\nSource: fake\n'),
                                          run=run, workspace=self.scratch())
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual([], run.calls)

    def test_reconstruct_will_not_unpack_what_it_cannot_bound(self):
        run = FakeRun()
        result = reconstruct.reconstruct(self._dsc('bare', 'Format: 1.0\nSource: fake\n'),
                                         os.path.join(self.scratch(), 'tree'), run=run)
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('bound', result.operation)
        self.assertEqual([], run.calls)

    def test_a_native_source_lists_no_orig_and_a_pair_of_them_is_measured(self):
        """A native upload has no upstream tarball to share, which is not the same as no answer."""
        native = 'Format: 3.0 (native)\nSource: fake\nFiles:\n %s 12 fake_1.0.tar.xz\n' % ('d' * 32)
        self.assertEqual({}, reconstruct.orig_digests(self._dsc('native', native)))
        run = FakeRun(returncode=1, stderr=b'dpkg-source: error: stopped here\n')
        result = reconstruct.upload_delta(self._dsc('before', native), self._dsc('after', native),
                                          run=run, workspace=self.scratch())
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('unpack', result.operation)
        self.assertEqual(1, len(run.calls))


class MixedDigestTestCase(ScratchTestCase):
    """A pair spanning the archive's move to stronger checksums.

    The fixtures are the real uploads this was found on. Six pairs in a live
    crawl were reported as upstream releases because one side's strongest
    checksum was compared with the other's, and every one of them was a
    packaging-only upload -- the kind this measurement exists to count.
    """

    def setUp(self):
        super().setUp()
        if not os.path.exists(_mixed_dsc(MIXED_PAIR[0])):
            self.skipTest('upload fixtures are not shipped in the sdist')

    def test_the_two_uploads_record_different_algorithms(self):
        older = reconstruct.orig_digests(_mixed_dsc(MIXED_PAIR[0]))
        newer = reconstruct.orig_digests(_mixed_dsc(MIXED_PAIR[1]))
        self.assertEqual(['md5sum'], sorted(older[MIXED_ORIG]))
        self.assertEqual(['md5sum', 'sha1', 'sha256'], sorted(newer[MIXED_ORIG]))
        self.assertEqual(MIXED_ORIG_MD5, older[MIXED_ORIG]['md5sum'])

    def test_an_unchanged_orig_is_not_a_move_across_the_checksum_change(self):
        self.assertIsNone(reconstruct.compare_origs(_mixed_dsc(MIXED_PAIR[0]), _mixed_dsc(MIXED_PAIR[1])))

    def test_such_a_pair_is_measured_rather_than_set_aside(self):
        run = FakeRun(returncode=1, stderr=b'dpkg-source: error: stopped here\n')
        result = reconstruct.upload_delta(_mixed_dsc(MIXED_PAIR[0]), _mixed_dsc(MIXED_PAIR[1]),
                                          run=run, workspace=self.scratch())
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('unpack', result.operation)
        self.assertEqual(1, len(run.calls))

    def test_a_moved_orig_is_still_seen_on_the_algorithm_both_uploads_hold(self):
        """The MD5 differs, so the stronger checksum one side lacks is not needed to tell."""
        newer = os.path.join(self.scratch(), 'moved.dsc')
        with open(_mixed_dsc(MIXED_PAIR[1]), 'r', encoding='utf-8') as handle:
            body = handle.read().replace(MIXED_ORIG_MD5, 'a' * 32)
        with open(newer, 'w', encoding='utf-8') as handle:
            handle.write(body)
        result = reconstruct.compare_origs(_mixed_dsc(MIXED_PAIR[0]), newer)
        self.assertIsInstance(result, OrigChanged)
        self.assertEqual(((MIXED_ORIG, MIXED_ORIG_MD5),), result.from_origs)
        self.assertEqual(((MIXED_ORIG, 'a' * 32),), result.to_origs)


class NoCommonAlgorithmTestCase(ScratchTestCase):
    """Nothing in common is nothing to say, not a verdict of unchanged."""

    def _dsc(self, name, field, digest):
        path = os.path.join(self.write_tree(os.path.join(self.scratch(), name), {}), 'fake.dsc')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('Source: fake\nVersion: 1-1\n%s:\n %s 12 fake_1.orig.tar.gz\n' % (field, digest))
        return path

    def test_a_pair_sharing_no_algorithm_fails_closed(self):
        result = reconstruct.compare_origs(self._dsc('before', 'Checksums-Sha256', 'e' * 64),
                                           self._dsc('after', 'Files', 'd' * 32))
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('checksums', result.operation)
        self.assertIn('no checksum in common', result.detail)

    def test_such_a_pair_is_not_unpacked(self):
        run = FakeRun()
        result = reconstruct.upload_delta(self._dsc('before', 'Checksums-Sha256', 'e' * 64),
                                          self._dsc('after', 'Files', 'd' * 32),
                                          run=run, workspace=self.scratch())
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual([], run.calls)


class RemoveTreeTestCase(ScratchTestCase):
    """The hardening remove_tree's docstring claims, exercised rather than read."""

    def test_a_directory_the_archive_made_unenterable_is_still_removed(self):
        root = self.write_tree(os.path.join(self.scratch(), 'tree'),
                               {'locked/inside.txt': b'body\n'})
        os.chmod(os.path.join(root, 'locked'), 0o500)
        self.assertTrue(reconstruct.remove_tree(root))
        self.assertFalse(os.path.lexists(root))

    def test_a_link_out_of_the_tree_is_not_followed(self):
        scratch = self.scratch()
        outside = self.write_tree(os.path.join(scratch, 'outside'), {'keep.txt': b'keep\n'})
        root = self.write_tree(os.path.join(scratch, 'tree'), {'file.txt': b'body\n'})
        os.symlink(outside, os.path.join(root, 'escape'))
        os.chmod(outside, 0o755)
        self.assertTrue(reconstruct.remove_tree(root))
        self.assertFalse(os.path.lexists(root))
        # The link went with the tree; what it pointed at did not, and was not
        # chmodded through the link on the way past either.
        self.assertTrue(os.path.exists(os.path.join(outside, 'keep.txt')))
        self.assertEqual(0o755, os.stat(outside).st_mode & 0o777)

    def test_a_path_that_is_not_there_is_not_an_error(self):
        self.assertTrue(reconstruct.remove_tree(os.path.join(self.scratch(), 'absent')))


class ExpandedBytesTestCase(ScratchTestCase):
    """A gzipped payload is bounded by what it expands to, not what it weighs."""

    def _gzip_of(self, body):
        path = os.path.join(self.scratch(), 'upload.diff.gz')
        with gzip.open(path, 'wb') as handle:
            handle.write(body)
        return path

    def test_a_gzip_is_counted_by_what_it_expands_to(self):
        path = self._gzip_of(b'+a line of patch text\n' * 400000)
        self.assertLess(os.path.getsize(path), 256 * 1024)
        self.assertGreater(reconstruct.declared_unpacked_bytes([path]), 8 * 1000 * 1000)

    def test_a_stream_of_zeros_is_not_read_as_an_empty_archive(self):
        path = self._gzip_of(b'\0' * (4 * 1024 * 1024))
        self.assertGreater(reconstruct.declared_unpacked_bytes([path]), 4 * 1024 * 1024 - 1)

    def test_expansion_stops_at_the_limit_rather_than_reading_it_all(self):
        path = self._gzip_of(b'+a line of patch text\n' * 400000)
        total = reconstruct.declared_unpacked_bytes([path], limit=1024 * 1024)
        self.assertGreater(total, 1024 * 1024)
        self.assertLess(total, 8 * 1000 * 1000)

    def test_a_file_that_is_not_compressed_counts_its_own_size(self):
        path = os.path.join(self.scratch(), 'plain.diff')
        with open(path, 'wb') as handle:
            handle.write(b'x' * 4096)
        self.assertEqual(4096, reconstruct.declared_unpacked_bytes([path]))


# Every record a unified diff's body can hold begins with one of these, or is
# the empty line diff writes for an empty line of context. A record beginning
# any other way -- `Only in <dir>: <file>`, `Binary files A and B differ` -- is
# one `fingerprint.normalise` does not know and would hash as though it were a
# line of changed source.
_RECOGNISED_RECORD_STARTS = ('+', '-', ' ', '@', '\\')


def _unrecognised_records(text):
    """The lines of an increment that a normaliser could not place."""
    return [line for line in text.split('\n')
            if line and not line.startswith(_RECOGNISED_RECORD_STARTS)]


def _counted_change_records(text):
    """The change lines of an increment, counted as the measurement counts them.

    One per `+` or `-` line that holds a character after its marker, with the
    file headers left out: a whitespace-only line is such a character and an
    empty line is not, which is the rule the line counts were made under.
    """
    return [line for line in text.split('\n')
            if line[:4] not in ('--- ', '+++ ') and line[:1] in ('+', '-') and len(line) >= 2]


class TreeIncrementTestCase(ScratchTestCase):
    """The text of a difference, under the rules the counts are made by."""

    def increment(self, before, after, **kwargs):
        result = reconstruct.tree_increment(*self.tree_pair(before, after), **kwargs)
        self.assertIsInstance(result, reconstruct.TreeIncrement)
        return result

    def assertAgreesWithTheCounts(self, before, after):
        """The text's change lines number what the measurement counted."""
        paths = self.tree_pair(before, after)
        delta = reconstruct.tree_delta(*paths)
        self.assertIsInstance(delta, TreeDelta)
        increment = reconstruct.tree_increment(*paths)
        self.assertIsInstance(increment, reconstruct.TreeIncrement)
        self.assertFalse(increment.truncated)
        self.assertEqual(delta.changed, len(_counted_change_records(increment.text)))
        self.assertEqual(delta.binary_files, len(increment.binary_files))
        return increment

    def test_an_unchanged_tree_has_no_text(self):
        increment = self.increment({'main.c': b'one\ntwo\n'}, {'main.c': b'one\ntwo\n'})
        self.assertEqual('', increment.text)
        self.assertEqual((), increment.binary_files)
        self.assertFalse(increment.truncated)

    def test_a_changed_line_is_shown_on_both_sides(self):
        increment = self.increment({'main.c': b'one\ntwo\nthree\n'}, {'main.c': b'one\nTWO\nthree\n'})
        self.assertIn('-two', increment.text.split('\n'))
        self.assertIn('+TWO', increment.text.split('\n'))
        self.assertIn(' one', increment.text.split('\n'))

    def test_packaging_changes_produce_no_text(self):
        increment = self.increment({'main.c': b'one\n', 'debian/changelog': b'old\n',
                                    '.pc/applied-patches': b'debian-changes\n'},
                                   {'main.c': b'one\n', 'debian/changelog': b'new\n',
                                    '.pc/applied-patches': b'debian-changes\nmore\n'})
        self.assertEqual('', increment.text)

    def test_a_file_only_the_later_upload_has_is_a_diff_and_not_an_only_in_line(self):
        increment = self.increment({}, {'backdoor.c': b'one\ntwo\n'})
        self.assertEqual([], _unrecognised_records(increment.text))
        self.assertIn('+++ backdoor.c', increment.text.split('\n'))
        self.assertIn('--- /dev/null', increment.text.split('\n'))
        self.assertEqual(['+one', '+two'], _counted_change_records(increment.text))

    def test_a_file_only_the_earlier_upload_has_is_a_diff_and_not_an_only_in_line(self):
        increment = self.increment({'gone.c': b'one\ntwo\n'}, {})
        self.assertEqual([], _unrecognised_records(increment.text))
        self.assertIn('--- gone.c', increment.text.split('\n'))
        self.assertIn('+++ /dev/null', increment.text.split('\n'))
        self.assertEqual(['-one', '-two'], _counted_change_records(increment.text))

    def test_a_binary_file_is_named_rather_than_shown(self):
        increment = self.increment({'logo.png': b'\x89PNG\x00one\n'}, {'logo.png': b'\x89PNG\x00two\n'})
        self.assertEqual(('logo.png',), increment.binary_files)
        self.assertEqual('', increment.text)
        self.assertNotIn('Binary files', increment.text)

    def test_a_file_binary_on_one_side_only_is_named_rather_than_shown(self):
        increment = self.increment({'table': b'one\ntwo\n'}, {'table': b'one\x00two\n'})
        self.assertEqual(('table',), increment.binary_files)
        self.assertEqual('', increment.text)

    def test_a_file_diff_calls_binary_that_the_sniff_missed_is_named_rather_than_shown(self):
        before, after = self.tree_pair({'blob': b'one\n'}, {'blob': b'two\n'})
        run = FakeRun(returncode=1, stdout=b'Binary files blob and blob differ\n')
        increment = reconstruct.tree_increment(before, after, run=run)
        self.assertEqual(('blob',), increment.binary_files)
        self.assertEqual('', increment.text)
        self.assertEqual([], _unrecognised_records(increment.text))

    def test_a_binary_file_is_still_named_once_the_text_has_been_cut(self):
        body = b''.join(b'line %d\n' % number for number in range(50))
        increment = self.increment({'a.c': body, 'z.png': b'\x89PNG\x00one\n'},
                                   {'a.c': body.upper(), 'z.png': b'\x89PNG\x00two\n'},
                                   max_lines=5)
        self.assertTrue(increment.truncated)
        self.assertEqual(('z.png',), increment.binary_files)

    def test_a_file_only_diff_calls_binary_is_still_named_after_the_cut(self):
        before, after = self.tree_pair({'a.c': b'one\n', 'z': b'one\n'}, {'a.c': b'two\n', 'z': b'two\n'})

        def run(arguments, **kwargs):
            if arguments[-1].endswith('z'):
                return subprocess.CompletedProcess(arguments, 1, b'Binary files z and z differ\n', b'')
            return subprocess.CompletedProcess(arguments, 1, b'--- a.c\n+++ a.c\n@@ -1 +1 @@\n-one\n+two\n', b'')

        increment = reconstruct.tree_increment(before, after, run=run, max_lines=4)
        self.assertTrue(increment.truncated)
        self.assertEqual(('z',), increment.binary_files)

    def test_a_file_name_cannot_forge_a_record(self):
        # Every character str.splitlines breaks at, since a normaliser reads the text with it.
        for separator in ('\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029'):
            for forged in ('+rm -rf x', '--- other.c', 'Binary files a and b differ', 'Only in x: y'):
                name = 'evil' + separator + forged
                increment = self.increment({name: b'one\n'}, {name: b'two\n'})
                records = increment.text.splitlines()
                self.assertEqual((), increment.binary_files)
                self.assertEqual(5, len(records), repr(name))
                self.assertTrue(records[0].startswith('--- "evil'), records[0])
                self.assertTrue(records[1].startswith('+++ "evil'), records[1])
                self.assertEqual(['-one', '+two'], records[3:])

    def test_a_printable_file_name_is_shown_as_it_is(self):
        for name in ('a b.c', 'dev-foo\\x2dbar.swap', 'na\u00efve.c'):
            increment = self.increment({name: b'one\n'}, {name: b'two\n'})
            self.assertEqual('--- ' + name, increment.text.split('\n')[0])

    def test_a_file_without_a_trailing_newline_says_so(self):
        increment = self.assertAgreesWithTheCounts({'main.c': b'one\ntwo'}, {'main.c': b'one\nTWO'})
        self.assertEqual(2, increment.text.count('\\ No newline at end of file'))

    def test_a_trailing_newline_arriving_is_shown_without_an_unknown_record(self):
        increment = self.assertAgreesWithTheCounts({'main.c': b'one\ntwo'}, {'main.c': b'one\ntwo\n'})
        self.assertEqual([], _unrecognised_records(increment.text))
        self.assertEqual(1, increment.text.count('\\ No newline at end of file'))

    def test_undecodable_bytes_the_sniff_missed_keep_the_rest_of_the_file(self):
        before, after = self.tree_pair({'t.c': b'one\n'}, {'t.c': b'one\nbad \xff\xfe here\n'})
        self.assertFalse(reconstruct._has_nul(os.path.join(after, 't.c')))
        increment = reconstruct.tree_increment(before, after)
        self.assertEqual((), increment.binary_files)
        self.assertEqual([], _unrecognised_records(increment.text))
        self.assertEqual(1, len(_counted_change_records(increment.text)))
        self.assertIn('bad', increment.text)

    def test_undecodable_bytes_normalise_to_the_same_text_every_time(self):
        before, after = self.tree_pair({'t.c': b'one\n'}, {'t.c': b'one\nbad \xff\xfe here\n'})
        first = reconstruct.tree_increment(before, after)
        second = reconstruct.tree_increment(before, after)
        self.assertEqual(fingerprint.fingerprint(first.text), fingerprint.fingerprint(second.text))

    def test_a_whitespace_only_line_is_shown_and_counted(self):
        increment = self.assertAgreesWithTheCounts({'main.c': b'one\ntwo\n'}, {'main.c': b'one\n   \ntwo\n'})
        self.assertEqual(['+   '], _counted_change_records(increment.text))

    def test_an_empty_line_is_shown_and_not_counted(self):
        increment = self.assertAgreesWithTheCounts({'main.c': b'one\ntwo\n'}, {'main.c': b'one\n\ntwo\n'})
        self.assertEqual([], _counted_change_records(increment.text))
        self.assertIn('+', increment.text.split('\n'))

    def test_an_empty_line_and_a_whitespace_only_line_together_count_as_one(self):
        increment = self.assertAgreesWithTheCounts({'main.c': b'one\ntwo\n'},
                                                   {'main.c': b'one\n\n   \ntwo\n'})
        self.assertEqual(['+   '], _counted_change_records(increment.text))

    def test_the_text_agrees_with_the_counts_across_a_mixed_tree(self):
        self.assertAgreesWithTheCounts(
            {'main.c': b'one\ntwo\nthree\n', 'gone.c': b'x\ny\n', 'logo.png': b'\x89PNG\x00one\n',
             'noeol': b'one\ntwo', 'contrib/debian/rules': b'old\n', 'debian/changelog': b'old\n'},
            {'main.c': b'one\nTWO\nthree\n', 'new.c': b'hi\n', 'logo.png': b'\x89PNG\x00two\n',
             'noeol': b'one\nTWO', 'contrib/debian/rules': b'new\n', 'debian/changelog': b'new\n'})

    def test_a_symbolic_link_is_neither_followed_nor_shown(self):
        before, after = self.tree_pair({'main.c': b'one\n'}, {'main.c': b'one\n'})
        os.symlink('/etc/hostname', os.path.join(before, 'link'))
        os.symlink('/etc/hosts', os.path.join(after, 'link'))
        increment = reconstruct.tree_increment(before, after)
        self.assertEqual('', increment.text)

    def test_text_past_the_ceiling_is_cut_and_flagged(self):
        body = b''.join(b'line %d\n' % number for number in range(200))
        increment = self.increment({'main.c': body}, {'main.c': body.upper()}, max_lines=20)
        self.assertTrue(increment.truncated)
        self.assertEqual(20, len(increment.text.split('\n')) - 1)

    def test_a_difference_within_the_ceiling_is_not_flagged(self):
        increment = self.increment({'main.c': b'one\n'}, {'main.c': b'two\n'}, max_lines=20)
        self.assertFalse(increment.truncated)

    def test_no_ceiling_emits_the_whole_difference(self):
        body = b''.join(b'line %d\n' % number for number in range(200))
        increment = self.increment({'main.c': body}, {'main.c': body.upper()}, max_lines=None)
        self.assertFalse(increment.truncated)
        self.assertEqual(400, len(_counted_change_records(increment.text)))

    def test_a_cut_text_is_still_what_a_normaliser_accepts(self):
        body = b''.join(b'line %d\n' % number for number in range(200))
        increment = self.increment({'main.c': body}, {'main.c': body.upper()}, max_lines=20)
        self.assertEqual([], _unrecognised_records(increment.text))
        self.assertNotEqual('', fingerprint.normalise(increment.text))

    def test_a_cut_never_leaves_a_file_announced_with_nothing_to_show(self):
        files = {'f%02d' % number: b'one\ntwo\n' for number in range(8)}
        changed = {name: b'one\nTWO\n' for name in files}
        whole = self.increment(files, changed, max_lines=None)
        for ceiling in range(1, len(whole.text.split('\n')) + 1):
            increment = self.increment(files, changed, max_lines=ceiling)
            records = increment.text.split('\n')[:-1] if increment.text else []
            self.assertEqual([], _unrecognised_records(increment.text))
            if records:
                self.assertFalse(records[-1].startswith(('--- ', '+++ ', '@@')),
                                 'ceiling %d ended the text on %r' % (ceiling, records[-1]))

    def test_the_ceiling_is_the_line_count_the_codebase_calls_unreviewable(self):
        self.assertEqual(reviewability.REVIEWABILITY_OVERSIZED_LINES, reconstruct.MAX_INCREMENT_LINES)

    def test_a_failed_comparison_is_reported(self):
        before, after = self.tree_pair({'main.c': b'one\n'}, {'main.c': b'two\n'})
        run = FakeRun(returncode=2, stderr=b'diff: main.c: Permission denied\n')
        result = reconstruct.tree_increment(before, after, run=run)
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('compare', result.operation)
        self.assertEqual('diff: main.c: Permission denied', result.detail)

    def test_a_comparison_timeout_is_reported(self):
        before, after = self.tree_pair({'main.c': b'one\n'}, {'main.c': b'two\n'})
        run = FakeRun(raises=subprocess.TimeoutExpired(['diff'], 1))
        result = reconstruct.tree_increment(before, after, run=run)
        self.assertIsInstance(result, ReconstructionFailure)
        self.assertEqual('diff timed out', result.detail)


class IncrementNormalisationTestCase(FixtureBackedTestCase):
    """A real upload pair's increment, put through the fingerprint normaliser."""

    def _trees(self, pair):
        scratch = self.scratch()
        trees = []
        for version in pair:
            tree = os.path.join(scratch, version)
            self.assertEqual(tree, reconstruct.reconstruct(_dsc(version), tree))
            self.addCleanup(reconstruct.remove_tree, tree)
            trees.append(tree)
        return trees

    def test_a_real_upload_pairs_increment_normalises_to_a_stable_hash(self):
        trees = self._trees(FIRST_PAIR)
        first = reconstruct.tree_increment(*trees)
        second = reconstruct.tree_increment(*trees)
        self.assertIsInstance(first, reconstruct.TreeIncrement)
        self.assertNotEqual('', first.text)
        self.assertEqual(fingerprint.normalise(first.text), fingerprint.normalise(second.text))
        self.assertEqual(fingerprint.fingerprint(first.text), fingerprint.fingerprint(second.text))

    def test_a_real_upload_pairs_increment_holds_no_record_a_normaliser_cannot_place(self):
        increment = reconstruct.tree_increment(*self._trees(FIRST_PAIR), max_lines=None)
        self.assertEqual([], _unrecognised_records(increment.text))

    def test_a_real_upload_pairs_increment_agrees_with_the_published_counts(self):
        trees = self._trees(FIRST_PAIR)
        increment = reconstruct.tree_increment(*trees, max_lines=None)
        self.assertFalse(increment.truncated)
        self.assertEqual(FIRST_PAIR_ADDED + FIRST_PAIR_REMOVED,
                         len(_counted_change_records(increment.text)))

    def test_a_real_upload_pairs_increment_is_within_the_default_ceiling(self):
        increment = reconstruct.tree_increment(*self._trees(FIRST_PAIR))
        self.assertFalse(increment.truncated)
        self.assertGreater(reconstruct.MAX_INCREMENT_LINES, len(increment.text.split('\n')) - 1)

    def test_a_real_increment_cut_short_is_still_a_stable_normaliser_input(self):
        trees = self._trees(FIRST_PAIR)
        increment = reconstruct.tree_increment(*trees, max_lines=100)
        self.assertTrue(increment.truncated)
        self.assertEqual(100, len(increment.text.split('\n')) - 1)
        self.assertEqual([], _unrecognised_records(increment.text))
        again = reconstruct.tree_increment(*trees, max_lines=100)
        self.assertEqual(fingerprint.fingerprint(increment.text), fingerprint.fingerprint(again.text))
