'''sources.debian.org adapter: the divergence axis.

Reads each installed source package's quilt patch series from the
sources.debian.org patches API, fetches each patch's content, and classifies it
with DEP-3 to count carried Debian-only patches versus forwarded ones.

Native packages have no upstream/Debian split (NATIVE). Packages we cannot
resolve, or whose source format is not a quilt series, are UNKNOWN — never
reported as zero-divergence.

Raw patch content lives under the Debian pool path (e.g.
/data/main/b/bash/<version>/debian/patches/...). Rather than reconstruct that
pool prefix (area + hashed directory) ourselves, we ask the file-info API for
one patch's ``raw_url`` and derive the shared directory base from it.
'''
from __future__ import annotations

import enum
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from divergulent import dep3
from divergulent.classify import fingerprint
from divergulent.dep3 import BugRef, PatchClass
from divergulent.http import HttpClient


SOURCES_BASE = 'https://sources.debian.org'
SERIES_NAMESPACE = 'debian-patches-series'
BASE_NAMESPACE = 'debian-patches-base'
PATCH_NAMESPACE = 'debian-patches-file'
PATCHES_MARKER = '/debian/patches/'
# Patch content for a fixed (package, version) is immutable, so cache it for a
# long time.
CACHE_TTL_SECONDS = 30 * 24 * 60 * 60  # 30 days
# dpkg names the diff it generates for an undeclared change ``debian-changes``,
# optionally suffixed with the version and/or ``.patch``.
COLLAPSED_PATCH_PREFIX = 'debian-changes'
# The patches API renders at most this many entries in its ``patches`` array,
# however long the series is; see ``_patch_count``.
SERIES_RENDER_CAP = 60


class DivergenceState(enum.Enum):
    PATCHED = 'patched'    # carries one or more patches
    CLEAN = 'clean'        # quilt package with an empty series
    NATIVE = 'native'      # native package: no upstream/Debian split
    UNKNOWN = 'unknown'    # could not be resolved / not a quilt series


class PatchSeriesShape(enum.Enum):
    SINGLE_BLOB = 'single-blob'      # the whole Debian delta is one generated patch
    CARRIES_BLOB = 'carries-blob'    # a generated patch in a series of several
    NO_BLOB = 'no-blob'              # every patch in the series is a maintained one
    UNKNOWN = 'unknown'              # unresolved, not a quilt series, or a series not seen whole


@dataclass(frozen=True)
class DivergenceSummary:
    source_package: str
    version: str
    source_format: str | None
    total: int
    state: DivergenceState
    # UNKNOWN by default because a caller that did not supply a shape has not
    # established that the series is free of generated patches.
    shape: PatchSeriesShape = PatchSeriesShape.UNKNOWN


@dataclass(frozen=True)
class PatchDetail:
    name: str
    patch_class: PatchClass
    description: str | None
    forwarded: str | None
    bugs: list[BugRef]
    # The content fingerprint (bare hex digest) of the normalised diff body, or
    # None when the patch text could not be fetched. This is the join key into the
    # published classification bundle: the client HASHES the patch it already
    # fetched (hashing is not classifying) and looks the verdict up.
    fingerprint: str | None = None


@dataclass(frozen=True)
class PackagePatches:
    source_package: str
    version: str
    source_format: str | None
    state: DivergenceState
    patches: list[PatchDetail]


def patch_detail(name: str, text: str) -> PatchDetail:
    '''Build a PatchDetail from a patch's raw text via DEP-3.

    Also computes the content fingerprint (the same normalised-diff hash the
    curation side keys the classification ledger on) so the client can look the
    patch's verdict up in the published bundle. Hashing the diff is not
    classifying it: no rule and no LLM runs here.
    '''
    fields = dep3.parse_header(text)
    _version, digest = fingerprint.fingerprint(text)
    return PatchDetail(
        name=name,
        patch_class=dep3.classify(text, name),
        description=fields.get('description') or fields.get('subject'),
        forwarded=fields.get('forwarded'),
        bugs=dep3.bug_references(text),
        fingerprint=digest)


def is_collapsed_patch(name: str) -> bool:
    """Whether a series entry is a diff dpkg generated over the whole Debian delta.

    A series entry may name a patch inside a subdirectory, so the prefix is
    matched against the basename.
    """
    return name.rsplit('/', 1)[-1].startswith(COLLAPSED_PATCH_PREFIX)


def _series_truncated(names: Sequence[str], count: int | None) -> bool:
    """Whether ``names`` may be short of the series it was rendered from.

    An absent or unusable ``count`` cannot rule truncation out, so a full-looking
    rendered list is treated as partial.
    """
    if isinstance(count, int):
        return count > len(names)
    return len(names) >= SERIES_RENDER_CAP


def series_shape(names: Sequence[Any], count: int | None = None) -> PatchSeriesShape:
    """Classify a rendered patch series by the generated patches in it.

    ``names`` is the series as the patches API rendered it and ``count`` its true
    length. A collapsed patch among the names rendered settles the question
    whether or not the rest of the series was rendered; its absence settles
    nothing unless the whole series was seen, so a partial series with no
    collapsed patch in it is UNKNOWN and never NO_BLOB. A malformed series (not a
    list) or entry (not a string) is unreadable, so that is UNKNOWN too.
    """
    if not isinstance(names, (list, tuple)) or not all(isinstance(name, str) for name in names):
        return PatchSeriesShape.UNKNOWN
    truncated = _series_truncated(names, count)
    if any(is_collapsed_patch(name) for name in names):
        if len(names) == 1 and not truncated:
            return PatchSeriesShape.SINGLE_BLOB
        return PatchSeriesShape.CARRIES_BLOB
    if truncated:
        return PatchSeriesShape.UNKNOWN
    return PatchSeriesShape.NO_BLOB


def _quote(value: str) -> str:
    return urllib.parse.quote(value, safe='')


class DebianPatchesSource:
    '''Measure carried-patch divergence of a source package via sources.debian.org.'''

    name = 'debian-patches'

    def __init__(self, http_client: HttpClient) -> None:
        self._http = http_client

    def _series_url(self, source_package: str, version: str) -> str:
        return f'{SOURCES_BASE}/patches/api/{_quote(source_package)}/{_quote(version)}/'

    def _file_api_url(self, source_package: str, version: str, patch_name: str) -> str:
        # The file-info API requires a trailing slash. Patch names may contain
        # subdirectories, so keep their slashes.
        name = urllib.parse.quote(patch_name)
        return f'{SOURCES_BASE}/api/src/{_quote(source_package)}/{_quote(version)}/debian/patches/{name}/'

    def lookup(self, source_package: str, version: str) -> dict | None:
        '''Return the patches-API JSON for one source package version, or None.'''
        data = self._http.get_json(
            self._series_url(source_package, version),
            cache_namespace=SERIES_NAMESPACE,
            cache_key=f'{source_package}:{version}',
            ttl_seconds=CACHE_TTL_SECONDS)
        return data if isinstance(data, dict) else None

    def _raw_base(self, source_package: str, version: str, sample_patch: str) -> str | None:
        '''Discover the raw-content directory base via one patch's raw_url.'''
        info = self._http.get_json(
            self._file_api_url(source_package, version, sample_patch),
            cache_namespace=BASE_NAMESPACE,
            cache_key=f'base:{source_package}:{version}',
            ttl_seconds=CACHE_TTL_SECONDS)
        if not isinstance(info, dict):
            return None
        raw_url = info.get('raw_url')
        if not isinstance(raw_url, str) or PATCHES_MARKER not in raw_url:
            return None
        base_path = raw_url[:raw_url.index(PATCHES_MARKER) + len(PATCHES_MARKER)]
        return SOURCES_BASE + base_path

    def _series(self, source_package: str, version: str):
        '''Resolve the patches-API info and the version the API accepted.

        sources.debian.org may or may not include the epoch in the path, so we
        try the version as installed, then with the epoch stripped.
        '''
        for candidate in self._candidate_versions(version):
            info = self.lookup(source_package, candidate)
            if info is not None:
                return info, candidate
        return None, version

    def _detail(self, base: str | None, source_package: str, version: str, patch_name: str) -> PatchDetail:
        text = None
        if base is not None:
            text = self._http.get_text(
                base + urllib.parse.quote(patch_name),
                cache_namespace=PATCH_NAMESPACE,
                cache_key=f'{source_package}:{version}:{patch_name}',
                ttl_seconds=CACHE_TTL_SECONDS)
        if text is None:
            return PatchDetail(patch_name, PatchClass.UNKNOWN, None, None, [])
        return patch_detail(patch_name, text)

    @staticmethod
    def _interpret(info: dict):
        '''Derive (source_format, patch_names, state) from a patches-API result.

        A non-quilt, non-native format (e.g. 1.0) with no series is UNKNOWN:
        divergence is not captured by a quilt series, so we do not claim clean.
        '''
        source_format = info.get('format')
        fmt = (source_format or '').lower()
        names = info.get('patches') or []
        if 'native' in fmt:
            return source_format, names, DivergenceState.NATIVE
        if names:
            return source_format, names, DivergenceState.PATCHED
        if 'quilt' in fmt:
            return source_format, names, DivergenceState.CLEAN
        return source_format, names, DivergenceState.UNKNOWN

    def summary(self, source_package: str, version: str) -> DivergenceSummary:
        '''Cheap divergence overview: one request, the patch count and state.

        Uses only the patches API (format + count + names); it does not fetch
        or classify patch bodies. The names also give the series' shape, so that
        costs no request. Use ``details()`` for per-patch classification.
        '''
        info, _ = self._series(source_package, version)
        if info is None:
            return DivergenceSummary(
                source_package, version, None, 0, DivergenceState.UNKNOWN, PatchSeriesShape.UNKNOWN)
        source_format, names, state = self._interpret(info)
        if state == DivergenceState.PATCHED:
            total = self._patch_count(info, names)
            shape = series_shape(names, info.get('count'))
        else:
            # A native or clean package has no series to collapse; a package we
            # could not resolve has a series we know nothing about.
            total = 0
            shape = PatchSeriesShape.NO_BLOB
            if state == DivergenceState.UNKNOWN:
                shape = PatchSeriesShape.UNKNOWN
            elif state == DivergenceState.CLEAN and self._count_exceeds(info, names):
                # Rendered empty but the API reports patches: the series was not seen.
                shape = PatchSeriesShape.UNKNOWN
        return DivergenceSummary(source_package, version, source_format, total, state, shape)

    @staticmethod
    def _count_exceeds(info: dict, names) -> bool:
        count = info.get('count')
        return isinstance(count, int) and count > len(names)

    @staticmethod
    def _patch_count(info: dict, names) -> int:
        '''True carried-patch count for a PATCHED package.

        The patches API renders at most SERIES_RENDER_CAP entries in its
        ``patches`` array (and occasionally drops one it cannot display), so
        ``len(names)`` undercounts every heavily-patched package. The top-level
        ``count`` field carries the full ``debian/patches/series`` length, so
        trust it when present and at least as large as what we rendered;
        otherwise fall back to the rendered list.
        '''
        count = info.get('count')
        if isinstance(count, int) and count >= len(names):
            return count
        return len(names)

    def details(self, source_package: str, version: str) -> PackagePatches:
        '''Return per-patch detail for an installed source package version.'''
        info, effective = self._series(source_package, version)
        if info is None:
            return PackagePatches(source_package, version, None, DivergenceState.UNKNOWN, [])

        source_format, names, state = self._interpret(info)
        if state == DivergenceState.PATCHED:
            base = self._raw_base(source_package, effective, names[0])
            patches = [self._detail(base, source_package, effective, name) for name in names]
            return PackagePatches(source_package, version, source_format, state, patches)
        return PackagePatches(source_package, version, source_format, state, [])

    @staticmethod
    def _candidate_versions(version: str):
        yield version
        if ':' in version:
            yield version.split(':', 1)[1]
