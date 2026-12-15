"""delay_ms rows: the replacement starts later by that much, and its loop moves with it.

Same synthetic one-sample FF7.sf2 as test_gain.py.
Run from the repository root: python3 -m unittest discover tests
"""
import contextlib
import io
import os
import struct
import unittest

from test_gain import Fixture, HDR, SIG, ff7pack

HDR_DELAY = HDR.rstrip('\n') + '\tdelay_ms\n'


class DelayTest(Fixture):
    def build_delay(self, gain, delay):
        d = self.dir.name
        with open(os.path.join(d, 'mapping.tsv'), 'w') as f:
            f.write(HDR_DELAY + '%s\t16\t60.0000\tFF7.sf2\t0\t0\t60\t\tpitched\t\ttest\t%s\t%s\n' % (SIG, gain, delay))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = ff7pack.main(['ff7pack.py', '--sf2-dir', d, '--mapping', os.path.join(d, 'mapping.tsv'),
                               '-o', os.path.join(d, 'out.sf2')])
        return rc, out.getvalue()

    def sample(self):
        data = open(os.path.join(self.dir.name, 'out.sf2'), 'rb').read()
        m = ff7pack.parse_sf2(data)
        sh = m['sh'][0]
        n = sh['e'] - sh['s']
        pcm = list(struct.unpack_from('<%dh' % n, data, m['smpl_o'] + 2 * sh['s']))
        return pcm, sh

    def test_delay_pads_and_shifts_loop(self):
        rc, text = self.build_delay('', '10')
        self.assertEqual(rc, 0, text)
        plain, ps = self.sample()
        rc, text = self.build_delay('', '0')
        self.assertEqual(rc, 0, text)
        ref, rs = self.sample()
        n = 441  # 10 ms at 44100 Hz
        self.assertEqual(len(plain), len(ref) + n)
        self.assertEqual(plain[:n], [0] * n)
        self.assertEqual(plain[n:], ref)
        self.assertEqual(ps['ls'] - ps['s'], rs['ls'] - rs['s'] + n)
        self.assertEqual(ps['le'] - ps['s'], rs['le'] - rs['s'] + n)

    def test_delay_keeps_clip_refusal(self):
        rc, text = self.build_delay('4.3', '10')
        self.assertNotEqual(rc, 0, text)
        self.assertIn('+4.2', text)


if __name__ == '__main__':
    unittest.main()
