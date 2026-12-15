#!/usr/bin/env python3
"""Build an SPU sample-replacement pack (SoundFont 2, format: https://github.com/ps1dev/standards/blob/main/SPUSAMPLE.md) for Final Fantasy VII from the user's own
FF7.sf2 (and lb2.SF2, and optionally an EMU8000 ROM dump), following mapping.tsv.
Usage: python3 ff7pack.py --sf2-dir DIR [--awe-rom awe32.raw] [--mapping mapping.tsv] [--log log.tsv] -o out.sf2"""
import argparse, hashlib, math, os, struct, sys

KNOWN = {  # file name -> md5, from the 1998 PC release (data/midi/)
    'FF7.sf2': '75c3eed12fc2b9721fdc2ec8d3c1ad82',
    'lb2.SF2': '0403436512551503d49d271261e0ba63',
}
KNOWN_ROM = {'30b76c45ca0712418239d2b15c65881a'}  # EMU8000 GM ROM dump, 1048576 bytes, 16-bit little-endian words
SF2_SOURCES = ('FF7.sf2', 'lb2.SF2')


class Bad(Exception):
    pass


def chk(c, msg):
    if not c:
        raise Bad(msg)


# ---------------------------------------------------------------- reader
def parse_sf2(d):
    chk(len(d) >= 12 and d[:4] == b'RIFF' and d[8:12] == b'sfbk', 'not a RIFF sfbk')
    riff_end = 8 + struct.unpack_from('<I', d, 4)[0]
    chk(riff_end <= len(d), 'RIFF size past EOF')
    ch = {}

    def walk(p, end, depth):
        chk(depth < 4, 'LIST nesting')
        while p + 8 <= end:
            t = d[p:p + 4]
            n = struct.unpack_from('<I', d, p + 4)[0]
            chk(p + 8 + n <= end, 'chunk %r overruns parent' % t)
            if t == b'LIST':
                chk(n >= 4, 'short LIST')
                walk(p + 12, p + 8 + n, depth + 1)
            elif t not in ch:
                ch[t] = (p + 8, n)
            p += 8 + n + (n & 1)

    walk(12, riff_end, 0)
    for t in (b'smpl', b'phdr', b'pbag', b'pgen', b'inst', b'ibag', b'igen', b'shdr'):
        chk(t in ch, 'missing chunk %r' % t)

    def recs(t, sz):
        o, n = ch[t]
        chk(n % sz == 0, 'chunk %r size not multiple of %d' % (t, sz))
        return [d[o + i:o + i + sz] for i in range(0, n, sz)]

    S = lambda b: b.split(b'\0')[0].decode('latin1')
    m = {}
    m['smpl_o'], m['smpl_n'] = ch[b'smpl'][0], ch[b'smpl'][1] // 2
    m['ph'] = [(S(r[:20]),) + struct.unpack_from('<HHH', r, 20) for r in recs(b'phdr', 38)]
    m['pb'] = [struct.unpack_from('<HH', r) for r in recs(b'pbag', 4)]
    m['pg'] = [(struct.unpack_from('<H', r)[0], r[2:4]) for r in recs(b'pgen', 4)]
    m['in'] = [(S(r[:20]), struct.unpack_from('<H', r, 20)[0]) for r in recs(b'inst', 22)]
    m['ib'] = [struct.unpack_from('<HH', r) for r in recs(b'ibag', 4)]
    m['ig'] = [(struct.unpack_from('<H', r)[0], r[2:4]) for r in recs(b'igen', 4)]
    m['sh'] = []
    for r in recs(b'shdr', 46):
        s, e, ls, le, rate = struct.unpack_from('<5I', r, 20)
        root, corr, link, typ = struct.unpack_from('<BbHH', r, 40)
        m['sh'].append(dict(name=S(r[:20]), s=s, e=e, ls=ls, le=le, rate=rate, root=root, corr=corr, type=typ))
    chk(len(m['ph']) >= 2 and len(m['in']) >= 2 and len(m['sh']) >= 2, 'empty tables')
    # monotonic bag/gen indices, in range
    for tbl, bags, gens in (('ph', 'pb', 'pg'), ('in', 'ib', 'ig')):
        prev = 0
        for e in m[tbl]:
            b = e[3] if tbl == 'ph' else e[1]
            chk(prev <= b < len(m[bags]), '%s bag index bad' % tbl)
            prev = b
        pg = 0
        for b in m[bags]:
            chk(pg <= b[0] <= len(m[gens]), '%s gen index bad' % bags)
            pg = b[0]
    m['data'] = d
    return m


def s16(b): return struct.unpack('<h', b)[0]
def u16(b): return struct.unpack('<H', b)[0]


def zone_gens(m, bags, gens, i):
    return {op: v for op, v in m[gens][m[bags][i][0]:m[bags][i + 1][0]]}


def covers(g, op, val):
    if op not in g: return True
    lo, hi = g[op][0], g[op][1]
    return lo <= val <= hi


def zones(m, kind, idx):
    """Return (global_gens, [local_gens...]) for preset (kind 'p') or instrument ('i')."""
    if kind == 'p':
        ent, nxt = m['ph'][idx][3], m['ph'][idx + 1][3]; bags, gens, term = 'pb', 'pg', 41
    else:
        ent, nxt = m['in'][idx][1], m['in'][idx + 1][1]; bags, gens, term = 'ib', 'ig', 53
    chk(nxt <= len(m[bags]) - 1, 'zone range past terminal bag')
    glob, loc = {}, []
    for z in range(ent, nxt):
        g = zone_gens(m, bags, gens, z)
        if term in g: loc.append(g)
        elif z == ent: glob = g
    return glob, loc


def find_preset(m, bank, prog):
    for i in range(len(m['ph']) - 1):
        if m['ph'][i][2] == bank and m['ph'][i][1] == prog:
            return i
    return None


def candidates(m, pi, key, vel=100):
    pg, pz = zones(m, 'p', pi)
    out = []
    for z in pz:
        if not (covers(z, 43, key) if 43 in z else covers(pg, 43, key)): continue
        if not (covers(z, 44, vel) if 44 in z else covers(pg, 44, vel)): continue
        inst = u16(z[41])
        chk(inst < len(m['in']) - 1, 'preset zone instrument index out of range')
        ig, iz = zones(m, 'i', inst)
        for y in iz:
            if not (covers(y, 43, key) if 43 in y else covers(ig, 43, key)): continue
            if not (covers(y, 44, vel) if 44 in y else covers(ig, 44, vel)): continue
            eff = dict(ig); eff.update(y)
            sid = u16(eff[53])
            chk(sid < len(m['sh']) - 1, 'sampleID out of range')
            peff = dict(pg); peff.update(z)
            krange = eff.get(43) or peff.get(43) or bytes([0, 127])
            out.append(dict(inst=m['in'][inst][0], eff=eff, peff=peff, sid=sid, krange=(krange[0], krange[1])))
    return out


def get_s(g, op, default=0): return s16(g[op]) if op in g else default


def resolve(m, cand, n_note, drum_pitch=None):
    """Fold zone tuning into root/correction, apply sample offsets and loop. Returns dict or raises Bad."""
    sh = m['sh'][cand['sid']]
    chk(not (sh['type'] & 0x10 or sh['type'] & 0x20), 'compressed sample')
    chk((sh['type'] & 0x7fff) == 1, 'not a mono sample (type %d)' % sh['type'])
    chk(sh['rate'] > 0, 'zero sample rate')
    e, pe = cand['eff'], cand['peff']
    s = sh['s'] + get_s(e, 0) + get_s(e, 4) * 32768
    en = sh['e'] + get_s(e, 1) + get_s(e, 12) * 32768
    chk(0 <= s < en <= m['smpl_n'], 'sample range outside smpl')
    root = get_s(e, 58, -1)
    if not 0 <= root <= 127:
        root = sh['root'] if sh['root'] <= 127 else 60
    scale = get_s(e, 56, 100)
    coarse = get_s(e, 51) + get_s(pe, 51)
    fine = get_s(e, 52) + get_s(pe, 52)
    k0 = int(math.floor(n_note + 0.5))
    # cents of pitch shift the zone applies at key k0 relative to the sample's own rate
    cents = (k0 - root) * scale + coarse * 100 + fine + sh['corr']
    # output replays at ratio 2^(((N-K)*100 + C)/1200); require equality at N=k0
    # choose K, C with (k0-K)*100 + C = cents, C in [-50,50]
    if drum_pitch is not None:
        # unpitched: record N = 60, replay at step = pitch/0x1000; need
        # step * 2^(((60-K)*100 + C)/1200) = 2^(cents/1200)
        cents = cents - 1200.0 * math.log2(drum_pitch / 4096.0)
        k0 = 60
    K = int(math.floor(k0 - cents / 100.0 + 0.5))
    C = int(round(cents - (k0 - K) * 100))
    chk(0 <= K <= 127 and -50 <= C <= 50, 'folded root key %d out of range' % K)
    note = []
    if sh['type'] & 0x8000: note.append('src type 0x%x: ROM sample, data read from the AWE ROM' % sh['type'])
    if drum_pitch is not None: note.append('drum: N=60 pitch=0x%04x' % drum_pitch)
    if scale != 100: note.append('scaleTuning=%d folded at key %d only' % (scale, k0))
    if fine or coarse: note.append('tune coarse=%d fine=%d' % (coarse, fine))
    if 58 in e and 0 <= get_s(e, 58) <= 127: note.append('overridingRoot=%d' % get_s(e, 58))
    mode = get_s(e, 54) & 3
    loop = None
    if mode in (1, 3):
        ls = sh['ls'] + get_s(e, 2) + get_s(e, 45) * 32768
        le = sh['le'] + get_s(e, 3) + get_s(e, 50) * 32768
        if s <= ls < le <= en:
            loop = (ls - s, le - s)
        else:
            note.append('loop invalid (%d..%d in %d..%d) -> one-shot' % (ls, le, s, en))
    if sh['type'] & 0x8000:
        rom = m.get('rom')
        chk(rom is not None, 'ROM sample needs --awe-rom')
        chk(2 * en <= len(rom), 'ROM sample overruns the ROM dump')
        pcm = struct.unpack_from('<%dh' % (en - s), rom, 2 * s)
    else:
        chk(m['smpl_o'] + 2 * en <= len(m['data']), 'smpl overruns file')
        pcm = struct.unpack_from('<%dh' % (en - s), m['data'], m['smpl_o'] + 2 * s)
    pcm = list(pcm)
    if loop:
        pcm = pcm[:loop[1]] + pcm[loop[0]:loop[0] + 8]
        # loop shorter than 8 points: repeat cyclically
        if loop[1] - loop[0] < 8:
            pcm = pcm[:loop[1]] + [pcm[loop[0] + (i % (loop[1] - loop[0]))] for i in range(8)]
    return dict(pcm=pcm, rate=sh['rate'], root=K, corr=C, loop=loop, src=sh['name'], notes=note)


# ---------------------------------------------------------------- writer
def ck(cid, data):
    return cid + struct.pack('<I', len(data)) + data + (b'\0' if len(data) & 1 else b'')
def lst(kind, body): return ck(b'LIST', kind + body)
def name20(s): return s.encode()[:19].ljust(20, b'\0')


def write_sf2(path, samples, comment):
    """samples: list of (name, pcm, rate, root, corr, loop)."""
    smpl = b''; shdr = b''; pos = 0
    for nm, p, rate, root, corr, loop in samples:
        smpl += struct.pack('<%dh' % len(p), *p) + b'\0' * 92
        ls, le = (pos + loop[0], pos + loop[1]) if loop else (pos, pos + len(p))
        shdr += name20(nm) + struct.pack('<5I', pos, pos + len(p), ls, le, rate) + struct.pack('<Bb', root, corr) + struct.pack('<HH', 0, 1)
        pos += len(p) + 46
    shdr += name20('EOS') + b'\0' * 26
    phdr = pbag = pgen = inst = ibag = igen = b''
    ig = 0
    for i, s in enumerate(samples):
        phdr += name20(s[0]) + struct.pack('<HHHIII', i % 128, 0, i, 0, 0, 0)
        pbag += struct.pack('<HH', i, 0); pgen += struct.pack('<HH', 41, i)
        inst += name20(s[0]) + struct.pack('<H', i)
        ibag += struct.pack('<HH', ig, 0)
        if s[5]: igen += struct.pack('<HH', 54, 1); ig += 1
        igen += struct.pack('<HH', 53, i); ig += 1
    n = len(samples)
    phdr += name20('EOP') + struct.pack('<HHHIII', 0, 0, n, 0, 0, 0)
    pbag += struct.pack('<HH', n, 0); pgen += b'\0' * 4
    inst += name20('EOI') + struct.pack('<H', n); ibag += struct.pack('<HH', ig, 0); igen += b'\0' * 4
    cm = comment.encode() + b'\0'
    cm += b'\0' * (len(cm) & 1)
    info = lst(b'INFO', ck(b'ifil', struct.pack('<HH', 2, 1)) + ck(b'isng', b'EMU8000\0') +
               ck(b'INAM', b'FF7 SPU replacement pack\0\0') + ck(b'ICMT', cm))
    sdta = lst(b'sdta', ck(b'smpl', smpl))
    pdta = lst(b'pdta', ck(b'phdr', phdr) + ck(b'pbag', pbag) + ck(b'pmod', b'\0' * 10) + ck(b'pgen', pgen) +
               ck(b'inst', inst) + ck(b'ibag', ibag) + ck(b'imod', b'\0' * 10) + ck(b'igen', igen) + ck(b'shdr', shdr))
    body = b'sfbk' + info + sdta + pdta
    with open(path, 'wb') as f:
        f.write(b'RIFF' + struct.pack('<I', len(body)) + body)

# ---------------------------------------------------------------- main
def fits(pcm, gain_db):
    """True if scaling pcm by gain_db keeps every point in 16 bits."""
    g = 10 ** (gain_db / 20)
    return max(abs(int(round(v * g))) for v in pcm) <= 32767


def max_gain(pcm):
    """Largest gain_db, in 0.1 dB steps, that fits(pcm, gain_db)."""
    peak = max(1, max(abs(v) for v in pcm))
    g = math.floor(200 * math.log10(32767 / peak)) / 10
    while not fits(pcm, g):
        g = round(g - 0.1, 1)
    while fits(pcm, round(g + 0.1, 1)):
        g = round(g + 0.1, 1)
    return g


def select(cands, key, kind, m):
    """Pick the zone the prototype picked: first zone for perc, else the root key nearest the key (ties: file order)."""
    if kind == 'perc':
        return 0
    def dist(c):
        sh = m['sh'][c['sid']]; r = get_s(c['eff'], 58, -1)
        return abs((r if 0 <= r <= 127 else sh['root']) - key)
    return min(range(len(cands)), key=lambda i: (dist(cands[i]), i))


def load_mapping(path):
    rows = []
    with open(path, encoding='utf-8') as f:
        hdr = f.readline().rstrip('\n').split('\t')
        for ln, line in enumerate(f, 2):
            if not line.strip():
                continue
            r = dict(zip(hdr, line.rstrip('\n').split('\t')))
            try:
                sig = r['signature']
                chk(len(sig) == 16 and all(c in '0123456789abcdef' for c in sig), 'bad signature')
                row = dict(sig=sig, size=int(r['size']), nstr=r['N'], N=float(r['N']), src=r['source'],
                           bank=int(r['bank']), prog=int(r['program']), key=int(r['key']),
                           pitch=int(r['pitch'], 16) if r['pitch'] else None, kind=r['kind'], rom=r['rom'] == 'yes',
                           gain=float(r['gain_db']) if (r.get('gain_db') or '').strip() else 0.0,
                           delay=float(r['delay_ms']) if (r.get('delay_ms') or '').strip() else 0.0)
                chk(-24 <= row['gain'] <= 24, 'bad gain_db')
                chk(0 <= row['delay'] <= 1000, 'bad delay_ms')
                chk(row['size'] % 16 == 0 and 16 <= row['size'] <= 524288, 'bad size')
                chk(0 <= row['N'] < 128, 'bad N')
                chk(row['src'] in SF2_SOURCES, 'unknown source %r' % row['src'])
                chk(row['kind'] in ('pitched', 'drum', 'perc', 'choir'), 'bad kind')
                chk((row['pitch'] is None) == (row['kind'] == 'pitched'), 'pitch column does not match kind')
                chk(row['pitch'] is None or 0 < row['pitch'] <= 0x3fff, 'bad pitch')
            except (KeyError, ValueError, Bad) as ex:
                raise Bad('%s line %d: %s' % (path, ln, ex))
            rows.append(row)
    return rows


def read_known(path, name):
    with open(path, 'rb') as f:
        d = f.read()
    md5 = hashlib.md5(d).hexdigest()
    if md5 != KNOWN[name]:
        print('refusing: %s has md5 %s, not the known %s build' % (path, md5, name), file=sys.stderr)
        return None
    return d


def main(argv):
    ap = argparse.ArgumentParser(description='Build an SPU sample-replacement pack for FF7 PC.')
    ap.add_argument('--sf2-dir', required=True, help='directory holding FF7.sf2 and lb2.SF2')
    ap.add_argument('--awe-rom', help='EMU8000 ROM dump (awe32.raw); without it ROM-backed rows are skipped')
    ap.add_argument('--mapping', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mapping.tsv'))
    ap.add_argument('--log', help='also write a per-row log TSV')
    ap.add_argument('-o', '--output', required=True)
    a = ap.parse_args(argv[1:])
    rom = None
    if a.awe_rom:
        with open(a.awe_rom, 'rb') as f:
            rom = f.read()
        rmd5 = hashlib.md5(rom).hexdigest()
        if rmd5 not in KNOWN_ROM:
            print('refusing: %s has md5 %s, not a known AWE ROM dump' % (a.awe_rom, rmd5), file=sys.stderr)
            return 2
    try:
        rows = load_mapping(a.mapping)
    except (OSError, Bad) as ex:
        print('error: %s' % ex, file=sys.stderr); return 1
    models = {}
    listing = {f.lower(): f for f in os.listdir(a.sf2_dir)} if os.path.isdir(a.sf2_dir) else {}
    if 'ff7.sf2' not in listing:
        print('refusing: no FF7.sf2 in %s. The SoundFonts ship only with the 1998 PC release (data/midi/ in its '
              'install); the later releases, including GOG and Steam, play the music from OGG files instead.' % a.sf2_dir,
              file=sys.stderr)
        oggs = [f for f in listing.values() if f.lower().endswith('.ogg')]
        if oggs: print('(found %d .ogg files here, which is what those releases carry)' % len(oggs), file=sys.stderr)
        return 2
    for name in SF2_SOURCES:
        p = os.path.join(a.sf2_dir, listing.get(name.lower(), name))
        if not os.path.exists(p):
            print('note: %s not found in %s, its rows are skipped' % (name, a.sf2_dir), file=sys.stderr)
            continue
        d = read_known(p, name)
        if d is None:
            return 2
        try:
            models[name] = parse_sf2(d)
        except Bad as ex:
            print('error: %s: %s' % (p, ex), file=sys.stderr); return 1
        models[name]['rom'] = rom if name == 'FF7.sf2' else None
    samples, recs, log, skipped, refused = [], [], [], [], []
    seen = set()
    for r in rows:
        sig = r['sig']
        if sig in seen:
            skipped.append((sig, 'duplicate signature')); continue
        if r['src'] not in models:
            skipped.append((sig, 'no %s in --sf2-dir' % r['src'])); continue
        if r['rom'] and rom is None:
            skipped.append((sig, 'ROM sample; pass --awe-rom')); continue
        m = models[r['src']]
        try:
            pi = find_preset(m, r['bank'], r['prog'])
            chk(pi is not None, 'no preset (%d,%d)' % (r['bank'], r['prog']))
            cands = candidates(m, pi, r['key'])
            chk(cands, 'no zone covers key %d' % r['key'])
            if r['kind'] == 'choir':
                chk(len(cands) == 1, '%d zones at key %d' % (len(cands), r['key']))
            c = cands[select(cands, r['key'], r['kind'], m)]
            if m['sh'][c['sid']]['type'] & 0x8000 and rom is None:
                skipped.append((sig, 'ROM sample; pass --awe-rom')); continue
            if r['kind'] == 'pitched':
                res = resolve(m, c, r['N'])
                nrec = r['nstr']
            else:
                res = resolve(m, c, r['key'], drum_pitch=r['pitch'])
                nrec = '60.0000'
            if r['gain']:
                if not fits(res['pcm'], r['gain']):
                    refused.append((sig, r['gain'], max_gain(res['pcm']))); continue
                g = 10 ** (r['gain'] / 20)
                res['pcm'] = [int(round(v * g)) for v in res['pcm']]
                res['notes'].append('gain %+.1f dB' % r['gain'])
            if r['delay']:
                # Leading silence, at the sample's own rate; the loop moves with the audio.
                n = int(round(r['delay'] * res['rate'] / 1000))
                res['pcm'] = [0] * n + res['pcm']
                if res['loop']:
                    res['loop'] = (res['loop'][0] + n, res['loop'][1] + n)
                res['notes'].append('delay %g ms (%d points)' % (r['delay'], n))
        except Bad as ex:
            skipped.append((sig, str(ex))); continue
        seen.add(sig)
        samples.append((sig, res['pcm'], res['rate'], res['root'], res['corr'], res['loop']))
        recs.append('spu-sample %s %d %s' % (sig, r['size'], nrec))
        pr = m['ph'][pi]
        extra = {'pitched': [], 'drum': ['GMkey=%d' % r['key']], 'perc': ['perc override key=%d' % r['key']],
                 'choir': ['choir phrase key=%d pitch=0x%04x' % (r['key'], r['pitch'] or 0)]}[r['kind']]
        log.append([sig, nrec, '%s%d/%d/%s' % ('lb2:' if r['src'] == 'lb2.SF2' else '', pr[2], pr[1], pr[0]), 'no',
                    '%d-%d' % c['krange'], '', str(res['rate']), str(res['root']), str(res['corr']),
                    ('%d-%d' % res['loop']) if res['loop'] else 'no', ';'.join(res['notes'] + extra)])
    if refused:
        for sig, gain, top in refused:
            print('error: %s: gain_db %+.1f clips the sample; the most it takes is %+.1f' % (sig, gain, top),
                  file=sys.stderr)
        return 1
    write_sf2(a.output, samples, '\n'.join(recs) + '\n')
    if a.log:
        with open(a.log, 'w') as f:
            f.write('\t'.join(['signature', 'N', 'preset_bank_prog_name', 'fallback', 'zone_key_range', 'source_sample', 'rate', 'root', 'correction', 'loop', 'notes']) + '\n')
            for r in log: f.write('\t'.join(r) + '\n')
    print('wrote %s (%d bytes), %d samples of %d rows, %d skipped' % (a.output, os.path.getsize(a.output), len(samples), len(rows), len(skipped)))
    for s in skipped:
        print('skipped', s[0], s[1])
    if rom is None and any(s[1].startswith('ROM sample') for s in skipped):
        print('note: ROM-backed rows were skipped; pass --awe-rom <EMU8000 ROM dump> to include them')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
