"""Line a replaced layer up with the original one, and solve the gains that restore a layered sum.

Anxious Heart layers two string samples, cba3 and 9dab, playing the same notes. Give this script
four WAVs of the same window, each holding ONE layer alone (every other sample in the track
silenced): the original cba3 and 9dab, and their replacements from a pack built with NO gain_db on
those two rows (the gains printed are absolute values for that column, not corrections). It prints

  - the lag that best lines the replaced cba3 up with the original cba3, and how well it lines up,
  - what that lag does to the summed level,
  - per-layer gain_db values that bring the replaced pair back to the original pair's RMS,

and saves a plot of the cross-correlations.

Why a layered pair can be louder than its layers: two copies of one waveform, in phase, add their
AMPLITUDES, so two equal layers give twice the amplitude, +6 dB. Two unrelated signals add their
POWERS instead (the cross term sum(a*b) averages out to zero), so two equal layers give twice the
power, +3 dB. On the PS1 the two layers are cut from the same recording and stay in phase; the
replacements are two different recordings, so they sum like strangers. Shifting one of them can
only help if some lag makes them look alike again, and the cross-correlation is how we look.

usage: python3 tools/align_layers.py DIR [--plot out.png] [--max-gain CBA3,9DAB]
       DIR holds orig_cba3.wav orig_9dab.wav repl_cba3.wav repl_9dab.wav (16-bit, same rate)
       --max-gain: the largest gain_db each replacement takes before ff7pack.py refuses it as
       clipping (16-bit sample points have a ceiling, and the pack format carries no level).
"""
import argparse
import sys
import wave

import numpy as np

MAX_LAG_MS = 20


def load(path):
    """Mono float signal (mean of the channels) and its sample rate."""
    with wave.open(path, 'rb') as w:
        assert w.getsampwidth() == 2, path
        x = np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').astype(float)
        x = x.reshape(-1, w.getnchannels()).mean(1)
        assert np.any(x), '%s is silent: pick a window where the layer plays' % path
        return x, w.getframerate()


def db(x):
    """RMS level in dB relative to 16-bit full scale."""
    return 20 * np.log10(np.sqrt(np.mean(x * x)) / 32768)


def xcorr(a, b):
    """Normalised cross-correlation r[k] = sum_n a[n+k] b[n] / sqrt(Ea Eb), through the FFT.

    Zero-pad both to at least len(a)+len(b)-1 so the circular correlation the FFT computes has no
    wrap-around; then a product with the conjugate is a correlation instead of a convolution.
    Index k >= 0 holds lag +k; negative lags come back at the end of the array (index -k).
    """
    n = 1 << (len(a) + len(b) - 2).bit_length()
    c = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(b, n)), n)
    return c / np.sqrt(np.sum(a * a) * np.sum(b * b))


def window(c, L):
    """Lags -L..+L of an xcorr() result, in order."""
    return np.arange(-L, L + 1), np.concatenate([c[-L:], c[:L + 1]])


def shift(x, k):
    """x delayed by k samples (k > 0 makes it later), zero-filled, same length."""
    out = np.zeros_like(x)
    if k > 0:
        out[k:] = x[:-k]
    elif k < 0:
        out[:k] = x[-k:]
    else:
        out[:] = x
    return out


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('dir')
    ap.add_argument('--plot', default='align_layers.png')
    ap.add_argument('--max-gain', default='99,99')
    args = ap.parse_args(argv)
    w = {}
    for name in ('orig_cba3', 'orig_9dab', 'repl_cba3', 'repl_9dab'):
        w[name], rate = load('%s/%s.wav' % (args.dir, name))
    oc, od, rc, rd = w['orig_cba3'], w['orig_9dab'], w['repl_cba3'], w['repl_9dab']
    # Lags past the shorter signal's length would wrap around in the FFT's circular result.
    L = min(MAX_LAG_MS * rate // 1000, len(oc) - 1, len(rc) - 1, len(od) - 1)

    print('layer levels (dBFS)    cba3 %7.2f  9dab %7.2f   original' % (db(oc), db(od)))
    print('                       cba3 %7.2f  9dab %7.2f   replaced' % (db(rc), db(rd)))
    # Coherent or not: compare the measured sum with the sum of the layers' powers.
    for tag, a, b in (('original', oc, od), ('replaced', rc, rd)):
        power_sum = 10 * np.log10(10 ** (db(a) / 10) + 10 ** (db(b) / 10))
        print('%s pair %7.2f dBFS, power sum of its layers %7.2f, lag-0 correlation %+.2f'
              % (tag, db(a + b), power_sum, np.sum(a * b) / np.sqrt(np.sum(a * a) * np.sum(b * b))))

    # 1. Is there a start offset that lines the replaced cba3 up with the original one?
    lags, r = window(xcorr(oc, rc), L)
    k = int(lags[np.argmax(r)])
    print('\nreplaced cba3 vs original cba3, lags +-%.1f ms:' % (1000 * L / rate))
    print('  peak at %+d samples (%+.2f ms), correlation %.3f (at lag 0: %.3f)'
          % (k, 1000 * k / rate, r.max(), r[L]))
    print('  replaced pair with cba3 shifted by %+d: %.2f dBFS (unshifted %.2f, original %.2f)'
          % (k, db(shift(rc, k) + rd), db(rc + rd), db(oc + od)))
    # For contrast, the two ORIGINAL layers against each other: one sharp, steady peak.
    lags_o, r_o = window(xcorr(oc, od), L)
    print('  for contrast, original cba3 vs original 9dab: peak at %+d samples, correlation %.3f'
          % (int(lags_o[np.argmax(r_o)]), r_o.max()))

    # 2. Gains. Scaling a layer by g scales its samples, so the sum is exact to recompute.
    # Step one puts each replaced layer at its original's level. What is left of the gap is the
    # lost coherence, which no per-layer level can bring back, so step two raises both layers
    # together by that amount to restore the original pair's RMS.
    g_c, g_d = db(oc) - db(rc), db(od) - db(rd)
    matched = 10 ** (g_c / 20) * rc + 10 ** (g_d / 20) * rd
    bed = db(oc + od) - db(matched)
    print('\nlevel-matched layers: cba3 %+.2f dB, 9dab %+.2f dB -> pair %.2f dBFS, %.2f short of the original'
          % (g_c, g_d, db(matched), bed))
    g_c, g_d = round(g_c + bed, 1), round(g_d + bed, 1)
    print('gain_db to restore the pair: cba3 %+.1f, 9dab %+.1f -> pair %.2f dBFS (original %.2f)'
          % (g_c, g_d, db(10 ** (g_c / 20) * rc + 10 ** (g_d / 20) * rd), db(oc + od)))
    max_c, max_d = (float(v) for v in args.max_gain.split(','))
    if g_c > max_c or g_d > max_d:
        g_c, g_d = min(g_c, max_c), min(g_d, max_d)
        fixed = 10 ** (g_c / 20) * rc + 10 ** (g_d / 20) * rd
        print('capped at the clipping limits: cba3 %+.1f, 9dab %+.1f -> pair %.2f dBFS, %.2f dB short'
              % (g_c, g_d, db(fixed), db(oc + od) - db(fixed)))
    print('\nproposed mapping.tsv gain_db column (last field):')
    print('  cba38d38107d4b5a ... %+.1f' % g_c)
    print('  9dabeda8c0e97446 ... %+.1f' % g_d)

    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except ImportError:
        print('(no matplotlib, no plot)')
        return 0
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.plot(lags_o / rate * 1000, r_o, lw=1, label='original cba3 vs original 9dab')
    ax.plot(lags / rate * 1000, r, lw=1, label='original cba3 vs replaced cba3')
    ax.axvline(0, color='grey', lw=0.5)
    ax.set_xlabel('lag (ms)')
    ax.set_ylabel('normalised correlation')
    ax.set_ylim(-1, 1)
    ax.legend(loc='lower right')
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(args.plot, dpi=100)
    print('plot: %s' % args.plot)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
