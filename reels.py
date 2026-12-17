"""CRELALA daily Reel (stdlib Python + ffmpeg only). Runs daily in GitHub Actions, see .github/workflows/reel.yml.

python reels.py --date 2026-12-01 [--template groesse|detail|kuenstler3|geschenk]

Every day:  feed -> pick work(s) by rules -> analyse images -> music + beat grid -> render 1080x1920
            -> captions + hashtags -> out/<date>-<template>/ ; state.json remembers what was shown.
"""
import argparse, datetime as dt, json, math, os, random, re, subprocess, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

import common as C

FEED = 'https://crelala.de/?crelala_feed=google'
W, H, FPS, K = 1080, 1920, 30, 2
ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
for d in ('cache', 'work', 'out'):
    os.makedirs(d, exist_ok=True)
PF_I, PF_B, PF_BI, LATO, LATO_B = ('fonts/playfairdisplay-italic.ttf', 'fonts/playfairdisplay-bold.ttf',
                                   'fonts/playfairdisplay-bolditalic.ttf', 'fonts/lato-regular.ttf', 'fonts/lato-bold.ttf')
RED = '0xD52B2B'
UA = {'User-Agent': 'Mozilla/5.0 (crelala-reels)'}


# ---------------------------------------------------------------- helpers
def ff(args, quiet=True):
    r = subprocess.run(['ffmpeg', '-v', 'error', '-y'] + args, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit('ffmpeg failed:\n' + r.stderr[-2000:])
    return r


def probe_size(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v', '-show_entries', 'stream=width,height',
                        '-of', 'csv=p=0', path], capture_output=True, text=True)
    w, h = r.stdout.strip().split(',')[:2]
    return int(w), int(h)


ALLOWED_HOSTS = ('crelala.de', 'www.crelala.de')


def fetch(url, dest):
    """Download images only from crelala.de over https (URLs come from the feed)."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != 'https' or u.hostname not in ALLOWED_HOSTS:
        raise ValueError(f'Bild-Adresse nicht erlaubt: {url}')
    if not os.path.exists(dest):
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r, open(dest, 'wb') as f:
            f.write(r.read())
    return dest


def euro(p):
    v = float(p.split()[0])
    s = f'{v:,.0f}' if v == int(v) else f'{v:,.2f}'
    return s.replace(',', 'X').replace('.', ',').replace('X', '.') + ' €'


# ---------------------------------------------------------------- feed
def type_name(t):
    return t.split('>')[0].strip() or 'Kunst'


def load_feed():
    with urllib.request.urlopen(urllib.request.Request(FEED, headers=UA), timeout=120) as r:
        x = r.read().decode('utf-8')
    clean = lambda s: re.sub(r'<!\[CDATA\[|\]\]>', '', s or '').replace('&amp;', '&').replace('&gt;', '>').replace('&quot;', '"').strip()
    works = []
    for b in re.findall(r'<item>([\s\S]*?)</item>', x):
        g = lambda t: clean((re.search(f'<{t}>([\\s\\S]*?)</{t}>', b) or [None, ''])[1])
        if g('g:availability') != 'in_stock':
            continue
        imgs = [g('g:image_link')] + [clean(u) for u in re.findall(r'<g:additional_image_link>([^<]+)', b)]
        title, brand = g('title'), g('g:brand')
        name = title.split(f' von {brand}')[0] if f' von {brand}' in title else title.split(' – ')[0]
        material = title.split(' – ', 1)[1].split(',')[0].strip() if ' – ' in title else ''
        if re.search(r'\d\s*cm', material):               # feed title without a technique: take it from the description
            m = re.search(r'(?:Acryl|Öl|Aquarell|Mischtechnik|Mixed Media|Tusche)[^.,;]{0,25} auf [A-ZÄÖÜ]\w+', g('description'))
            material = m.group(0) if m else type_name(g('g:product_type'))
        nums = re.findall(r'(\d+(?:[.,]\d+)?)\s*cm', g('g:size'))
        size = f'{nums[0]} × {nums[1]} cm' if len(nums) >= 2 else g('g:size')
        works.append(dict(id=g('g:id'), name=name, artist=brand, material=material, size=size, price=g('g:price'),
                          type=g('g:product_type'), desc=g('description'), link=g('link'), main=imgs[0],
                          details=[u for u in imgs[1:] if re.search(r'_d\d', u, re.I)],
                          rooms=[u for u in imgs[1:] if re.search(r'_ra\d|[-_]ra\d', u, re.I)]))
    return works


# ---------------------------------------------------------------- image analysis (no numpy/PIL: ffmpeg -> raw gray)
def gray(path, w=160):
    iw, ih = probe_size(path)
    h = max(2, round(ih * w / iw / 2) * 2)
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-vf', f'scale={w}:{h},format=gray', '-f', 'rawvideo', '-'],
                         capture_output=True).stdout
    return raw, w, h


def find_art_in_room(path):
    """Locate the artwork in a room mock-up: textured block on a smooth wall in the upper part. -> (cx, cy, bw, bh) normalised."""
    px, w, h = gray(path)
    var = [[0.0] * w for _ in range(h)]
    for y in range(1, h - 1):
        row = y * w
        for x in range(1, w - 1):
            c = px[row + x]
            var[y][x] = abs(c - px[row + x - 1]) + abs(c - px[row + x + 1]) + abs(c - px[row - w + x]) + abs(c - px[row + w + x])
    top = int(h * 0.66)
    cols = [sum(1 for y in range(2, top) if var[y][x] > 14) for x in range(w)]
    thr = max(cols) * 0.35
    best, cur, start = (0, 0, 0), 0, 0
    for x, v in enumerate(cols + [0]):
        if v > thr:
            if cur == 0:
                start = x
            cur += 1
        else:
            if cur > best[0]:
                best = (cur, start, x)
            cur = 0
    _, x0, x1 = best
    rows = [sum(1 for x in range(x0, x1) if var[y][x] > 14) for y in range(h)]
    rthr = max(rows[:top]) * 0.35
    ys = [y for y in range(top) if rows[y] > rthr]
    y0, y1 = (min(ys), max(ys)) if ys else (int(h * .15), int(h * .5))
    return ((x0 + x1) / 2 / w, (y0 + y1) / 2 / h, (x1 - x0) / w, (y1 - y0) / h)


def tone(path):
    """Mean brightness and contrast (std dev) of the grey image, 0-255."""
    px, w, h = gray(path, 96)
    n = len(px) or 1
    mean = sum(px) / n
    return mean, (sum((p - mean) ** 2 for p in px) / n) ** 0.5


def striking(path):
    """How eye-catching an image is for the first second: colour + contrast."""
    return saturation(path) + tone(path)[1]


def saturation(path):
    r = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-vf', 'scale=96:-2,signalstats,metadata=print:key=lavfi.signalstats.SATAVG',
                        '-f', 'null', '-'], capture_output=True, text=True)
    m = re.search(r'SATAVG=([\d.]+)', r.stderr + r.stdout)
    return float(m.group(1)) if m else 30.0


# ---------------------------------------------------------------- music (music/tracks.json, built by tools/music_pool.py)
# cut style per mood: crossfade length (s) and zoom "punch" on each cut
MOODS = {'ruhig': dict(xf=0.45, punch=0.0), 'elegant': dict(xf=0.22, punch=0.025), 'modern': dict(xf=1 / 30, punch=0.06),
         'spannend': dict(xf=0.18, punch=0.045), 'weihnachten': dict(xf=0.3, punch=0.02)}
RECENT_TRACKS = 30          # a track is not reused within the last N videos (100 tracks since 07.12.2026)


def pick_track(mood, state, rnd):
    """Tracks of the mood, not used recently; weight = learned score (Instagram watch time later, default 1).
    Small moods run out of fresh tracks first: then fall back to the last 15, then 7 videos, before repeating."""
    tracks = [t for t in json.load(open('music/tracks.json', encoding='utf-8')) if t.get('enabled', True)]
    used = [h.get('track') for h in state['history']]
    scores = state.get('track_scores', {})
    pools = [[t for t in tracks if t['mood'] == mood and t['file'] not in used[-n:]] for n in (RECENT_TRACKS, 15, 7)]
    pools += [[t for t in tracks if t['mood'] == mood], [t for t in tracks if t['file'] not in used[-RECENT_TRACKS:]]]
    for pool in pools:
        if pool:
            return rnd.choices(pool, weights=[scores.get(t['file'], 1.0) for t in pool])[0]
    raise SystemExit('music/tracks.json ist leer')


def music_cut(track, total, path, rnd):
    """Cut `total` s from the 30 s clip, starting on a bar (4 beats) so the first cut lands on a downbeat."""
    B = 60 / track['bpm']
    bars = [track['first_beat'] + k * 4 * B for k in range(8)]
    bars = [x for x in bars if x + total + 0.2 <= 30.0] or [track['first_beat']]
    start = rnd.choice(bars[:4])
    ff(['-ss', f'{start:.3f}', '-i', 'music/' + track['file'], '-t', f'{total + 0.1:.3f}', '-af',
        f'afade=t=in:d=0.08,afade=t=out:st={max(0.5, total - 1.3):.2f}:d=1.3,loudnorm=I=-15:TP=-1.5,aresample=48000',
        '-ac', '2', '-c:a', 'aac', '-b:a', '192k', path])
    return start


# ---------------------------------------------------------------- rendering
def base_still(name, s):
    """K-times supersampled still: cover / fit (artwork on blurred bg with shadow)."""
    out, img, WK, HK = f'work/{name}_base.png', s['img'], W * K, H * K
    if s['mode'] == 'cover':
        fc = (f"[0]scale={WK}:{HK}:force_original_aspect_ratio=increase,crop={WK}:{HK}:(iw-ow)*{s.get('cx', .5):.4f}:(ih-oh)*{s.get('cy', .5):.4f}"
              + (f",gblur=sigma={s['blur']}" if s.get('blur') else '') + f",eq=brightness={-s.get('dark', 0)}")
    else:
        (bw, bh), yc = s.get('box', (940, 1100)), s.get('yc', 800)
        fc = (f"[0]split[a][b];[a]scale={W // 6}:{H // 6}:force_original_aspect_ratio=increase,crop={W // 6}:{H // 6},gblur=sigma=9,"
              f"scale={WK}:{HK},eq=brightness={-s.get('dark', .2)}:saturation=1.15[bg];"
              f"[b]scale={bw * K}:{bh * K}:force_original_aspect_ratio=decrease,format=rgba,split[f1][f2];"
              f"[f2]colorchannelmixer=rr=0:gg=0:bb=0:aa=0.55,pad=iw+160:ih+160:80:80:color=black@0,gblur=sigma=28[sh];"
              f"[bg][sh]overlay=(W-w)/2:{yc * K}-h/2+24[t];[t][f1]overlay=(W-w)/2:{yc * K}-h/2")
    ff(['-i', img, '-filter_complex', fc, '-frames:v', '1', out])
    return out


def band():
    p = 'work/band.png'
    if not os.path.exists(p):
        ff(['-f', 'lavfi', '-i', 'color=white@0:s=420x2600,format=rgba', '-vf',
            "geq=r=255:g=255:b=255:a='255*0.20*exp(-pow((X-210)/80\\,2))',rotate=0.35:c=none:ow=rotw(0.35):oh=roth(0.35)",
            '-frames:v', '1', p])
    return p


def drawtexts(name, i, t, lead):
    """One drawtext per line; pop-in on its beat (size bounce), fade."""
    at = lead + t.get('at', 0.0)
    gate = f"gte(t\\,{at:.3f})"
    e = f"exp(-11*max(t-{at:.3f}\\,0))*{gate}"
    alpha = f"clip((t-{at:.3f})/0.12\\,0\\,1)" if at > 0.01 else '1'
    pop = t.get('pop', 0.22)
    step = int(t['size'] * t.get('lh', 1.45 if t.get('box') else 1.22))
    out = []
    for j, line in enumerate(t['text'].split('\n')):
        tf = f'work/{name}_t{i}_{j}.txt'
        with open(tf, 'w', encoding='utf-8') as f:
            f.write(line)
        S = min(t['size'], int(t.get('maxw', 960) / max(1, len(line)) / t.get('cw', 0.50 if 'playfair' in t['font'] else 0.53)))  # auto-shrink long lines
        o = [f"fontfile={t['font']}", f"textfile={tf}", 'expansion=none', f"fontsize='{S}*(1+{pop}*{e})'",
             f"fontcolor={t.get('color', 'white')}", "x=(w-text_w)/2", f"y='{t['y'] + j * step}-{S * pop / 2:.1f}*{e}'", f"alpha='{alpha}'"]
        o += (['box=1', f"boxcolor={t.get('boxcolor', 'black@0.55')}", f"boxborderw={t.get('pad', '18|34')}"] if t.get('box')
              else ['shadowcolor=black@0.7', 'shadowx=0', 'shadowy=3'])
        out.append('drawtext=' + ':'.join(o))
    return ','.join(out)


PAD_FRAMES = 3             # extra frames per segment; the final -t cuts the reel to its exact length


def check_length(path, total):
    """Never hand on a reel whose picture ends before the music (02.12.2026: 3.1 s picture, 14 s sound)."""
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,duration', '-of', 'csv=p=0', path],
                       capture_output=True, text=True)
    d = {k: float(v) for k, v in (l.split(',')[:2] for l in r.stdout.split() if ',' in l and l.split(',')[1] not in ('', 'N/A'))}
    if d.get('video', 0) < total - 0.2 or d.get('audio', 0) < total - 0.2:
        raise SystemExit(f'Video kaputt: Bild {d.get("video", 0):.1f} s, Ton {d.get("audio", 0):.1f} s, soll {total:.1f} s – nicht posten')


def render_segment(name, s, length, lead, punch):
    b = base_still(name, s)
    n = max(2, math.ceil(length * FPS - 1e-6) + PAD_FRAMES)   # spare frames: a segment that ends early stops the xfade chain
    z0, z1 = s.get('z', (1.0, 1.06))
    (fx0, fy0), (fx1, fy1) = s.get('f0', (.5, .5)), s.get('f1', s.get('f0', (.5, .5)))
    ease = f"(0.5-0.5*cos(PI*min(on/{n - 1}\\,1)))"
    zz = f"({z0}+({z1}-{z0})*{ease}+{punch}*exp(-on/{0.10 * FPS:.2f}))"
    fx, fy = f"({fx0}+({fx1}-{fx0})*{ease})", f"({fy0}+({fy1}-{fy0})*{ease})"
    zp = (f"zoompan=z='{zz}':x='max(0\\,min(iw-iw/zoom\\,{fx}*iw-iw/zoom/2))':y='max(0\\,min(ih-ih/zoom\\,{fy}*ih-ih/zoom/2))'"
          f":d={n}:s={W}x{H}:fps={FPS}")
    args, chain = ['-i', b], f"[0]{zp}"
    if s.get('sweep'):
        args += ['-loop', '1', '-i', band()]
        st = lead + s['sweep']
        chain += f"[z];[z][1]overlay=x='-600+({W}+1200)*(t-{st:.2f})/1.4':y=-350:enable='between(t\\,{st:.2f}\\,{st + 1.4:.2f})':shortest=1"
    for i, t in enumerate(s.get('texts', [])):
        chain += ',' + drawtexts(name, i, t, lead)
    out = f'work/{name}.mp4'
    ff(args + ['-filter_complex', chain + ',format=yuv420p', '-frames:v', str(n), '-c:v', 'libx264', '-crf', '14', '-preset', 'fast', out])
    return out


def render(segs, mood, track, out_dir, rnd):
    """segs carry 'beats'; cuts land exactly on the track's beats, crossfades centred on the beat."""
    B = 60 / track['bpm']
    xf, punch = MOODS[mood]['xf'], MOODS[mood]['punch']
    bounds = [0.0]
    for s in segs:
        bounds.append(round((bounds[-1] + s['beats'] * B) * FPS) / FPS)
    total = bounds[-1]
    music = f'{out_dir}/music.m4a'
    music_cut(track, total, music, rnd)
    files = []
    for i, s in enumerate(segs):
        lead = 0 if i == 0 else xf / 2
        tail = 0 if i == len(segs) - 1 else xf / 2
        length = bounds[i + 1] - bounds[i] + lead + tail
        for t in s.get('texts', []):          # 'at' given in beats -> seconds
            t['at'] = t.get('beat', 0) * B
        files.append(render_segment(f'{os.path.basename(out_dir)}_s{i}', s, length, lead, punch if i else punch / 2))
    args, fc, last = [], [], '[0]'
    for f in files:
        args += ['-i', f]
    for i in range(1, len(files)):
        fc.append(f"{last}[{i}]xfade=transition={segs[i].get('tr', 'fade')}:duration={xf:.4f}:offset={bounds[i] - xf / 2:.4f}[x{i}]")
        last = f'[x{i}]'
    out = f'{out_dir}/reel.mp4'
    ff(args + ['-i', music, '-filter_complex', ';'.join(fc), '-map', last, '-map', f'{len(files)}:a', '-r', str(FPS),
               '-c:v', 'libx264', '-preset', 'slow', '-crf', '19', '-profile:v', 'high', '-pix_fmt', 'yuv420p',
               '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', '-t', f'{total:.3f}', out])
    os.remove(music)
    check_length(out, total)
    cover_at = round(bounds[1] + 0.6, 2)
    ff(['-ss', f'{cover_at:.2f}', '-i', out, '-frames:v', '1', '-q:v', '3', f'{out_dir}/cover.jpg'])
    return out, total, cover_at


# ---------------------------------------------------------------- templates
HOOKS = {
    # every line is used at most once per 30 days (common.fresh), so each list must cover a whole month
    'detail': ['Schauen Sie mal\nganz genau hin …', 'Erst das Detail.\nDann das ganze Bild.', 'Jeder Strich\nvon Hand',
               'Ganz nah dran', 'Kleines Detail,\ngroße Wirkung', 'Das sieht man erst\naus der Nähe',
               'Hier lohnt sich\nein zweiter Blick', 'Was entdecken Sie\nzuerst?', 'Kunst steckt\nim Detail',
               'Pinselstrich\nfür Pinselstrich', 'Vom Detail\nzum ganzen Werk', 'Nehmen Sie sich\nkurz Zeit dafür',
               'Ahnen Sie schon,\nwas es wird?', 'Kommen Sie ruhig\nnäher', 'Das Schönste steckt\nim Kleinen',
               'Ein Blick,\nder sich lohnt'],
    'groesse': ['Raten Sie mal,\nwie groß es ist', 'Wie groß ist es\nwirklich?', 'Klein oder groß?\nSchätzen Sie mal!',
                'Passt es über\nIhr Sofa?', 'So wirkt es\nim Raum', 'Erst ganz nah,\ndann im Raum',
                'Wie viele Zentimeter\nschätzen Sie?', 'Stellen Sie es sich\nbei Ihnen vor', 'In welchen Raum\npasst es?',
                'Größer, als Sie\ndenken?', 'Ein Werk\nverändert den Raum', 'Wo hätten Sie\nPlatz dafür?',
                'Vom Detail\nins Zimmer', 'Wie groß würden Sie\nes schätzen?', 'So sieht es\nzu Hause aus'],
    'kuenstler3': ['3 Werke von\n{artist}', 'Kunst von\n{artist}', 'Kennen Sie schon\n{artist}?', 'Heute im Blick:\n{artist}',
                   'Dreimal\n{artist}', 'Im Fokus:\n{artist}', 'Entdecken Sie\n{artist}', 'Unsere Auswahl:\n{artist}',
                   'Bei uns zu sehen:\n{artist}', 'Die Kunst von\n{artist}'],
    'geschenk': ['Geschenkidee:\nein echtes Original', 'Original-Kunst\nunter {limit} €', 'Noch kein\nGeschenk?',
                 'Kunst verschenken\nbis {limit} €', 'Ein Geschenk,\ndas bleibt', 'Einmaliges\nverschenken'],
    'willkommen': ['Wir begrüßen\n{artist}', 'Herzlich willkommen,\n{artist}', 'Neu bei uns:\n{artist}'],
    'neuewerke': ['Neue Werke von\n{artist}', 'Frisch eingetroffen:\n{artist}', 'Neu im Shop:\n{artist}'],
}
PAINTING_ONLY = re.compile(r'Strich|Pinsel|von Hand|ganze Bild|Sofa')      # not for prints, photos, sculptures


def hook_pool(tpl, w):
    """Opening lines that are true for this work."""
    if is_print(w) or re.search(r'skulptur|bronze|plastik|objekt|stein|holz', (w['type'] + ' ' + w['material']).lower()):
        return [h for h in HOOKS[tpl] if not PAINTING_ONLY.search(h)]
    return HOOKS[tpl]


ONE_ARTIST = ('kuenstler3', 'willkommen', 'neuewerke')
IG_HANDLE = '@crelala_kunst'
FOLLOW_IG = f'➕ Folgen Sie {IG_HANDLE} – jeden Tag neue Kunst'
FOLLOW_FB = '➕ Folgen Sie Crelala Kunst – jeden Tag neue Kunst'


def img(url):
    return fetch(url, 'cache/' + re.sub(r'[^\w.-]', '_', url.split('/uploads/')[-1]))


def end_card(w, beats, rnd):
    return dict(img=img(w['main']), mode='fit', box=(700, 700), yc=700, dark=.45, beats=beats, z=(1.0, 1.035), texts=[
        dict(text='CRELALA KUNST', font=LATO_B, size=38, y=205, color='white@0.85', pop=0),
        dict(text=f"„{w['name']}“", font=PF_I, size=68 if len(w['name']) < 22 else 52, y=1100, beat=.5),
        dict(text=w['artist'], font=LATO, size=50, y=1190, beat=1),
        dict(text=f"{w['material']}  ·  {w['size']}", font=LATO, size=36, y=1262, beat=1.5, pop=0),
        dict(text=euro(w['price']), font=LATO_B, size=72, y=1322, beat=2),
        dict(text='crelala.de  ·  Link in Bio', font=LATO_B, size=40, y=1450, beat=3, box=True, boxcolor=f'{RED}@0.95'),
        dict(text=f'Täglich neue Kunst: {IG_HANDLE}', font=LATO, size=34, y=1530, beat=3.5, pop=0),
    ])


def single_work(tpl, w, mood, rnd, hook):
    """detail / groesse: detail(s) -> whole work (light sweep) -> room (size) -> end card."""
    d = sorted((img(u) for u in w['details'][:2]), key=striking, reverse=True)   # strongest image opens the reel
    room = img(w['rooms'][0])
    rcx, rcy, rbw, rbh = find_art_in_room(room)
    iw, ih = probe_size(room)
    sc = max(W / iw, H / ih)
    off = min(max(rcx * iw * sc - W / 2, 0), iw * sc - W)
    cxp = off / (iw * sc - W) if iw * sc > W else .5
    focus = ((rcx * iw * sc - off) / W, rcy)
    zin = max(1.0, min(2.4, 0.86 / max(0.05, rbw * iw * sc / W)))
    first = dict(img=d[0], mode='cover', beats=0, z=(1.18, 1.0), f0=(.5, .5), texts=[
        dict(text=hook, font=LATO_B, size=76, y=300, box=True, pop=0.12)])
    segs = [first]
    if len(d) > 1:
        segs.append(dict(img=d[1], mode='cover', beats=0, z=(1.12, 1.12), f0=(.5, .2), f1=(.5, .8)))
    segs.append(dict(img=img(w['main']), mode='fit', beats=0, z=(1.0, 1.07), sweep=0.4, texts=[
        dict(text=f"„{w['name']}“", font=PF_I, size=80 if len(w['name']) < 20 else 60, y=1410, beat=1),
        dict(text=w['artist'], font=LATO, size=48, y=1510, beat=1.5)]))
    size_txt = dict(text=w['size'], font=LATO_B, size=96 if tpl == 'groesse' else 72, y=1330, beat=3 if tpl == 'groesse' else 1.5, box=True)
    segs.append(dict(img=room, mode='cover', cx=cxp, beats=0, z=(zin if tpl == 'groesse' else 1.15, 1.0), f0=focus, f1=(.5, .5), texts=[size_txt]))
    segs.append(end_card(w, 0, rnd))
    # first cut comes early (~2 s): something changes before the viewer decides to swipe
    sec = [2.0, 2.2, 2.8, 3.6 if tpl == 'groesse' else 2.8, 3.6] if len(d) > 1 else [2.2, 2.8, 3.6, 3.6]
    return segs, sec


def multi_work(tpl, ws, mood, rnd, hook, question):
    # opener: the most eye-catching WHOLE work (not a crop), true colours (only the blurred background is darkened),
    # text above and below the work instead of on top of it
    opener = max((img(w['main']) for w in ws), key=striking)
    segs = [dict(img=opener, mode='fit', box=(980, 1000), yc=1000, dark=.35, beats=0, z=(1.06, 1.0), texts=[
        dict(text=hook, font=PF_BI, size=84, y=215, pop=.12),
        dict(text=question, font=LATO_B, size=50, y=1590, beat=1, box=True)])]
    for i, w in enumerate(ws):
        segs.append(dict(img=img(w['main']), mode='fit', box=(900, 1000), yc=870, beats=0, z=(1.0, 1.06), sweep=.5, tr='slideleft',
                         texts=[dict(text=str(i + 1) if len(ws) > 1 else 'CRELALA KUNST', font=PF_B, size=150 if len(ws) > 1 else 60, y=165),
                                dict(text=f"„{w['name']}“" + ('' if tpl in ONE_ARTIST else f"  ·  {w['artist']}"), font=PF_I, size=58, y=1395, beat=.5),
                                dict(text=f"{w['size']}  ·  {euro(w['price'])}", font=LATO_B, size=46, y=1485, beat=1, box=True)]))
    segs.append(dict(img=img(ws[-1 if len(ws) < 2 else 1]['main']), mode='cover', blur=40, dark=.25, beats=0, z=(1.08, 1.0), texts=[
        dict(text='CRELALA KUNST', font=LATO_B, size=38, y=205, color='white@0.85', pop=0),
        dict(text='Alle Werke\nim Shop', font=PF_BI, size=110, y=560),
        dict(text='crelala.de  ·  Link in Bio', font=LATO_B, size=44, y=860, beat=1, box=True, boxcolor=f'{RED}@0.95'),
        dict(text=f'Täglich neue Kunst:\n{IG_HANDLE}', font=LATO_B, size=50, y=1040, beat=2)]))
    return segs, [2.2] + [2.7] * len(ws) + [3.4]


# ---------------------------------------------------------------- quality gate
REJECTED = []           # (work, reason) of this run, shown in the GitHub summary
_QC = {}


def quality(w, full):
    """None if the work makes a good reel, else the reason. full = detail/groesse (needs details + room view)."""
    key = (w['id'], full)
    if key in _QC:
        return _QC[key]
    reason = None
    try:
        m = img(w['main'])
        iw, ih = probe_size(m)
        mean, sd = tone(m)
        if min(iw, ih) < 600:
            reason = f'Hauptbild zu klein ({iw}×{ih})'
        elif sd < 16 or not 25 < mean < 235:
            reason = 'Hauptbild zu dunkel/hell oder zu flau'
        elif len(w['name']) > 48:
            reason = 'Titel zu lang für das Video'
        elif full:
            for u in w['details'][:2]:
                p = img(u)
                dw, dh = probe_size(p)
                if min(dw, dh) < 900:
                    reason = f'Detailbild zu klein ({dw}×{dh})'
                elif tone(p)[1] < 10:
                    reason = 'Detailbild ohne Struktur'
                if reason:
                    break
            if not reason:
                r = img(w['rooms'][0])
                rw, rh = probe_size(r)
                cx, cy, bw, bh = find_art_in_room(r)
                if max(rw, rh) < 900:
                    reason = f'Raumansicht zu klein ({rw}×{rh})'
                elif not (0.06 < bw < 0.95 and 0.03 < bh < 0.85):
                    reason = 'Werk in der Raumansicht nicht sicher erkannt'
    except Exception as e:                     # broken/missing image = not usable
        reason = f'Bild nicht ladbar ({type(e).__name__})'
    if reason:
        REJECTED.append((w, reason))
    _QC[key] = reason
    return reason


# ---------------------------------------------------------------- selection rules
MAX_TRIES = 15          # candidates checked per template (each check downloads a few images)


def choose(works, tpl, state, day, rnd):
    recent_ids = {i for h in state['history'][-90:] for i in h['ids']}
    if os.path.exists('carousel_state.json'):           # works of the carousels never come back in a reel
        recent_ids |= {i for h in json.load(open('carousel_state.json', encoding='utf-8'))['history'] for i in h['ids']}
    recent_art = [h['artist'] for h in state['history'][-4:]]
    ok = [w for w in works if w['id'] not in recent_ids and w['artist'] not in recent_art]
    if tpl in ('detail', 'groesse'):
        need = 2 if tpl == 'detail' else 1
        c = [w for w in ok if w['rooms'] and len(w['details']) >= need and len(w['desc']) > 80]
        rnd.shuffle(c)
        return next(([w] for w in c[:MAX_TRIES] if not quality(w, True)), None)
    if tpl == 'kuenstler3':
        by = {}
        for w in ok:
            by.setdefault(w['artist'], []).append(w)
        arts = [a for a, v in by.items() if len(v) >= 3]
        rnd.shuffle(arts)
        for a in arts[:6]:
            c = by[a][:]
            rnd.shuffle(c)
            good = [w for w in c[:6] if not quality(w, False)]
            if len(good) >= 3:
                return good[:3]
        return None
    if tpl == 'geschenk':
        c = [w for w in ok if float(w['price'].split()[0]) <= 400 and not is_print(w)]
        rnd.shuffle(c)
        pick, seen = [], set()
        for w in c[:MAX_TRIES * 2]:
            if w['artist'] not in seen and not quality(w, False):
                pick.append(w); seen.add(w['artist'])
            if len(pick) == 3:
                return pick
    return None


def choose_welcome(works, artist, rnd):
    """1-3 works of a new artist (one is enough)."""
    c = [w for w in works if w['artist'] == artist]
    rnd.shuffle(c)
    good = []
    for w in c[:MAX_TRIES]:
        if not quality(w, False):
            good.append(w)
        if len(good) == 3:
            break
    return good or None


def pick_mood(ws, tpl, day, rnd):
    if tpl == 'geschenk' or (day.month == 12 and day.day <= 24 and rnd.random() < 0.2):
        return 'weihnachten'
    if tpl == 'groesse' and rnd.random() < 0.5:
        return 'spannend'
    t = ' '.join(w['type'] + ' ' + w['material'] for w in ws).lower()
    if re.search(r'aquarell|landschaft|natur|pastell', t):
        return 'ruhig'
    sat = saturation(img(ws[0]['main']))
    if re.search(r'pop|figur|gesicht|portr', t) or sat > 55:
        return 'modern'
    return 'elegant'


# ---------------------------------------------------------------- captions + hashtags
TECH = [(r'aquarell', '#aquarell'), (r'acryl', '#acrylmalerei'), (r'öl', '#ölmalerei'), (r'skulptur|bronze|stein', '#skulptur'),
        (r'foto', '#fotokunst'), (r'holzschnitt|druckgrafik|radierung', '#druckgrafik'), (r'mischtechnik|collage', '#mixedmedia')]
STYLE = [(r'street ?art|graffiti', '#streetart'), (r'urban', '#urbanart'), (r'abstrakt', '#abstraktekunst'), (r'pop', '#popart'),
         (r'gesicht|portr', '#portraitmalerei'), (r'figur', '#figurativekunst'), (r'landschaft', '#landschaftsmalerei'),
         (r'tier', '#tiermalerei'), (r'blume|pflanze|flora', '#blumenmalerei'), (r'afrikan', '#afrikanischekunst')]

# Instagram reads the first caption line like a search query -> plain search words after the title
SUBJECT = [(r'fotograf|fotoprint', 'Fotokunst'), (r'skulptur|bronze', 'Skulptur'), (r'objektkunst|assemblage', 'Objektkunst'),
           (r'gesicht|portr', 'Porträt'), (r'blume|flora|pflanze', 'Blumenbild'), (r'landschaft', 'Landschaftsbild'),
           (r'tier', 'Tierbild'), (r'street ?art|graffiti', 'Street-Art-Bild'), (r'urban', 'Stadtbild'),
           (r'abstrakt', 'Abstraktes Bild'), (r'figur', 'Figuratives Bild'), (r'afrikan', 'Afrikanische Malerei'), (r'natur', 'Naturbild')]
MEDIUM = [(r'aquarell(?!papier)|aquarellfarbe', 'als Aquarell'), (r'\böl\b', 'in Öl'), (r'acryl(?!glas)', 'in Acryl'),
          (r'mixed media|mischtechnik|collage', 'in Mischtechnik'), (r'tusche', 'in Tusche')]


def search_words(w):
    """e.g. 'Blumenbild in Acryl – Original kaufen' / 'Fotokunst – Kunstdruck kaufen'."""
    t = (w['type'] + ' ' + w['material'] + ' ' + w['name']).lower()
    subj = next((s for rx, s in SUBJECT if re.search(rx, t)), 'Gemälde')
    if is_print(w):
        return f'{subj} – Kunstdruck kaufen'
    med = next((m for rx, m in MEDIUM if re.search(rx, w['material'].lower())), '')
    return f'{subj} {med}'.strip() + ' – Original kaufen'


PRINT = re.compile(r'print|druck|gicl[eé]e|edition|auflage|aquagrafie|fotografie|foto auf|lithogra|siebdruck|holzschnitt|radierung|kopie', re.I)


def is_print(w):
    """Prints/photos/graphics come in editions: never call them 'Unikat'."""
    return bool(PRINT.search(w['material'] + ' ' + w['type']))


def hashtags(ws, day):
    """5 tags (Instagram max. 5): own brand tag + technique + style + season + original/print."""
    t = ' '.join(w['type'] + ' ' + w['material'] + ' ' + w['name'] for w in ws).lower()
    pick = lambda table: next((tag for rx, tag in table if re.search(rx, t)), None)
    season = '#kunstgeschenk' if day.month == 12 and day.day <= 24 else '#kunstfürszuhause'
    mid = [x for x in (pick(TECH), pick(STYLE)) if x]
    for fill in ('#zeitgenössischekunst', '#malerei'):
        if len(mid) < 2:
            mid.append(fill)
    prints = sum(is_print(w) for w in ws)
    last = '#kunstdruck' if prints == len(ws) else '#kunstgalerie' if prints else '#originalkunst'
    return ['#CrelalaKunst'] + mid + [season, last]


def sentences(text, limit=230, skip=''):
    """First sentences of the description; drops the sentence that just repeats the material (shown below anyway)."""
    out = ''
    for s in re.split(r'(?<=[.!?])\s+', text):
        if skip and skip[:14].lower() in s.lower():
            continue
        if len(out) + len(s) > limit:
            break
        out += (' ' if out else '') + s
    return out or text[:limit]


def captions(tpl, ws, day):
    """Title first (no questions), then description/details, then shop link + follow."""
    if len(ws) == 1 and tpl not in ('willkommen', 'neuewerke'):
        w = ws[0]
        kind = '' if is_print(w) else ' · Original, Unikat'
        lines = [f"„{w['name']}“ von {w['artist']} · {search_words(w)}", '', sentences(w['desc'], skip=w['material']), '',
                 f"🖼 {w['material']} · {w['size']}{kind}", f"💶 {euro(w['price'])}"]
    else:
        word = 'Werke' if any(is_print(w) for w in ws) else 'Originale'
        lines = [f"Wir begrüßen {ws[0]['artist']} bei CRELALA KUNST · Neue Kunst online kaufen" if tpl == 'willkommen'
                 else f"Neue Werke von {ws[0]['artist']} · Kunst online kaufen bei CRELALA" if tpl == 'neuewerke'
                 else f"3 {word} von {ws[0]['artist']} · Kunst online kaufen bei CRELALA" if tpl == 'kuenstler3'
                 else f"Geschenkidee: 3 {word} bis 400 € · Kunst {'zu Weihnachten ' if day.month == 12 else ''}verschenken", '']
        for i, w in enumerate(ws):
            lines.append(f"{i + 1}️⃣ „{w['name']}“{'' if tpl in ONE_ARTIST else ' von ' + w['artist']} · {w['size']} · {euro(w['price'])}")
    tags = ' '.join(hashtags(ws, day))
    shop = '🛒 ' + ('Zum Werk' if len(ws) == 1 else 'Zu den Werken')
    ig = '\n'.join(lines + ['', f'{shop}: Link in Bio → crelala.de', FOLLOW_IG, '', tags])
    fb = '\n'.join(lines + ['', f"{shop}: " + (ws[0]['link'] if len(ws) == 1 else 'https://crelala.de/kunst/'), FOLLOW_FB, '', tags])
    return ig, fb


# ---------------------------------------------------------------- main
BASE = {'groesse': 2, 'detail': 2, 'kuenstler3': 1, 'geschenk': 1}     # base share of each template


def learned(state, kind, key):
    """Weight learned from Instagram results by insights.py (1 = neutral), clamped so nothing dies out."""
    return min(2.5, max(0.4, state.get('learn', {}).get(kind, {}).get(key, 1.0)))


def template_order(day, state, rnd):
    """Weighted random order: base share x learned weight; yesterday's template is 4x less likely (variety)."""
    last = state['history'][-1]['template'] if state['history'] else None
    pool = {t: b * learned(state, 'template', t) * (0.25 if t == last else 1) for t, b in BASE.items()
            if t != 'geschenk' or (day.month == 12 and day.day <= 22)}
    order = []
    while pool:
        t = rnd.choices(list(pool), weights=list(pool.values()))[0]
        order.append(t)
        del pool[t]
    return order


# ---------------------------------------------------------------- posting time (learned per day group)
SLOTS = ['18:00', '18:30', '19:00', '19:30', '20:00']
LEARN_AFTER = 35        # evaluated posts before the learned time is used (until then: systematic test plan)
EXPLORE = 0.25          # afterwards: every ~4th day still tests the plan slot, so changes (season) are noticed


def day_group(day):
    """Mo-Do / Fr / Sa-So: enough posts per group to learn from within 1-2 months."""
    return 'mo-do' if day.weekday() <= 3 else 'fr' if day.weekday() == 4 else 'sa-so'


def plan_slot(day):
    """Test plan: each weekday walks through all 5 times on 5 consecutive weeks; neighbouring days differ."""
    week = (day.toordinal() - 1) // 7          # continuous week count (ISO weeks jump 53 -> 1 at new year)
    return SLOTS[(week + day.weekday()) % len(SLOTS)]


def pick_slot(day, state):
    lrn = state.get('learn', {})
    rnd = random.Random(day.isoformat() + '-slot')
    if lrn.get('posts', 0) < LEARN_AFTER or rnd.random() < EXPLORE:
        return plan_slot(day), 'Test'
    grp = day_group(day)
    score = {s: lrn.get('slot_group', {}).get(f'{grp} {s}', lrn.get('slot', {}).get(s, 1.0)) for s in SLOTS}
    return max(SLOTS, key=lambda s: (score[s], s == '19:00')), 'gelernt'


def run(date, tpl=None):
    day = dt.date.fromisoformat(date)
    rnd = random.Random(date)
    state = json.load(open('state.json', encoding='utf-8')) if os.path.exists('state.json') else {'history': []}
    works = load_feed()
    waiting, new = C.not_yet_welcomed(state)
    ws = hooks = None
    for a in C.welcome_due(new, state, day) if tpl in (None, 'willkommen') else []:
        if not any(w['artist'] == a for w in works):
            continue                                       # no work in the shop yet
        ws = choose_welcome(works, a, rnd)
        if ws:
            tpl = 'neuewerke' if a in state.get('only_new_works', []) else 'willkommen'   # not new to the gallery: no welcome
            hooks = C.fresh(HOOKS[tpl], day, strict=False)[:1]
            state.setdefault('welcomed', {})[a] = date     # saved only if the post went out
            break
        C.note(f'Begrüßung für {a} nicht möglich: kein Werk mit brauchbarem Bild. Normales Reel stattdessen.')
    works = [w for w in works if w['artist'] not in waiting]   # new artists show up in normal posts only after their welcome
    order = ([tpl] if tpl and tpl != 'willkommen' else []) + template_order(day, state, rnd) + ['groesse', 'detail', 'kuenstler3']
    for strict in (True, False):                           # second round only if every line was used within 30 days
        for t in order if not ws else []:
            got = choose(works, t, state, day, rnd)
            hooks = C.fresh(hook_pool(t, got[0]), day, strict) if got else None
            if hooks:
                ws, tpl = got, t
                break
    if not ws:
        raise SystemExit('Kein Werk hat die Qualitätsprüfung bestanden: ' + '; '.join(f"{w['name']}: {r}" for w, r in REJECTED[:10]))
    mood = pick_mood(ws, tpl, day, rnd)
    slot, why = pick_slot(day, state)
    track = pick_track(mood, state, rnd)
    raw_hook = rnd.choices(hooks, weights=[learned(state, 'hook', h) for h in hooks])[0]
    hook = raw_hook.format(artist=ws[0]['artist'], limit=400)
    if tpl in ('detail', 'groesse'):
        segs, sec = single_work(tpl, ws[0], mood, rnd, hook)
    else:
        segs, sec = multi_work(tpl, ws, mood, rnd, hook, 'Originale aus\nunserer Galerie' if tpl == 'geschenk' else 'Neu bei\nCRELALA KUNST' if tpl == 'willkommen' else 'Jetzt bei\nCRELALA KUNST')
    B = 60 / track['bpm']
    step = 2 if B < 0.6 else 1                      # fast tracks: cut every 2 beats
    for s, x in zip(segs, sec):
        s['beats'] = max(2, round(x / B / step) * step)
    out_dir = f'out/{date}-{tpl}'
    os.makedirs(out_dir, exist_ok=True)
    reel, total, cover_at = render(segs, mood, track, out_dir, rnd)
    ig, fb = captions(tpl, ws, day)
    open(f'{out_dir}/caption_instagram.txt', 'w', encoding='utf-8').write(ig)
    open(f'{out_dir}/caption_facebook.txt', 'w', encoding='utf-8').write(fb)
    meta = dict(date=date, template=tpl, mood=mood, track=track['file'], track_title=f"{track['title']} – {track['artist']} (Mixkit)",
                bpm=track['bpm'], seconds=round(total, 2), cover_at=cover_at, hook=raw_hook, post_at=slot,
                works=[{k: w[k] for k in ('id', 'name', 'artist', 'price', 'link')} for w in ws])
    json.dump(meta, open(f'{out_dir}/meta.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    state['history'].append(dict(date=date, template=tpl, ids=[w['id'] for w in ws], artist=ws[0]['artist'], track=track['file'],
                                 mood=mood, hook=raw_hook, seconds=round(total, 2), slot=slot))
    json.dump(state, open('state.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if os.environ.get('GITHUB_OUTPUT'):                  # hand over to the next workflow steps
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write(f'dir={out_dir}\nname={os.path.basename(out_dir)}\npost_at={slot}\n')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        works_md = ', '.join(f"[{w['name']} ({w['artist']})]({w['link']})" for w in ws)
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(f"## Reel {date}: {tpl}\n\n- Posten um **{slot} Uhr** ({why}, {day_group(day)})\n- Werke: {works_md}\n"
                    f"- Musik: {meta['track_title']}, Stimmung {mood}, {track['bpm']:.0f} BPM\n- Länge: {total:.1f} s\n\n"
                    f"### Text Instagram\n\n```\n{ig}\n```\n")
            if REJECTED:
                f.write('\n### Von der Qualitätsprüfung aussortiert\n\n'
                        + ''.join(f"- {w['name']} ({w['artist']}): {r}\n" for w, r in REJECTED))
    print(f"{date} {slot} {tpl:10} {mood:11} {track['file']:22} {total:5.1f}s  " + ' | '.join(f"{w['name']} ({w['artist']})" for w in ws))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    try:
        today = dt.datetime.now(ZoneInfo('Europe/Berlin')).date()
    except Exception:                                  # Windows without tzdata
        today = dt.date.today()
    ap.add_argument('--date', default=today.isoformat())
    ap.add_argument('--template', choices=['', 'groesse', 'detail', 'kuenstler3', 'geschenk', 'willkommen'], default='')
    a = ap.parse_args()
    run(a.date, a.template or None)
