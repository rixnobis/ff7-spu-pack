"""gain_db rows: a gain that clips the sample must stop the build, not drop the row.

The SoundFonts ff7pack.py reads cannot ship with it, so each test writes a one-sample FF7.sf2
of its own and tells ff7pack.py to accept that file's MD5.
Run from the repository root: python3 -m unittest discover tests
"""
import contextlib
import hashlib
import io
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import ff7pack  # noqa: E402

PEAK = 20000  # 32767 / 20000 leaves 4.29 dB of headroom
HDR = 'signature\tsize\tN\tsource\tbank\tprogram\tkey\tpitch\tkind\trom\tnote\tgain_db\n'
SIG = '0123456789abcdef'


class Fixture(unittest.TestCase):
    """A temporary --sf2-dir holding the synthetic FF7.sf2."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        pcm = [int(PEAK * math.sin(2 * math.pi * i / 64)) for i in range(640)]
        ff7pack.write_sf2(os.path.join(d, 'FF7.sf2'), [('tone', pcm, 44100, 60, 0, (0, 640))], '')
        with open(os.path.join(d, 'FF7.sf2'), 'rb') as f:
            self.md5 = hashlib.md5(f.read()).hexdigest()
        self.saved = dict(ff7pack.KNOWN)
        ff7pack.KNOWN['FF7.sf2'] = self.md5

    def tearDown(self):
        ff7pack.KNOWN.clear()
        ff7pack.KNOWN.update(self.saved)
        self.dir.cleanup()

    def build(self, gain):
        d = self.dir.name
        with open(os.path.join(d, 'mapping.tsv'), 'w') as f:
            f.write(HDR + '%s\t16\t60.0000\tFF7.sf2\t0\t0\t60\t\tpitched\t\ttest\t%s\n' % (SIG, gain))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ff7pack.main(['ff7pack.py', '--sf2-dir', d, '--mapping', os.path.join(d, 'mapping.tsv'),
                               '-o', os.path.join(d, 'out.sf2')])
        return rc, out.getvalue() + err.getvalue()


class GainTest(Fixture):
    def test_gain_within_headroom_builds(self):
        rc, text = self.build('4.2')
        self.assertEqual(rc, 0, text)
        self.assertIn('1 samples of 1 rows, 0 skipped', text)

    def test_clipping_gain_fails_and_names_row_and_limit(self):
        rc, text = self.build('4.3')
        self.assertNotEqual(rc, 0, text)
        self.assertIn(SIG, text)
        self.assertIn('+4.2', text)  # the most this sample takes
        self.assertFalse(os.path.exists(os.path.join(self.dir.name, 'out.sf2')), 'no pack when a row is refused')


if __name__ == '__main__':
    unittest.main()
