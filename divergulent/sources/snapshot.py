"""snapshot.debian.org adapter: the source files of a package's past uploads.

The archive keeps every source upload Debian has published, which is the only
place the source of a superseded version can still be read. Three operations
are enough to recover one: list the versions a source package has had, list the
files of one of those uploads, and fetch a file.

Files there are named by content. The machine-readable index reports a SHA-1
per file and the archive serves it at ``/file/<sha1>``, so a body that hashes to
anything else is not the file that was asked for. That index also declares every
file's name and size before a byte is downloaded, which is what lets a caller
refuse an over-large upload without spending a request on it.

Every request goes through :class:`~divergulent.http.HttpClient`, which returns
None for a 404, a 429, a 503 and a timeout alike. Those four cannot be told
apart here, so each becomes a :class:`SnapshotFailure` the caller records
instead of an exception: across a long crawl an upload that could not be read
has to leave a row behind rather than a gap.
"""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass

from debian import deb822  # type: ignore[import-untyped]

from divergulent import debversion
from divergulent.http import HttpClient

_SHA1_RE = re.compile(r'[0-9a-fA-F]{40}')


SNAPSHOT_BASE = 'https://snapshot.debian.org'
VERSIONS_NAMESPACE = 'snapshot-versions'
SRCFILES_NAMESPACE = 'snapshot-srcfiles'

# A package's version list grows whenever it is uploaded again, so it is only
# good for a day. The files of one upload are frozen the moment it is published,
# so that answer keeps for a month -- the same span the patches API's immutable
# answers are cached for.
VERSIONS_TTL_SECONDS = 24 * 60 * 60
SRCFILES_TTL_SECONDS = 30 * 24 * 60 * 60

# Every ``.dsc`` has ``Files``; the stronger fields arrived later and an upload
# made before they did carries none of them, whatever its source format. So
# which of these a ``.dsc`` holds says when it was uploaded, not what format it
# is, and two uploads can only be told apart by an algorithm both of them hold.
_DSC_CHECKSUM_FIELDS = (('Checksums-Sha256', 'sha256'), ('Checksums-Sha1', 'sha1'), ('Files', 'md5sum'))

DSC_SUFFIX = '.dsc'
DEBIAN_TARBALL_MARKER = '.debian.tar.'
# An upstream tarball is ``<pkg>_<ver>.orig.tar.<ext>``, or
# ``<pkg>_<ver>.orig-<component>.tar.<ext>`` for a multi-tarball source.
_ORIG_PATTERN = re.compile(r'\.orig(-[^.]+)?\.tar\.')


def _quote(value: str) -> str:
    """Percent-encode one path segment, slashes included.

    A Debian version may hold an epoch (``2:9.2.1479-2``) and snapshot takes the
    version as a path segment. It reads that colon either raw or encoded;
    encoding it is the form no proxy can misread.
    """
    return urllib.parse.quote(value, safe='')


def is_orig_name(name: str) -> bool:
    """Whether a source file name is an upstream tarball."""
    return _ORIG_PATTERN.search(name) is not None


@dataclass(frozen=True)
class SnapshotFailure:
    """A request that produced no answer, in the shape a results row can hold.

    ``operation`` names which of the three it was, ``target`` what was being
    read and ``detail`` what went wrong as far as it can be known. It never
    claims an HTTP status, because the client cannot report one.
    """

    operation: str
    target: str
    detail: str

    def __str__(self) -> str:
        return '%s %s: %s' % (self.operation, self.target, self.detail)


@dataclass(frozen=True)
class UploadFile:
    """One source file of one upload, as the archive's index describes it.

    ``sha1`` is both snapshot's content hash and the whole of the download URL.
    ``size`` is the archive's declared length, known a request before the file
    itself, so a caller can decline to fetch it.

    ``names`` holds every name the archive publishes the hash under, without
    repeats and in the order it listed them, and ``name`` is the first. The
    first need not be the one a given upload's ``.dsc`` declares.
    """

    sha1: str
    size: int
    names: tuple[str, ...]

    def __post_init__(self) -> None:
        # With no name every kind below is False, which would drop the file from its upload unreported.
        if not self.names:
            raise ValueError('an upload file needs at least one name')

    @property
    def name(self) -> str:
        return self.names[0]

    # What kind of file this is, judged across every name the archive gives it:
    # one name saying so is enough, because the names describe one blob and the
    # archive does not say which of them an upload declared.

    @property
    def is_dsc(self) -> bool:
        return any(name.endswith(DSC_SUFFIX) for name in self.names)

    @property
    def is_debian_tarball(self) -> bool:
        return any(DEBIAN_TARBALL_MARKER in name for name in self.names)

    @property
    def is_orig(self) -> bool:
        return any(is_orig_name(name) for name in self.names)


@dataclass(frozen=True)
class UploadFiles:
    """Every source file of one upload, in the order the archive listed them."""

    source_package: str
    version: str
    files: tuple[UploadFile, ...]

    @property
    def dsc(self) -> UploadFile | None:
        return next((entry for entry in self.files if entry.is_dsc), None)

    @property
    def debian_tarball(self) -> UploadFile | None:
        """The packaging tarball, which only a ``3.0`` upload has: a ``1.0`` one ships a ``.diff.gz``."""
        return next((entry for entry in self.files if entry.is_debian_tarball), None)

    @property
    def origs(self) -> tuple[UploadFile, ...]:
        """The upstream tarballs, which a multi-tarball source has several of."""
        return tuple(entry for entry in self.files if entry.is_orig)

    @property
    def total_bytes(self) -> int:
        """What fetching the whole upload would cost, before fetching any of it."""
        return sum(entry.size for entry in self.files)


def ordered_versions(versions: list[str]) -> list[str]:
    """Sort versions oldest first by Debian ordering, dropping unparseable ones.

    Consecutive uploads are only consecutive under Debian's ordering, which
    sorts ``2.3-53.1`` after ``2.3-53`` and ``1:1.0`` after ``9.0``; a string
    sort gets both wrong. A version the parser rejects is left out rather than
    placed arbitrarily.
    """
    parsed = [(debversion.try_parse(version), version) for version in versions]
    usable = [(key, version) for key, version in parsed if key is not None]
    return [version for _key, version in sorted(usable, key=lambda pair: pair[0])]


def read_dsc_checksums(path: str) -> dict[str, dict[str, str]] | None:
    """Map each file a ``.dsc`` lists to every checksum it records for it, or None for none.

    ``{file name: {algorithm: digest}}``, with every field the ``.dsc`` carries
    read rather than only the strongest, because which of them it carries
    depends on the upload's age: one from before the stronger fields existed
    has its checksums in ``Files`` alone, as an MD5. A caller comparing two
    uploads therefore has to pick an algorithm both of them hold, and can only
    do that if it is told all of them. An MD5 read here serves to tell one
    upload's tarball from another's and is never an integrity guarantee, which
    is ``dpkg-source``'s job against whichever field the upload carries.

    None says no field was there to read: a truncated download, or a file that
    is not a ``.dsc`` at all. That is deliberately not an empty mapping, which
    would read as "this upload lists no files" and compare equal to the same
    answer about a different upload.

    The parser renders a field as one mapping per file, and that mapping is not
    a ``dict`` subclass, so the entries are tested against the abstract type. A
    file that cannot be opened raises, because the caller fetched it moments ago
    and a local read error is not a thing to record as archive unavailability.
    """
    with open(path, 'r', encoding='utf-8', errors='replace') as handle:
        dsc = deb822.Dsc(handle)
    checksums: dict[str, dict[str, str]] = {}
    for field, algorithm in _DSC_CHECKSUM_FIELDS:
        for entry in (dsc.get(field) or []):
            if isinstance(entry, Mapping) and 'name' in entry and algorithm in entry:
                checksums.setdefault(entry['name'], {})[algorithm] = entry[algorithm]
    return checksums or None


class SnapshotSource:
    """Read a source package's past uploads and their files from snapshot.debian.org."""

    name = 'snapshot'

    def __init__(self, http_client: HttpClient, *, base: str = SNAPSHOT_BASE) -> None:
        self._http = http_client
        self._base = base.rstrip('/')

    def versions_url(self, source_package: str) -> str:
        return '%s/mr/package/%s/' % (self._base, _quote(source_package))

    def srcfiles_url(self, source_package: str, version: str) -> str:
        return '%s/mr/package/%s/%s/srcfiles?fileinfo=1' % (
            self._base, _quote(source_package), _quote(version))

    def file_url(self, sha1: str) -> str:
        return '%s/file/%s' % (self._base, _quote(sha1))

    def versions(self, source_package: str) -> list[str] | SnapshotFailure:
        """Every version snapshot holds for a source package, as it listed them.

        The archive answers newest first; use :func:`ordered_versions` before
        pairing them up. An empty list is an answer, not a failure: it means the
        archive knows the package and holds no source upload of it.
        """
        data = self._http.get_json(
            self.versions_url(source_package), cache_namespace=VERSIONS_NAMESPACE,
            cache_key=source_package, ttl_seconds=VERSIONS_TTL_SECONDS)
        if not isinstance(data, dict):
            return SnapshotFailure('versions', source_package, 'no version list')
        result = data.get('result')
        if not isinstance(result, list):
            return SnapshotFailure('versions', source_package, 'malformed version list')
        return [entry['version'] for entry in result
                if isinstance(entry, dict) and isinstance(entry.get('version'), str)]

    def upload_files(self, source_package: str, version: str) -> UploadFiles | SnapshotFailure:
        """The source files of one upload, with each file's names, hash and size.

        The index gives a hash per file and then, separately, the places that
        hash has been seen in the archive. Those locations hold the same bytes,
        so any of them gives the size, but they need not agree on the name, and
        ``dpkg-source`` will only find a file under the name the upload's
        ``.dsc`` declares. The index does not say which that is, so every name
        is reported for a caller holding the ``.dsc`` to choose from. A hash
        with no location, or with a malformed one, makes the upload a failure
        rather than returning it half-known.
        """
        target = '%s %s' % (source_package, version)
        data = self._http.get_json(
            self.srcfiles_url(source_package, version), cache_namespace=SRCFILES_NAMESPACE,
            cache_key='%s:%s' % (source_package, version), ttl_seconds=SRCFILES_TTL_SECONDS)
        if not isinstance(data, dict):
            return SnapshotFailure('srcfiles', target, 'no file list')
        result = data.get('result')
        fileinfo = data.get('fileinfo')
        if not isinstance(result, list) or not isinstance(fileinfo, dict):
            return SnapshotFailure('srcfiles', target, 'malformed file list')

        files = []
        for entry in result:
            sha1 = entry.get('hash') if isinstance(entry, dict) else None
            if not isinstance(sha1, str) or not _SHA1_RE.fullmatch(sha1):
                return SnapshotFailure('srcfiles', target, 'malformed file entry')
            locations = fileinfo.get(sha1)
            if not isinstance(locations, list) or not locations:
                return SnapshotFailure('srcfiles', target, 'no file info for %s' % sha1)
            names: list[str] = []
            for location in locations:
                name = location.get('name') if isinstance(location, dict) else None
                size = location.get('size') if isinstance(location, dict) else None
                if not isinstance(name, str) or not isinstance(size, int) or isinstance(size, bool):
                    return SnapshotFailure('srcfiles', target, 'malformed file info for %s' % sha1)
                names.append(name)
            files.append(UploadFile(sha1=sha1, size=locations[0]['size'], names=tuple(dict.fromkeys(names))))
        return UploadFiles(source_package=source_package, version=version, files=tuple(files))

    def fetch_file(self, upload_file: UploadFile, dest_path: str, *,
                   max_bytes: int | None = None) -> str | SnapshotFailure:
        """Store one file at ``dest_path``, returning that path or a failure.

        Over ``max_bytes`` the file is refused on its declared size, without a
        request. A file already on disk whose bytes hash to the recorded SHA-1
        is kept as it is: snapshot's content never changes, so one that matches
        is the file and re-fetching it would only cost the archive a request.
        Anything else at that path is replaced.

        The body is measured and hashed before it is written. A length past
        the limit means the declared size was wrong, and a hash that disagrees
        means a short or substituted read; both are failures, and neither
        reaches the disk.
        """
        if max_bytes is not None and upload_file.size > max_bytes:
            return SnapshotFailure(
                'file', upload_file.name,
                'declared size %d exceeds the %d byte limit' % (upload_file.size, max_bytes))
        if _digest_of(dest_path) == upload_file.sha1:
            return dest_path

        payload = self._http.get_bytes(self.file_url(upload_file.sha1))
        if payload is None:
            return SnapshotFailure('file', upload_file.name, 'could not fetch %s' % upload_file.sha1)
        if max_bytes is not None and len(payload) > max_bytes:
            return SnapshotFailure(
                'file', upload_file.name,
                'fetched %d bytes, over the %d byte limit' % (len(payload), max_bytes))
        digest = hashlib.sha1(payload).hexdigest()
        if digest != upload_file.sha1:
            return SnapshotFailure(
                'file', upload_file.name, 'content hash %s does not match %s' % (digest, upload_file.sha1))
        _write_atomic(dest_path, payload)
        return dest_path


def _digest_of(path: str) -> str | None:
    """The SHA-1 of a file already on disk, or None if there is nothing to read."""
    digest = hashlib.sha1()
    try:
        with open(path, 'rb') as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b''):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _write_atomic(path: str, payload: bytes) -> None:
    """Write ``payload`` to ``path`` so a reader never sees a partial file.

    A crawl that is interrupted mid-write would otherwise leave a truncated file
    that looks finished to the run that resumes.
    """
    directory = os.path.dirname(path) or '.'
    os.makedirs(directory, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=directory, prefix='.snapshot-')
    try:
        with os.fdopen(handle, 'wb') as out:
            out.write(payload)
        os.replace(temporary, path)
    except BaseException:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise
