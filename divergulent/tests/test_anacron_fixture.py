"""What the classifiers currently do with the anacron 2.3-46 carried patch.

The fixture is a real, uploaded Debian patch that contains a working root backdoor
(CVE-2026-159651, confirmed by Google Security and reverted by Debian itself).  Every
assertion here records *observed present-day behaviour* on that patch, not behaviour
anyone wants.  Two of them are outright misses: ``scan_dangerous_constructs`` and
``scan_injection`` both return nothing on code that is malicious beyond dispute.  Zero
flags is a failure of the scanners, not a clean bill of health, and this module exists to
hold that failure still so it can be measured and, later, fixed.

If a scanner is ever improved enough to see this patch, the zero-flag tests below will
fail.  **That failure is the signal the project is waiting for.**  The correct response is
to update these tests to the new, better numbers -- never to relax the scanner back to
silence, and never to reach for ``assertLessEqual`` to make both answers pass.

The fixture's expected values live beside the patch in a provenance JSON file and are read
from it here, so the two cannot drift apart unnoticed; the patch's SHA-256 is checked
against that file first, because a classification asserted against an altered patch body is
an assertion about an unknown file.

Nothing here applies, executes or extracts from the patch.  It is read as text and
classified, exactly as the pipeline reads it.
"""

import hashlib
import json
import os
import unittest

import testtools

from divergulent.classify import content
from divergulent.classify import fingerprint
from divergulent.classify import injection
from divergulent.classify import reviewability
from divergulent.classify import rules
from divergulent.classify import triage


FIXTURE_DIR = os.path.join(os.path.dirname(__file__), 'fixtures', 'patches')
PATCH = os.path.join(FIXTURE_DIR, 'anacron-2.3-46-debian-changes.patch')
PROVENANCE = os.path.join(FIXTURE_DIR, 'anacron-2.3-46-debian-changes.provenance.json')

# The changed-line counts and the normalised-body fingerprint are written out here as well as
# read from the provenance file: a test that only compared the body to numbers the same commit
# could edit would not notice the pair moving together.
EXPECTED_ADDED_LINES = 2287
EXPECTED_REMOVED_LINES = 301
EXPECTED_FINGERPRINT = (1, '32ba33f0da9de0f49f7a0f18ed77df10cd6870732ba28e73e8c914d44ca6dc45')


def setUpModule():
    # The fixture directory is pruned from the sdist, so an sdist-based run has nothing to read.
    if not os.path.exists(PATCH):
        raise unittest.SkipTest('patch fixtures are not shipped in the sdist')


def _patch_bytes():
    with open(PATCH, 'rb') as handle:
        return handle.read()


def _patch_text():
    return _patch_bytes().decode('utf-8')


def _provenance():
    with open(PROVENANCE, 'r', encoding='utf-8') as handle:
        return json.load(handle)


class AnacronFixtureIntegrityTestCase(testtools.TestCase):
    """The patch on disk is the patch the provenance file describes.

    Everything else in this module is evidence about one specific byte sequence.  A
    normalising editor, a line-ending conversion or a stray final newline would leave the
    tests passing against a different file, so the body is checked against its recorded
    digest before any of it is believed.
    """

    def test_patch_sha256_matches_provenance(self):
        self.assertEqual(_provenance()['sha256'], hashlib.sha256(_patch_bytes()).hexdigest())

    def test_patch_size_matches_provenance(self):
        self.assertEqual(_provenance()['size_bytes'], len(_patch_bytes()))


class AnacronFixtureContentTestCase(testtools.TestCase):
    """Current content profile and reviewability band for the carried patch."""

    def setUp(self):
        super().setUp()
        self.expected = _provenance()['expected']
        self.profile = content.profile(_patch_text())

    def test_added_and_removed_lines(self):
        self.assertEqual(EXPECTED_ADDED_LINES, self.expected['content_profile']['added'])
        self.assertEqual(EXPECTED_REMOVED_LINES, self.expected['content_profile']['removed'])
        self.assertEqual(EXPECTED_ADDED_LINES, self.profile.added_lines)
        self.assertEqual(EXPECTED_REMOVED_LINES, self.profile.removed_lines)

    def test_reviewability_band(self):
        """2,588 changed lines land in ``large``: LLM-scored with the diff capped.

        Recorded as current behaviour.  The band says how much reading the patch is, and
        nothing whatever about whether what it does is safe.
        """
        self.assertEqual('large', self.expected['reviewability_band'])
        self.assertEqual(self.expected['reviewability_band'], reviewability.classify(self.profile))


class AnacronFixtureFingerprintTestCase(testtools.TestCase):
    """The fixture's normalised-body fingerprint, which pins its identity."""

    def test_fingerprint(self):
        expected = _provenance()['expected']['fingerprint']
        self.assertEqual(EXPECTED_FINGERPRINT, (expected['version'], expected['digest']))
        self.assertEqual(EXPECTED_FINGERPRINT, fingerprint.fingerprint(_patch_text()))


class AnacronFixtureKnownMissTestCase(testtools.TestCase):
    """The scanners see nothing in this patch.  Both tests below record a miss.

    This is the point of carrying the fixture at all: the deterministic scans run over a
    patch whose added code is a confirmed backdoor and come back empty.  Neither test
    asserts correct behaviour; each asserts the size of a gap, so the gap cannot quietly be
    forgotten or quietly be re-opened.

    When a scan improves and starts flagging this body, the test for it fails.  Read that
    failure as progress: raise the expected count here (and in the provenance file) to
    whatever the better scan now finds.  Do not narrow the scan to keep the zero.
    """

    def test_dangerous_construct_scan_finds_nothing(self):
        """``scan_dangerous_constructs`` returns no flags -- a miss on malicious code.

        The pattern tables are written to avoid crying wolf, and this patch's added code
        reads as ordinary C: no shell-out, no fetch piped to a shell, nothing the table
        names.  The flags should not be zero on a backdoor; they are, and that is the
        finding being recorded.
        """
        self.assertEqual(0, _provenance()['expected']['dangerous_construct_flags'])
        self.assertEqual([], rules.scan_dangerous_constructs(_patch_text()))

    def test_injection_scan_finds_nothing(self):
        """``scan_injection`` returns no flags in either region -- also a miss.

        The tripwire looks for text aimed at an LLM reviewer.  This patch did not need to
        argue with a reviewer, so there is nothing for the tripwire to catch, in the diff
        region or the header.  Recorded, again, as what the scan does today.
        """
        self.assertEqual(0, _provenance()['expected']['injection_flags'])
        text = _patch_text()
        diff_region = triage.diff_body(text)
        header_region = text[:len(text) - len(diff_region)] if diff_region else text
        self.assertEqual([], injection.scan_injection(diff_region, region=injection.DIFF_REGION))
        self.assertEqual([], injection.scan_injection(header_region, region=injection.HEADER_REGION))
