"""Tests for tools/blob-shape/measure.py -- the blob-shape measurement tool.

All offline: a tiny fixture corpus (``patches.jsonl`` and ``packages.jsonl``) is built in a
tempdir per test. ``measure.py`` is loaded via ``importlib`` (no subprocess) since it lives
under ``tools/``, not the importable ``divergulent`` package.
"""
import importlib.util
import json
import os
import tempfile

import testtools

_MEASURE_PATH = os.path.join(
    os.path.dirname(__file__), '..', '..', '..', 'tools', 'blob-shape', 'measure.py')


def _load_measure():
    """Import ``measure.py`` fresh via ``importlib`` (it is not part of the package)."""
    spec = importlib.util.spec_from_file_location('blob_shape_measure', _MEASURE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


measure = _load_measure()

# Deliberately not in name order, so that a sorted result is the tool's doing.
_PACKAGE_PATCHES = {
    # One patch, and it is a blob -- under each of the spellings the archive uses.
    'zulu-single': ['debian-changes'],
    'mike-single-versioned': ['debian-changes-1.8-1'],
    'alpha-single-suffixed': ['debian-changes.patch'],
    # Several patches, at least one of them a blob.
    'yankee-contains': ['fix-build.patch', 'debian-changes'],
    'bravo-contains': ['debian-changes-2.0-3', 'spelling.patch', 'manpage.patch'],
    # No blob at all. The last one mentions the blob name without starting with it.
    'charlie-genuine-single': ['fix-build.patch'],
    'delta-genuine-multi': ['fix-build.patch', 'spelling.patch'],
    'echo-genuine-lookalike': ['revert-debian-changes.patch'],
}


def _build_fixture_corpus(corpus_dir, package_patches):
    """Lay down ``patches.jsonl`` (every package at version ``1.0-1``) and a minimal ``packages.jsonl``."""
    os.makedirs(corpus_dir, exist_ok=True)

    with open(os.path.join(corpus_dir, 'patches.jsonl'), 'w', encoding='utf-8') as handle:
        for package, patch_names in package_patches.items():
            for index, patch_name in enumerate(patch_names):
                handle.write(json.dumps({
                    'source_package': package,
                    'version': '1.0-1',
                    'patch_name': patch_name,
                    'raw_sha256': '%s-%d' % (package, index),
                }) + '\n')

    # Only its mtime is read.
    with open(os.path.join(corpus_dir, 'packages.jsonl'), 'w', encoding='utf-8') as handle:
        handle.write('{}\n')


class BlobShapeMeasureTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        self.corpus_dir = os.path.join(tempdir.name, 'corpus')
        _build_fixture_corpus(self.corpus_dir, _PACKAGE_PATCHES)
        self.report = measure.build_report(self.corpus_dir)

    def test_corpus_build_date_is_the_packages_mtime_in_utc(self):
        packages = os.path.join(self.corpus_dir, 'packages.jsonl')
        os.utime(packages, (1750000000, 1750000000))
        os.utime(os.path.join(self.corpus_dir, 'patches.jsonl'), (1700000000, 1700000000))
        self.assertEqual('2025-06-15T15:06:40+00:00', measure.build_report(self.corpus_dir)['corpus_build_date'])

    # -- the two populations ------------------------------------------------

    def test_single_blob_is_exactly_the_lone_blob_packages(self):
        # Includes the versioned and suffixed blob names; excludes every package whose lone
        # patch is not a blob.
        self.assertEqual(
            ['alpha-single-suffixed', 'mike-single-versioned', 'zulu-single'],
            self.report['single_blob'])
        self.assertEqual(3, self.report['single_blob_count'])

    def test_contains_blob_is_exactly_the_multi_patch_blob_carriers(self):
        self.assertEqual(['bravo-contains', 'yankee-contains'], self.report['contains_blob'])
        self.assertEqual(2, self.report['contains_blob_count'])

    def test_a_lone_genuine_patch_is_not_a_single_blob(self):
        corpus_dir = os.path.join(os.path.dirname(self.corpus_dir), 'one-genuine')
        _build_fixture_corpus(corpus_dir, {'foxtrot': ['fix-build.patch']})
        report = measure.build_report(corpus_dir)
        self.assertEqual([], report['single_blob'])
        self.assertEqual([], report['contains_blob'])

    def test_lists_are_sorted(self):
        for key in ('single_blob', 'contains_blob'):
            self.assertEqual(sorted(self.report[key]), self.report[key])

    def test_populations_are_disjoint(self):
        self.assertEqual(set(), set(self.report['single_blob']) & set(self.report['contains_blob']))

    # -- corpus size versus walk size ---------------------------------------

    def test_full_walk_examines_the_whole_corpus(self):
        self.assertEqual(len(_PACKAGE_PATCHES), self.report['patched_packages'])
        self.assertEqual(len(_PACKAGE_PATCHES), self.report['packages_examined'])

    def test_limit_narrows_the_walk_but_not_the_corpus_size(self):
        report = measure.build_report(self.corpus_dir, limit=2)
        self.assertEqual(len(_PACKAGE_PATCHES), report['patched_packages'])
        self.assertEqual(2, report['packages_examined'])
        # The first two in name order are alpha-single-suffixed and bravo-contains.
        self.assertEqual(['alpha-single-suffixed'], report['single_blob'])
        self.assertEqual(['bravo-contains'], report['contains_blob'])


class MultiVersionTestCase(testtools.TestCase):

    def _report(self, rows):
        """``rows`` is ``[(package, version, [patch_name, ...]), ...]``."""
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        _build_fixture_corpus(tempdir.name, {})
        with open(os.path.join(tempdir.name, 'patches.jsonl'), 'w', encoding='utf-8') as handle:
            for package, version, names in rows:
                for name in names:
                    handle.write(json.dumps({'source_package': package, 'version': version, 'patch_name': name}) + '\n')
        return tempdir.name, measure.build_report(tempdir.name)

    def test_newest_version_in_debian_order_is_classified(self):
        # 1.10-1 is newer than 1.9-1, though it sorts first as a string.
        _, report = self._report([
            ('pkg', '1.9-1', ['debian-changes']),
            ('pkg', '1.10-1', ['fix.patch', 'other.patch']),
        ])
        self.assertEqual([], report['single_blob'])
        self.assertEqual([], report['contains_blob'])
        self.assertEqual(1, report['packages_with_multiple_versions'])

    def test_epoch_and_tilde_ordering(self):
        _, report = self._report([
            ('epoch', '1:0.1-1', ['debian-changes']),
            ('epoch', '9.0-1', ['fix.patch']),
            ('tilde', '2.0~rc1-1', ['fix.patch']),
            ('tilde', '2.0-1', ['debian-changes']),
        ])
        self.assertEqual(['epoch', 'tilde'], report['single_blob'])

    def test_single_version_packages_are_not_counted(self):
        _, report = self._report([('one', '1.0-1', ['fix.patch']), ('two', '2.0-1', ['debian-changes'])])
        self.assertEqual(0, report['packages_with_multiple_versions'])
        self.assertEqual(['two'], report['single_blob'])

    def test_duplicate_rows_do_not_change_the_classification(self):
        _, report = self._report([
            ('dup', '1.0-1', ['debian-changes', 'debian-changes']),
        ])
        self.assertEqual(['dup'], report['single_blob'])
        self.assertEqual([], report['contains_blob'])

    def test_non_string_patch_name_names_the_row(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        _build_fixture_corpus(tempdir.name, {})
        with open(os.path.join(tempdir.name, 'patches.jsonl'), 'w', encoding='utf-8') as handle:
            handle.write(json.dumps({'source_package': 'bad', 'version': '1.0-1', 'patch_name': None}) + '\n')
        exc = self.assertRaises(ValueError, measure.build_report, tempdir.name)
        self.assertIn('patches.jsonl:1:', str(exc))

    def test_unparseable_version_names_the_row(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        _build_fixture_corpus(tempdir.name, {})
        with open(os.path.join(tempdir.name, 'patches.jsonl'), 'w', encoding='utf-8') as handle:
            handle.write(json.dumps({'source_package': 'bad', 'version': 'not a version!', 'patch_name': 'x'}) + '\n')
        exc = self.assertRaises(ValueError, measure.build_report, tempdir.name)
        self.assertIn('patches.jsonl:1:', str(exc))


class MainTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        self.tempdir = tempdir.name
        self.corpus_dir = os.path.join(self.tempdir, 'corpus')
        _build_fixture_corpus(self.corpus_dir, _PACKAGE_PATCHES)

    def test_output_is_deterministic_sorted_json(self):
        first = os.path.join(self.tempdir, 'first.json')
        second = os.path.join(self.tempdir, 'second.json')
        self.assertEqual(0, measure.main([self.corpus_dir, '--output', first]))
        self.assertEqual(0, measure.main([self.corpus_dir, '--output', second]))
        with open(first, 'rb') as handle:
            first_bytes = handle.read()
        with open(second, 'rb') as handle:
            self.assertEqual(first_bytes, handle.read())
        self.assertTrue(first_bytes.endswith(b'}\n'))
        loaded = json.loads(first_bytes)
        self.assertEqual(json.dumps(loaded, sort_keys=True, indent=2) + '\n', first_bytes.decode('utf-8'))

    def test_non_positive_limit_exits_2(self):
        self.assertEqual(2, measure.main([self.corpus_dir, '--limit', '-5']))
        self.assertEqual(2, measure.main([self.corpus_dir, '--limit', '0']))

    def test_missing_corpus_exits_2(self):
        self.assertEqual(2, measure.main([os.path.join(self.tempdir, 'nowhere')]))

    def test_malformed_row_names_its_line(self):
        with open(os.path.join(self.corpus_dir, 'patches.jsonl'), 'a', encoding='utf-8') as handle:
            handle.write('{not json\n')
        exc = self.assertRaises(ValueError, measure.build_report, self.corpus_dir)
        self.assertIn('patches.jsonl:%d:' % (sum(len(v) for v in _PACKAGE_PATCHES.values()) + 1), str(exc))
