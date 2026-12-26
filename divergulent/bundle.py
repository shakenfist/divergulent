'''The precomputed cache bundle: schema, writer, and loader.

A bundle is the shareable half of a cold run — staleness and divergence for a
whole Debian release, computed centrally so a client downloads it once instead
of hammering Repology and sources.debian.org. Both axes are functions of
``(source_package, version)`` plus the upstream world, never of the user's
machine, so the data is the same for everyone on a given release.

The bundle is a single gzipped JSON document. ``schema`` versions the envelope
and ``cache_schema`` the per-entry value shape, so a client can refuse a bundle
it does not understand and fall back to the live path rather than misread it.
The data is architecture-independent (divergence lives in the arch-independent
source package); ``built_on`` records the build host purely as provenance.

The dataclass core takes ``generated_at`` and the host facts as plain values
rather than reading the clock or ``uname`` itself, so assembling and
round-tripping a bundle stays offline and deterministic in tests.
'''
from __future__ import annotations

import gzip
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


# Ceiling on a bundle's DECOMPRESSED size; real bundles are a few tens of MB.
MAX_BUNDLE_BYTES = 512 * 1024 * 1024

# Envelope schema: the top-level shape (keys below). Bump when that changes.
SCHEMA_VERSION = 1
# Per-entry value schema: the shape of each divergence value. Bump when the
# staleness/divergence value layout changes without the envelope changing.
CACHE_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class Bundle:
    '''A precomputed staleness + divergence dataset for one Debian release.

    ``staleness`` maps a source package name to its newest upstream version (a
    bare string, as Repology reports it). ``divergence`` maps a source package
    name to ``{version, format, total, state, shape}`` for one specific version
    — a client uses it only when the installed source version matches, since
    divergence is version-specific. ``shape`` is optional: a bundle written
    before it existed carries no such key, which a reader must take as unknown
    rather than as a series free of generated patches.
    '''

    schema: int
    cache_schema: int
    generated_at: str
    release: str
    repology_repo: str
    built_on: dict[str, str]
    staleness: dict[str, str]
    divergence: dict[str, dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            'schema': self.schema,
            'cache_schema': self.cache_schema,
            'generated_at': self.generated_at,
            'release': self.release,
            'repology_repo': self.repology_repo,
            'built_on': self.built_on,
            'staleness': self.staleness,
            'divergence': self.divergence,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> 'Bundle':
        return cls(
            schema=data['schema'],
            cache_schema=data['cache_schema'],
            generated_at=data['generated_at'],
            release=data['release'],
            repology_repo=data['repology_repo'],
            built_on=data['built_on'],
            staleness=data['staleness'],
            divergence=data['divergence'])


def write(bundle: Bundle, path: str | Path) -> None:
    '''Write a bundle to ``path`` as gzipped JSON.'''
    payload = json.dumps(bundle.to_dict(), separators=(',', ':'), sort_keys=True).encode('utf-8')
    with gzip.open(path, 'wb') as handle:
        handle.write(payload)


def decompress(data: bytes, *, max_bytes: int = MAX_BUNDLE_BYTES) -> bytes:
    '''Gunzip ``data``, refusing an expansion past ``max_bytes``.

    A base install has no signature to check first, so the decompressed size is
    bounded here: a small gzip member expands to whatever its sender chose.
    '''
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as handle:
        payload = handle.read(max_bytes + 1)
    if len(payload) > max_bytes:
        raise ValueError('bundle expands past the %d byte ceiling' % max_bytes)
    return payload


def loads(data: bytes) -> Bundle:
    '''Parse a bundle from raw gzipped-JSON bytes (e.g. a fresh download).'''
    payload = decompress(data)
    return Bundle.from_dict(json.loads(payload.decode('utf-8')))


def load(path: str | Path) -> Bundle:
    '''Read a gzipped-JSON bundle from ``path``.'''
    with open(path, 'rb') as handle:
        return loads(handle.read())


def stored_path(cache_dir: str | Path, release: str) -> Path:
    '''The on-disk location of the stored bundle for a Debian release.

    Keyed on the release (the bundle's correctness partition) so the builder,
    ``cache pull`` and the consumer all agree on where it lives.
    '''
    return Path(cache_dir) / ('cache-%s.json.gz' % release)
