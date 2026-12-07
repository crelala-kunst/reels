"""Build the music library: Mixkit (Stock Music Free License: social media + commercial OK, no credit needed).

python tools/music_pool.py            -> scrape mood pages, download, analyse, pick 40, write music/*.m4a + music/tracks.json + hoerliste.html
python tools/music_pool.py --add      -> keep every track in music/tracks.json (file, enabled, learned scores) and add new ones up to TARGET
Analysis is stdlib-only: tempo (onset autocorrelation + comb search), beat phase, loudest 30 s window starting on a beat.
"""
import json, math, os, re, subprocess, sys, urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, '.cache', 'mixkit')
OUT = os.path.join(ROOT, 'music')
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36'}
SR, HOP = 11025, 256
FPS = SR / HOP
CLIP = 30.0                      # seconds kept per track (Reels are <= 17 s)

MOODS = {   # mood -> (Mixkit list pages, how many to keep)
    'ruhig': (['mood/relaxing', 'mood/calm', 'mood/peaceful', 'tag/soft', 'mood/serene', 'mood/tender', 'mood/dreamy'], 10),
    'elegant': (['mood/elegant', 'tag/cocktail-lounge', 'tag/luxury', 'mood/smooth', 'tag/fashion', 'mood/glamorous',
                 'mood/romantic', 'genre/jazz', 'genre/lounge'], 10),
    'modern': (['tag/lo-fi', 'mood/upbeat', 'mood/happy', 'tag/lifestyle', 'mood/cheerful', 'mood/positive', 'mood/carefree'], 12),
    'spannend': (['tag/cinematic', 'mood/hopeful', 'mood/mysterious', 'mood/atmospheric'], 4),
    'weihnachten': (['tag/christmas', 'tag/modern-christmas', 'tag/traditional-christmas'], 5),
}
TARGET = {'ruhig': 29, 'elegant': 22, 'modern': 28, 'spannend': 11, 'weihnachten': 10}   # --add: 100 in total
SKIP_IDS = {'218', '272', '531'}   # checked by hand: Africa (no Christmas), Wedding Music, Lullaby Night
SKIP_GENRE = re.compile(r'corporate|children|kids|country|metal|horror|dubstep|marching|drone|gregorian|bluegrass|ska|sound elements', re.I)
# genres that fit each mood (art shop, calm brand) -- anything else is skipped
GENRES = {
    'ruhig': r'chillout|ambient|film score|underscore|classical|piano|acoustic|electronica|hip hop|lounge',
    'elegant': r'jazz|lounge|chillout|soul|bossa|house|blues',
    'modern': r'house|electronica|funk|pop|hip hop|lounge|chillout|disco|r&b|indie|lo-fi|soul',
    'spannend': r'film score|orchestral|cinematic|trailer|atmospher|ambient|electronica',
    'weihnachten': r'.',
}
BAD_TITLE = re.compile(r'horror|fright|scary|danger|creep|hallow|zombie|sad|tears|lonely|funeral|war|baby|child|daddy|grandma|kid|'
                       r'playhouse|birthday|train|clumsy|alabama|prayer|nightmare|ghost', re.I)
XMAS = re.compile(r'christmas|santa|holiday|ho ho|xmas|jingle|sleigh', re.I)
WINTER = re.compile(r'christmas|santa|holiday|ho ho|xmas|jingle|sleigh|winter|snow|freez|seasonal|bells|carol', re.I)


def get(url):
    import time
    for wait in (0, 20, 60, 120):                  # Mixkit answers 429 when asked too fast
        time.sleep(wait)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
    raise RuntimeError('429 ' + url)


def scrape():
    seen, pool = set(), []
    for mood, (pages, _) in MOODS.items():
        for p in pages:
            for page in ('', '?page=2'):
                try:
                    html = get(f'https://mixkit.co/free-stock-music/{p}/{page}').decode('utf-8', 'replace')
                except Exception:
                    continue
                for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
                    try:
                        data = json.loads(block)
                    except ValueError:
                        continue
                    for node in data.get('@graph', []):
                        for it in node.get('itemListElement', []) if isinstance(node, dict) else []:
                            if it.get('@type') != 'MusicRecording':
                                continue
                            m = re.search(r'/music/(\d+)/', it.get('url', ''))
                            d = re.match(r'PT(?:(\d+)M)?(?:(\d+)S)?', it.get('duration', ''))
                            if not m or not d:
                                continue
                            dur = int(d.group(1) or 0) * 60 + int(d.group(2) or 0)
                            key = (mood, m.group(1))
                            g, ti = it.get('genre', ''), it.get('name', '')
                            if (key in seen or m.group(1) in SKIP_IDS or dur < 45 or SKIP_GENRE.search(g) or not re.search(GENRES[mood], g, re.I)
                                    or BAD_TITLE.search(ti) or (mood != 'weihnachten' and XMAS.search(ti)) or (mood == 'weihnachten' and not WINTER.search(ti))):
                                continue
                            seen.add(key)
                            pool.append(dict(id=m.group(1), mood=mood, title=it.get('name', ''), genre=it.get('genre', ''),
                                             artist=it.get('byArtist', ''), seconds=dur, url=it['url'], source_page=p))
    return pool


def pcm(path, seconds=150):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-t', str(seconds), '-ac', '1', '-ar', str(SR), '-f', 's16le', '-'],
                         capture_output=True).stdout
    n = len(raw) // 2
    import array
    a = array.array('h'); a.frombytes(raw[:n * 2])
    return a


def analyse(path):
    a = pcm(path)
    frames = len(a) // HOP
    if frames < FPS * 40:
        return None
    loud = []
    for f in range(frames):
        s = 0
        seg = a[f * HOP:(f + 1) * HOP]
        for v in seg[::2]:
            s += v * v
        loud.append(math.log10(s / (HOP / 2) + 1.0))
    onset = [0.0] + [max(0.0, loud[i] - loud[i - 1]) for i in range(1, frames)]
    mean = sum(onset) / frames
    onset = [max(0.0, o - mean) for o in onset]

    def comb(P):
        best = (0.0, 0)
        for ph in range(int(P) + 1):
            s, k = 0.0, 0
            x = ph
            while x < frames:
                s += onset[int(round(x))] if int(round(x)) < frames else 0
                x += P; k += 1
            if s / max(k, 1) > best[0]:
                best = (s / max(k, 1), ph)
        return best

    cands = []
    for bpm in range(70, 171, 2):
        P = 60 * FPS / bpm
        sc, ph = comb(P)
        w = math.exp(-0.5 * (math.log2(bpm / 108) / 0.55) ** 2)      # prefer ~108 BPM (octave errors)
        cands.append((sc * w, sc, bpm, ph))
    cands.sort(reverse=True)
    _, raw_sc, bpm0, _ = cands[0]
    best = (0, bpm0, 0)
    for i in range(-20, 21):                                       # refine to 0.1 BPM
        bpm = bpm0 + i * 0.1
        sc, ph = comb(60 * FPS / bpm)
        if sc > best[0]:
            best = (sc, bpm, ph)
    sc, bpm, ph = best
    conf = sc / (sum(onset) / frames + 1e-9)
    period = 60 / bpm
    first_beat = ph / FPS
    sec = [sum(loud[int(i * FPS):int((i + 1) * FPS)]) / FPS for i in range(int(frames / FPS))]
    win = int(CLIP)
    best_start, best_e = 0.0, -1
    for s0 in range(0, max(1, len(sec) - win)):
        e = sum(sec[s0:s0 + win]) / win
        if e > best_e:
            best_e, best_start = e, s0
    k = max(0, round((best_start - first_beat) / period))           # snap window start to a beat
    start = first_beat + k * period
    level = sum(sec) / len(sec)
    var = math.sqrt(sum((x - level) ** 2 for x in sec) / len(sec))
    return dict(bpm=round(bpm, 2), confidence=round(conf, 2), start=round(start, 3), energy=round(best_e, 3), variance=round(var, 3))


def main():
    add = '--add' in sys.argv
    os.makedirs(CACHE, exist_ok=True); os.makedirs(OUT, exist_ok=True)
    old = json.load(open(os.path.join(OUT, 'tracks.json'), encoding='utf-8')) if add else []
    pool = scrape()
    print('candidates', len(pool), {m: sum(1 for p in pool if p['mood'] == m) for m in MOODS})
    picked = []
    used_ids = {t['mixkit_id'] for t in old}
    for mood, (_, keep) in MOODS.items():
        if add:
            keep = TARGET[mood] - sum(1 for t in old if t['mood'] == mood)
            if keep <= 0:
                continue
        cand = [p for p in pool if p['mood'] == mood and p['id'] not in used_ids][: keep * 3 + 6]
        cand = [p for p in cand if p['id'] not in used_ids]
        rows = []
        for p in cand:
            f = os.path.join(CACHE, p['id'] + '.mp3')
            if not os.path.exists(f):
                open(f, 'wb').write(get(p['url']))
            an = analyse(f)
            if not an:
                continue
            p.update(an)
            ok_tempo = 60 <= p['bpm'] <= 150 if mood != 'modern' else 78 <= p['bpm'] <= 140
            score = p['confidence'] * (1.3 if ok_tempo else 0.5) * (1.0 + (p['energy'] if mood in ('modern', 'spannend') else 0))
            rows.append((score, p))
            print(f"  {mood:11} {p['id']:>4} {p['bpm']:6.1f} bpm conf {p['confidence']:4.1f} E {p['energy']:.2f}  {p['title']} [{p['genre']}]")
        rows.sort(key=lambda r: -r[0])
        per_artist = {}
        for t in old:
            if t['mood'] == mood:
                per_artist[t['artist']] = per_artist.get(t['artist'], 0) + 1
        for score, p in rows:
            if sum(1 for q in picked if q['mood'] == mood) >= keep:
                break
            if per_artist.get(p['artist'], 0) >= (5 if add else 3) or p['id'] in used_ids:
                continue
            per_artist[p['artist']] = per_artist.get(p['artist'], 0) + 1
            used_ids.add(p['id'])
            picked.append(p)
    for f in os.listdir(OUT) if not add else []:   # fresh selection
        if f.endswith('.m4a'):
            os.remove(os.path.join(OUT, f))
    tracks = list(old)
    for p in picked:
        name = f"{p['mood']}-{p['id']}.m4a"
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', str(p['start']), '-i', os.path.join(CACHE, p['id'] + '.mp3'), '-t', str(CLIP),
                        '-af', 'afade=t=out:st=28.5:d=1.5', '-c:a', 'aac', '-b:a', '160k', '-ar', '48000', os.path.join(OUT, name)], check=True)
        tracks.append(dict(file=name, mood=p['mood'], bpm=p['bpm'], first_beat=0.0, title=p['title'], artist=p['artist'], genre=p['genre'],
                           mixkit_id=p['id'], source=f"https://mixkit.co/free-stock-music/{p['source_page']}/", license='Mixkit Stock Music Free License',
                           confidence=p['confidence'], energy=p['energy'], enabled=True))
    json.dump(tracks, open(os.path.join(OUT, 'tracks.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    rows = ''.join(f"<tr><td>{t['mood']}</td><td>{t['title']}</td><td>{t['artist']}</td><td>{t['genre']}</td><td>{t['bpm']:.0f}</td>"
                   f"<td><audio controls preload=none src='music/{t['file']}'></audio></td><td><code>{t['file']}</code></td></tr>" for t in tracks)
    open(os.path.join(ROOT, 'hoerliste.html'), 'w', encoding='utf-8').write(
        "<!doctype html><meta charset=utf-8><title>crelala Hörliste</title><style>body{font:15px system-ui;margin:24px}"
        "td,th{padding:6px 10px;border-bottom:1px solid #ddd;text-align:left}audio{height:32px}</style>"
        f"<h1>crelala Reels – Hörliste ({len(tracks)} Stücke)</h1><p>Jeweils der Ausschnitt, den die Videos nutzen. "
        "Gefällt eins nicht: Dateiname an Claude schicken (oder in music/tracks.json <code>enabled</code> auf false).</p>"
        f"<table><tr><th>Stimmung</th><th>Titel</th><th>Musiker</th><th>Genre</th><th>BPM</th><th>Anhören</th><th>Datei</th></tr>{rows}</table>")
    print('picked', len(tracks), {m: sum(1 for t in tracks if t['mood'] == m) for m in MOODS})


if __name__ == '__main__':
    main()
