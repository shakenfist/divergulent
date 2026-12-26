import testtools

from divergulent.dep3 import PatchClass
from divergulent.sources import debian_patches
from divergulent.sources.base import Source
from divergulent.sources.debian_patches import (
    SERIES_RENDER_CAP, DebianPatchesSource, DivergenceState, PatchSeriesShape, is_collapsed_patch, series_shape)


DEBIAN_ONLY = 'Description: distro tweak\nForwarded: not-needed\nOrigin: vendor\n\n--- a/x\n'
FORWARDED = 'Description: upstreamable\nForwarded: https://lists.example/1\n\n--- a/x\n'
WITH_BUG = 'Description: fix thing\nForwarded: yes\nBug-Debian: https://bugs.debian.org/123\n\n--- a/x\n'
BARE = '--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n'


def _raw_url(pkg, version, name, area='main', prefix=None):
    prefix = prefix or pkg[0]
    return {'raw_url': f'/data/{area}/{prefix}/{pkg}/{version}/debian/patches/{name}'}


class FakeHttp:
    def __init__(self, json_by_key=None, text_by_key=None):
        self.json_by_key = json_by_key or {}
        self.text_by_key = text_by_key or {}
        self.json_calls = []
        self.text_calls = []

    def get_json(self, url, *, cache_namespace, cache_key, ttl_seconds):
        self.json_calls.append(cache_key)
        return self.json_by_key.get(cache_key)

    def get_text(self, url, *, cache_namespace, cache_key, ttl_seconds):
        self.text_calls.append(cache_key)
        return self.text_by_key.get(cache_key)


class UrlTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        self.source = DebianPatchesSource(FakeHttp())

    def test_series_url_encodes_epoch_and_plus(self):
        url = self.source._series_url('foo', '1:2.3+dfsg-4')
        self.assertEqual('https://sources.debian.org/patches/api/foo/1%3A2.3%2Bdfsg-4/', url)

    def test_file_api_url_has_trailing_slash(self):
        url = self.source._file_api_url('foo', '1.2-1', 'fix.patch')
        self.assertEqual('https://sources.debian.org/api/src/foo/1.2-1/debian/patches/fix.patch/', url)

    def test_raw_base_derived_from_pool_raw_url(self):
        http = FakeHttp(json_by_key={'base:bash:5.2-1': _raw_url('bash', '5.2-1', 'a.patch', prefix='b')})
        base = DebianPatchesSource(http)._raw_base('bash', '5.2-1', 'a.patch')
        self.assertEqual('https://sources.debian.org/data/main/b/bash/5.2-1/debian/patches/', base)


def _counts(package):
    debian_only = sum(1 for p in package.patches if p.patch_class == PatchClass.DEBIAN_ONLY)
    forwarded = sum(1 for p in package.patches if p.patch_class == PatchClass.FORWARDED)
    unknown = sum(1 for p in package.patches if p.patch_class == PatchClass.UNKNOWN)
    return debian_only, forwarded, unknown


class DetailsClassificationTestCase(testtools.TestCase):

    def test_patched_classes(self):
        http = FakeHttp(
            json_by_key={
                'foo:1.2-1': {'format': '3.0 (quilt)', 'patches': ['a.patch', 'b.patch', 'c.patch']},
                'base:foo:1.2-1': _raw_url('foo', '1.2-1', 'a.patch'),
            },
            text_by_key={
                'foo:1.2-1:a.patch': DEBIAN_ONLY,
                'foo:1.2-1:b.patch': FORWARDED,
                'foo:1.2-1:c.patch': BARE,
            })
        package = DebianPatchesSource(http).details('foo', '1.2-1')
        self.assertEqual(DivergenceState.PATCHED, package.state)
        self.assertEqual(3, len(package.patches))
        self.assertEqual((1, 1, 1), _counts(package))

    def test_epoch_stripped_fallback(self):
        # The full epoch version 404s; the epoch-stripped one resolves.
        http = FakeHttp(
            json_by_key={
                'foo:2.3-4': {'format': '3.0 (quilt)', 'patches': ['a.patch']},
                'base:foo:2.3-4': _raw_url('foo', '2.3-4', 'a.patch'),
            },
            text_by_key={'foo:2.3-4:a.patch': DEBIAN_ONLY})
        package = DebianPatchesSource(http).details('foo', '1:2.3-4')
        self.assertEqual(DivergenceState.PATCHED, package.state)
        self.assertEqual(PatchClass.DEBIAN_ONLY, package.patches[0].patch_class)
        # The reported version remains the installed one, including the epoch.
        self.assertEqual('1:2.3-4', package.version)

    def test_unreadable_patch_is_unknown(self):
        http = FakeHttp(
            json_by_key={
                'foo:1.2-1': {'format': '3.0 (quilt)', 'patches': ['a.patch']},
                'base:foo:1.2-1': _raw_url('foo', '1.2-1', 'a.patch'),
            },
            text_by_key={})  # patch content fetch returns None
        package = DebianPatchesSource(http).details('foo', '1.2-1')
        self.assertEqual(PatchClass.UNKNOWN, package.patches[0].patch_class)

    def test_undiscoverable_base_all_unknown(self):
        # The series resolves but the raw-content base cannot be discovered.
        http = FakeHttp(
            json_by_key={'foo:1.2-1': {'format': '3.0 (quilt)', 'patches': ['a.patch', 'b.patch']}})
        package = DebianPatchesSource(http).details('foo', '1.2-1')
        self.assertEqual(2, len(package.patches))
        self.assertTrue(all(p.patch_class == PatchClass.UNKNOWN for p in package.patches))

    def test_filename_heuristic_marks_debian_only(self):
        # A bare diff with no DEP-3, but a deb-* filename, is Debian-only.
        http = FakeHttp(
            json_by_key={
                'foo:1.2-1': {'format': '3.0 (quilt)', 'patches': ['deb-tweak.diff']},
                'base:foo:1.2-1': _raw_url('foo', '1.2-1', 'deb-tweak.diff'),
            },
            text_by_key={'foo:1.2-1:deb-tweak.diff': BARE})
        package = DebianPatchesSource(http).details('foo', '1.2-1')
        self.assertEqual(PatchClass.DEBIAN_ONLY, package.patches[0].patch_class)

    def test_is_a_source(self):
        self.assertIsInstance(DebianPatchesSource(FakeHttp()), Source)
        self.assertEqual('debian-patches', debian_patches.DebianPatchesSource.name)


# Generated-patch basenames taken from the measured corpus: the bare name, the
# suffixed name, a version suffix carrying an epoch colon, and one carrying both
# a version and the suffix.
REAL_COLLAPSED_NAMES = [
    'debian-changes',
    'debian-changes.patch',
    'debian-changes-1:3.42-1',
    'debian-changes-1.3.9-6.1.patch',
]


class CollapsedPatchTestCase(testtools.TestCase):

    def test_real_basenames_are_collapsed(self):
        for name in REAL_COLLAPSED_NAMES:
            self.assertTrue(is_collapsed_patch(name), name)

    def test_maintained_names_are_not_collapsed(self):
        for name in ['fix-build.patch', 'series', '0001-upstream-fix.diff', 'changes.patch']:
            self.assertFalse(is_collapsed_patch(name), name)

    def test_prefix_must_begin_the_basename(self):
        # Containing the prefix is not carrying it: this is a hand-written patch.
        self.assertFalse(is_collapsed_patch('fix-debian-changes.patch'))

    def test_collapsed_patch_in_a_subdirectory(self):
        self.assertTrue(is_collapsed_patch('debian/patches/debian-changes'))
        self.assertFalse(is_collapsed_patch('debian-changes/fix.patch'))


def _capped_names(n=SERIES_RENDER_CAP):
    return ['p%03d.patch' % i for i in range(n)]


class SeriesShapeTestCase(testtools.TestCase):

    def test_lone_collapsed_patch_is_single_blob(self):
        self.assertEqual(PatchSeriesShape.SINGLE_BLOB, series_shape(['debian-changes'], 1))

    def test_each_real_basename_alone_is_single_blob(self):
        for name in REAL_COLLAPSED_NAMES:
            self.assertEqual(PatchSeriesShape.SINGLE_BLOB, series_shape([name], 1), name)

    def test_collapsed_patch_among_maintained_ones_carries_blob(self):
        names = ['0001-fix.patch', 'debian-changes-1.3.9-6.1.patch', 'README.patch']
        self.assertEqual(PatchSeriesShape.CARRIES_BLOB, series_shape(names, 3))

    def test_all_generated_multi_entry_series_carries_blob(self):
        names = ['debian-changes-1.0-1', 'debian-changes-1.0-2', 'debian-changes-1.0-3']
        self.assertEqual(PatchSeriesShape.CARRIES_BLOB, series_shape(names, 3))

    def test_non_list_series_is_unknown(self):
        self.assertEqual(PatchSeriesShape.UNKNOWN, series_shape('a.patch', 7))

    def test_fully_rendered_maintained_series_is_no_blob(self):
        self.assertEqual(PatchSeriesShape.NO_BLOB, series_shape(['a.patch', 'b.patch'], 2))

    def test_truncated_series_without_collapsed_patch_is_unknown(self):
        # The names we were shown are clean, but they are not the whole series,
        # so a collapsed patch cannot be ruled out.
        self.assertEqual(PatchSeriesShape.UNKNOWN, series_shape(_capped_names(), 148))

    def test_truncated_series_with_collapsed_patch_still_carries_blob(self):
        names = _capped_names(SERIES_RENDER_CAP - 1) + ['debian-changes']
        self.assertEqual(PatchSeriesShape.CARRIES_BLOB, series_shape(names, 148))

    def test_malformed_entry_is_unknown_not_a_crash(self):
        for names in (['a.patch', None], [{'name': 'x'}], ['debian-changes', 3]):
            self.assertEqual(PatchSeriesShape.UNKNOWN, series_shape(names, len(names)), names)

    def test_absent_count_with_full_looking_list_is_unknown(self):
        self.assertEqual(PatchSeriesShape.UNKNOWN, series_shape(_capped_names()))

    def test_absent_count_with_short_list_is_no_blob(self):
        self.assertEqual(PatchSeriesShape.NO_BLOB, series_shape(_capped_names(SERIES_RENDER_CAP - 1)))

    def test_one_rendered_blob_with_a_larger_count_carries_blob(self):
        # There are patches behind the one we were shown; the series is not it.
        self.assertEqual(PatchSeriesShape.CARRIES_BLOB, series_shape(['debian-changes'], 7))

    def test_unusable_count_leaves_a_short_list_trusted(self):
        self.assertEqual(PatchSeriesShape.NO_BLOB, series_shape(['a.patch'], None))


class SummaryTestCase(testtools.TestCase):

    def test_non_quilt_without_series_is_unknown(self):
        http = FakeHttp(json_by_key={'foo:1.2-1': {'format': '1.0', 'patches': []}})
        self.assertEqual(DivergenceState.UNKNOWN, DebianPatchesSource(http).summary('foo', '1.2-1').state)

    def test_patched_counts_in_one_request(self):
        http = FakeHttp(json_by_key={'foo:1.2-1': {'format': '3.0 (quilt)', 'patches': ['a.patch', 'b.patch']}})
        summary = DebianPatchesSource(http).summary('foo', '1.2-1')
        self.assertEqual(DivergenceState.PATCHED, summary.state)
        self.assertEqual(2, summary.total)
        # Only the series request: no base discovery, no patch bodies.
        self.assertEqual(1, len(http.json_calls))
        self.assertEqual([], http.text_calls)

    def test_count_field_overrides_capped_list(self):
        # The patches array is capped at 60; the count field carries the real
        # series length (e.g. grub2: 148 patches, 60 rendered).
        http = FakeHttp(json_by_key={
            'foo:1.2-1': {'format': '3.0 (quilt)', 'count': 148,
                          'patches': ['p%03d.patch' % i for i in range(60)]}})
        summary = DebianPatchesSource(http).summary('foo', '1.2-1')
        self.assertEqual(DivergenceState.PATCHED, summary.state)
        self.assertEqual(148, summary.total)

    def test_count_field_used_when_above_rendered(self):
        # Even uncapped, the rendered list can drop entries it cannot display
        # (e.g. bash: count 29, only 27 rendered). Trust count.
        http = FakeHttp(json_by_key={
            'foo:1.2-1': {'format': '3.0 (quilt)', 'count': 29,
                          'patches': ['p%03d.patch' % i for i in range(27)]}})
        self.assertEqual(29, DebianPatchesSource(http).summary('foo', '1.2-1').total)

    def test_count_absent_falls_back_to_rendered_list(self):
        http = FakeHttp(json_by_key={
            'foo:1.2-1': {'format': '3.0 (quilt)', 'patches': ['a.patch', 'b.patch']}})
        self.assertEqual(2, DebianPatchesSource(http).summary('foo', '1.2-1').total)

    def test_count_below_rendered_falls_back_to_list(self):
        # Defensive: if count is somehow smaller than what we rendered, the
        # rendered list is the better lower bound.
        http = FakeHttp(json_by_key={
            'foo:1.2-1': {'format': '3.0 (quilt)', 'count': 1,
                          'patches': ['a.patch', 'b.patch', 'c.patch']}})
        self.assertEqual(3, DebianPatchesSource(http).summary('foo', '1.2-1').total)

    def test_native(self):
        http = FakeHttp(json_by_key={'foo:1.2': {'format': '3.0 (native)', 'patches': []}})
        summary = DebianPatchesSource(http).summary('foo', '1.2')
        self.assertEqual(DivergenceState.NATIVE, summary.state)
        self.assertEqual(0, summary.total)

    def test_count_ignored_when_not_patched(self):
        # A stray count on a non-PATCHED result must not leak into the total.
        http = FakeHttp(json_by_key={'foo:1.2': {'format': '3.0 (native)', 'count': 5, 'patches': []}})
        self.assertEqual(0, DebianPatchesSource(http).summary('foo', '1.2').total)

    def test_clean(self):
        http = FakeHttp(json_by_key={'foo:1.2-1': {'format': '3.0 (quilt)', 'patches': []}})
        self.assertEqual(DivergenceState.CLEAN, DebianPatchesSource(http).summary('foo', '1.2-1').state)

    def test_unresolved(self):
        self.assertEqual(
            DivergenceState.UNKNOWN, DebianPatchesSource(FakeHttp()).summary('foo', '1.2-1').state)

    def test_shape_single_blob(self):
        http = FakeHttp(json_by_key={
            'foo:1.2-1': {'format': '3.0 (quilt)', 'count': 1, 'patches': ['debian-changes']}})
        summary = DebianPatchesSource(http).summary('foo', '1.2-1')
        self.assertEqual(DivergenceState.PATCHED, summary.state)
        self.assertEqual(1, summary.total)
        self.assertEqual(PatchSeriesShape.SINGLE_BLOB, summary.shape)

    def test_shape_carries_blob(self):
        http = FakeHttp(json_by_key={
            'foo:1.2-1': {'format': '3.0 (quilt)', 'count': 3,
                          'patches': ['0001-fix.patch', 'debian-changes-1:3.42-1', 'b.patch']}})
        self.assertEqual(PatchSeriesShape.CARRIES_BLOB, DebianPatchesSource(http).summary('foo', '1.2-1').shape)

    def test_shape_no_blob(self):
        http = FakeHttp(json_by_key={
            'foo:1.2-1': {'format': '3.0 (quilt)', 'count': 2, 'patches': ['a.patch', 'b.patch']}})
        self.assertEqual(PatchSeriesShape.NO_BLOB, DebianPatchesSource(http).summary('foo', '1.2-1').shape)

    def test_shape_unknown_when_series_capped_and_clean(self):
        http = FakeHttp(json_by_key={
            'foo:1.2-1': {'format': '3.0 (quilt)', 'count': 148, 'patches': _capped_names()}})
        summary = DebianPatchesSource(http).summary('foo', '1.2-1')
        self.assertEqual(148, summary.total)
        self.assertEqual(PatchSeriesShape.UNKNOWN, summary.shape)

    def test_shape_carries_blob_when_series_capped(self):
        names = _capped_names(SERIES_RENDER_CAP - 1) + ['debian-changes']
        http = FakeHttp(json_by_key={
            'foo:1.2-1': {'format': '3.0 (quilt)', 'count': 148, 'patches': names}})
        self.assertEqual(PatchSeriesShape.CARRIES_BLOB, DebianPatchesSource(http).summary('foo', '1.2-1').shape)

    def test_shape_of_clean_series_is_no_blob(self):
        http = FakeHttp(json_by_key={'foo:1.2-1': {'format': '3.0 (quilt)', 'patches': []}})
        summary = DebianPatchesSource(http).summary('foo', '1.2-1')
        self.assertEqual(DivergenceState.CLEAN, summary.state)
        self.assertEqual(PatchSeriesShape.NO_BLOB, summary.shape)

    def test_empty_render_with_positive_count_is_unknown_shape(self):
        http = FakeHttp(json_by_key={'foo:1.2-1': {'format': '3.0 (quilt)', 'count': 12, 'patches': []}})
        self.assertEqual(PatchSeriesShape.UNKNOWN, DebianPatchesSource(http).summary('foo', '1.2-1').shape)

    def test_shape_of_native_package_is_no_blob(self):
        http = FakeHttp(json_by_key={'foo:1.2': {'format': '3.0 (native)', 'patches': []}})
        summary = DebianPatchesSource(http).summary('foo', '1.2')
        self.assertEqual(DivergenceState.NATIVE, summary.state)
        self.assertEqual(PatchSeriesShape.NO_BLOB, summary.shape)

    def test_shape_of_unknown_state_is_unknown(self):
        http = FakeHttp(json_by_key={'foo:1.2-1': {'format': '1.0', 'patches': []}})
        summary = DebianPatchesSource(http).summary('foo', '1.2-1')
        self.assertEqual(DivergenceState.UNKNOWN, summary.state)
        self.assertEqual(PatchSeriesShape.UNKNOWN, summary.shape)

    def test_shape_of_unresolved_package_is_unknown(self):
        self.assertEqual(
            PatchSeriesShape.UNKNOWN, DebianPatchesSource(FakeHttp()).summary('foo', '1.2-1').shape)


class DetailsTestCase(testtools.TestCase):

    def test_per_patch_detail_with_bug(self):
        http = FakeHttp(
            json_by_key={
                'foo:1.2-1': {'format': '3.0 (quilt)', 'patches': ['a.patch', 'b.patch']},
                'base:foo:1.2-1': _raw_url('foo', '1.2-1', 'a.patch'),
            },
            text_by_key={'foo:1.2-1:a.patch': WITH_BUG, 'foo:1.2-1:b.patch': BARE})
        package = DebianPatchesSource(http).details('foo', '1.2-1')
        self.assertEqual(DivergenceState.PATCHED, package.state)
        self.assertEqual(2, len(package.patches))

        first = package.patches[0]
        self.assertEqual('a.patch', first.name)
        self.assertEqual(PatchClass.FORWARDED, first.patch_class)
        self.assertEqual('fix thing', first.description)
        self.assertEqual(1, len(first.bugs))
        self.assertEqual('debian', first.bugs[0].tracker)

        second = package.patches[1]
        self.assertEqual(PatchClass.UNKNOWN, second.patch_class)
        self.assertEqual([], second.bugs)

    def test_native_has_no_patches(self):
        http = FakeHttp(json_by_key={'foo:1.2': {'format': '3.0 (native)', 'patches': []}})
        package = DebianPatchesSource(http).details('foo', '1.2')
        self.assertEqual(DivergenceState.NATIVE, package.state)
        self.assertEqual([], package.patches)

    def test_unresolved_has_no_patches(self):
        package = DebianPatchesSource(FakeHttp()).details('foo', '1.2-1')
        self.assertEqual(DivergenceState.UNKNOWN, package.state)
        self.assertEqual([], package.patches)
