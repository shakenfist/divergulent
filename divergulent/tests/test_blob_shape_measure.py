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
    os.path.dirname(__file__), '..', '..', 'tools', 'blob-shape', 'measure.py')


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
    """Lay down ``patches.jsonl`` and a minimal ``packages.jsonl``."""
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
        self.assertEqual(len(_PACKAGE_PATCHES), self.report['total_packages'])
        self.assertEqual(len(_PACKAGE_PATCHES), self.report['packages_examined'])

    def test_limit_narrows_the_walk_but_not_the_corpus_size(self):
        report = measure.build_report(self.corpus_dir, limit=2)
        self.assertEqual(len(_PACKAGE_PATCHES), report['total_packages'])
        self.assertEqual(2, report['packages_examined'])
        # The first two in name order are alpha-single-suffixed and bravo-contains.
        self.assertEqual(['alpha-single-suffixed'], report['single_blob'])
        self.assertEqual(['bravo-contains'], report['contains_blob'])
