"""Tests for divergulent.classify.terminal.

Patch text shown to a reviewer must not drive their terminal. ``$PAGER``
defaulted to ``less -FRX``, whose ``-R`` passes raw control characters through,
and a diff is attacker-authored -- so cursor movement and OSC sequences reached
the terminal of the person adjudicating it.
"""
import testtools

from divergulent.classify import terminal


class SanitiseTestCase(testtools.TestCase):

    def test_escape_sequences_are_made_visible(self):
        out = terminal.sanitise('before\x1b[2Jafter')
        self.assertNotIn('\x1b', out)
        self.assertIn('<U+001B>', out)
        # The text itself survives: a reviewer must still be able to read it.
        self.assertIn('before', out)
        self.assertIn('after', out)

    def test_osc_and_bell_are_made_visible(self):
        out = terminal.sanitise('\x1b]0;retitled\x07')
        self.assertNotIn('\x07', out)
        self.assertIn('<U+0007>', out)

    def test_c1_controls_are_made_visible(self):
        # A single 0x9b byte is CSI in a C1-aware terminal, with no ESC in sight.
        out = terminal.sanitise('a\x9b2Jb')
        self.assertNotIn('\x9b', out)
        self.assertIn('<U+009B>', out)

    def test_bidi_zero_width_and_tag_characters_are_made_visible(self):
        for char, tag in (('\u202e', '<U+202E>'), ('\u200b', '<U+200B>'), ('\U000e0041', '<U+E0041>')):
            out = terminal.sanitise('a%sb' % char)
            self.assertNotIn(char, out)
            self.assertIn(tag, out)

    def test_tabs_and_newlines_are_left_alone(self):
        # A diff is made of these, and mangling them would make the patch
        # unreadable, which is its own kind of unsafe.
        self.assertEqual('a\tb\nc', terminal.sanitise('a\tb\nc'))


class DefaultPagerTestCase(testtools.TestCase):

    def test_the_default_pager_no_longer_passes_raw_control_chars(self):
        self.assertEqual('less -FX', terminal.default_pager('/usr/bin/less'))

    def test_no_less_means_no_pager(self):
        self.assertEqual('', terminal.default_pager(None))
