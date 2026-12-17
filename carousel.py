"""CRELALA Karussell (Instagram + Facebook), 3–4 times a week around 12:00. See .github/workflows/carousel.yml.

python carousel.py --check            -> may we post today? (exit 0 = yes, prints the reason otherwise; needs META_TOKEN)
python carousel.py [--date D] [--theme kuenstler|thema|preis|geschenk]   -> render out/karussell-<date>/

Rules (agreed with the user 02.12.2026):
- other works than the reels: never a work that was ever in a reel, no work twice within 120 days
  (reels.py in turn skips the works of the carousels, file carousel_state.json)
- at most 4 carousels per calendar week, never two days in a row
- skip the day if anything was already posted today on Instagram or the Facebook Page (e.g. mum's campaign reel)
- slide 1 = 7 s video with music from our own pool (Meta's API attaches Instagram music to Reels only), then one photo
  per work, last slide = shop card. 1080x1350 (4:5). Text above/below the work, never on it. Max 5 hashtags.
"""
import argparse, datetime as dt, json, os, random, re, sys

import common as C
import reels as R

CW, CH = 1080, 1350
STATE = 'carousel_state.json'
THEMES = ('kuenstler', 'thema', 'preis')
MAX_PER_WEEK = 4
N_WORKS = 5

HEADS = {                           # each at most once per 30 days, like the opening lines of the reels
    'kuenstler': ['Kunst von\n{artist}', 'Fünf Werke von\n{artist}', 'Im Überblick:\n{artist}', 'Neu entdecken:\n{artist}',
                  'Ausgewählte Werke:\n{artist}', 'Werke von\n{artist}', 'Im Mittelpunkt:\n{artist}', 'Einblick:\n{artist}', 'Zu entdecken:\n{artist}', 'Auf einen Blick:\n{artist}'],
    'preis': ['Originale\nbis {limit} €', 'Echte Kunst\nbis {limit} €', 'Kunst für\nden Einstieg', 'Ihr erstes\nOriginal',
              'Kleine Preise,\nechte Originale', 'Fünf Originale\nbis {limit} €', 'Kunst muss nicht\nteuer sein', 'Originale für\njedes Zuhause', 'Echte Originale,\nfaire Preise'],
    'geschenk': ['Geschenkideen\nbis {limit} €', 'Kunst\nunterm Baum', 'Schenken Sie\nein Original', 'Geschenke mit\nCharakter'],
}

# themes across artists: (regex on type/material/name, headline for slide 1, caption search words, hashtag)
GROUPS = [
    (r'skulptur|bronze|plastik', 'Skulpturen\nmit Charakter', 'Skulpturen kaufen'),
    (r'abstrakt', 'Abstrakte Kunst\nfür Ihre Wand', 'Abstrakte Bilder kaufen'),
    (r'landschaft|natur|himmel|wasser', 'Landschaften\n& Natur', 'Landschaftsbilder kaufen'),
    (r'blume|flora|pflanze|florales', 'Blumen\n& Florales', 'Blumenbilder kaufen'),
    (r'gesicht|portr|figur', 'Menschen\n& Gesichter', 'Porträts und Figuren kaufen'),
    (r'pop|street ?art|graffiti|urban', 'Pop-Art &\nStreet-Art', 'Pop-Art kaufen'),
    (r'fotograf|fotoprint', 'Fotokunst', 'Fotokunst kaufen'),
    (r'tier', 'Tiere\nin der Kunst', 'Tierbilder kaufen'),
    (r'afrikan', 'Afrikanische\nKunst', 'Afrikanische Kunst kaufen'),
]


def load_state():
    return json.load(open(STATE, encoding='utf-8')) if os.path.exists(STATE) else {'history': []}


def berlin_now():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo('Europe/Berlin'))
    except Exception:
        return dt.datetime.now()


# ---------------------------------------------------------------- may we post today?
def week_rule(day, state):
    """None if the calendar rules allow a carousel today, else the reason."""
    done = [dt.date.fromisoformat(h['date']) for h in state['history'] if h.get('ig') or h.get('fb')]
    if day in done:
        return 'heute schon ein Karussell gepostet'
    if day - dt.timedelta(days=1) in done:
        return 'gestern war schon ein Karussell (nie zwei Tage hintereinander)'
    week = [d for d in done if d.isocalendar()[:2] == day.isocalendar()[:2]]
    if len(week) >= MAX_PER_WEEK:
        return f'diese Woche schon {len(week)} Karussells'
    return None


def posted_today(token, ig, page, day):
    """List of 'Instagram 10:02' style hits for posts made today (Berlin) on IG or the FB Page."""
    from post_meta import call, page_token
    hits = []
    start = dt.datetime.combine(day, dt.time(0, 0), tzinfo=berlin_now().tzinfo)
    def today(ts):                                   # Meta: 2026-12-02T09:02:11+0000
        t = dt.datetime.strptime(ts, '%Y-%m-%dT%H:%M:%S%z')
        return t >= start, t.astimezone(start.tzinfo).strftime('%H:%M')
    for m in call('GET', f'{R_API}/{ig}/media', dict(fields='id,timestamp,media_product_type', limit=10, access_token=token)).get('data', []):
        ok, hm = today(m['timestamp'])
        if ok:
            hits.append(f"Instagram {m.get('media_product_type', '')} {hm}")
    ptoken = page_token(token, page)
    for p in call('GET', f'{R_API}/{page}/posts', dict(fields='id,created_time', limit=10, access_token=ptoken)).get('data', []):
        ok, hm = today(p['created_time'])
        if ok:
            hits.append(f'Facebook {hm}')
    return hits


R_API = 'https://graph.facebook.com/v23.0'


def check(day):
    reason = week_rule(day, load_state())
    if reason:
        return reason
    token = os.environ.get('META_TOKEN')
    if not token:
        return None                                      # preview without token: calendar rules only
    from post_meta import discover
    ig, page = os.environ.get('IG_USER_ID'), os.environ.get('FB_PAGE_ID')
    if not (ig and page):
        ig, page = discover(token)
    hits = posted_today(token, ig, page, day)
    return f"heute wurde schon gepostet ({', '.join(hits)})" if hits else None


# ---------------------------------------------------------------- choose works
def big_enough(w):
    if R.quality(w, False):
        return False
    iw, ih = R.probe_size(R.img(w['main']))
    return min(iw, ih) >= 800


def choose(works, theme, day, rnd, strict=True):
    reels_state = json.load(open('state.json', encoding='utf-8')) if os.path.exists('state.json') else {'history': []}
    waiting, _ = C.not_yet_welcomed(reels_state)
    works = [w for w in works if w['artist'] not in waiting]        # new artists first get their welcome reel
    heads = C.fresh(HEADS.get(theme, []), day, strict)
    if theme in HEADS and not heads:
        return None
    raw = rnd.choice(heads) if heads else ''
    st = load_state()
    used = {i for h in reels_state['history'] for i in h['ids']}
    cut = (day - dt.timedelta(days=120)).isoformat()
    used |= {i for h in st['history'] if h['date'] >= cut for i in h['ids']}
    avoid_art = {h['artist'] for h in reels_state['history'][-2:]} | {h.get('artist') for h in st['history'][-2:]}
    ok = [w for w in works if w['id'] not in used]
    if theme == 'kuenstler':
        by = {}
        for w in ok:
            if w['artist'] not in avoid_art:
                by.setdefault(w['artist'], []).append(w)
        arts = [a for a, v in by.items() if len(v) >= N_WORKS]
        rnd.shuffle(arts)
        for a in arts[:8]:
            c = by[a][:]
            rnd.shuffle(c)
            good = [w for w in c[:10] if big_enough(w)]
            if len(good) >= N_WORKS:
                return good[:N_WORKS], dict(raw=raw, head=raw.format(artist=a), search=f'Werke von {a} · Kunst online kaufen bei CRELALA', artist=a)
        return None
    if theme in ('preis', 'geschenk'):
        limit = 400 if theme == 'geschenk' else 300
        c = [w for w in ok if float(w['price'].split()[0]) <= limit and not R.is_print(w)]
        head = raw.format(limit=limit)
        search = (f'Kunst verschenken: Originale bis {limit} €' if theme == 'geschenk' else f'Originale Kunst bis {limit} € kaufen')
    else:
        ok_heads = C.fresh([g[1] for g in GROUPS], day, strict)
        groups = [g for g in GROUPS if g[1] in ok_heads]
        rnd.shuffle(groups)
        c, head, search = [], '', ''
        for rx, h, s in groups:
            c = [w for w in ok if re.search(rx, (w['type'] + ' ' + w['material'] + ' ' + w['name']).lower())]
            if len({w['artist'] for w in c}) >= 3 and len(c) >= N_WORKS + 3:
                raw = head = h
                search = f'{s} · Originale bei CRELALA'
                break
        else:
            return None
    rnd.shuffle(c)
    pick, per = [], {}
    for w in c[:40]:
        if per.get(w['artist'], 0) < 2 and big_enough(w):
            pick.append(w)
            per[w['artist']] = per.get(w['artist'], 0) + 1
        if len(pick) == N_WORKS:
            if theme == 'thema' and any(R.is_print(x) for x in pick):    # prints/photos are no 'Originale'
                search = search.replace('Originale bei CRELALA', 'Kunst online kaufen bei CRELALA')
            return pick, dict(raw=raw, head=head, search=search, artist='')
    return None


# ---------------------------------------------------------------- render
def text_filter(name, i, t):
    """Static drawtext lines (same look as the reels, without the pop animation)."""
    return R.drawtexts(name, i, dict(t, pop=0), 0.0)


def still(name, w, box, yc, texts, dark=0.25):
    """1080x1350 JPEG: blurred work as background, the work itself fitted in the box with shadow, texts above/below."""
    src, K = R.img(w['main']), 2
    bw, bh = box
    fc = (f"[0]split[a][b];[a]scale={CW // 6}:{CH // 6}:force_original_aspect_ratio=increase,crop={CW // 6}:{CH // 6},gblur=sigma=9,"
          f"scale={CW * K}:{CH * K},eq=brightness={-dark}:saturation=1.1[bg];"
          f"[b]scale={bw * K}:{bh * K}:force_original_aspect_ratio=decrease,format=rgba,split[f1][f2];"
          f"[f2]colorchannelmixer=rr=0:gg=0:bb=0:aa=0.55,pad=iw+160:ih+160:80:80:color=black@0,gblur=sigma=28[sh];"
          f"[bg][sh]overlay=(W-w)/2:{yc * K}-h/2+24[t];[t][f1]overlay=(W-w)/2:{yc * K}-h/2,scale={CW}:{CH}:flags=lanczos")
    base = f'work/{name}_base.png'
    R.ff(['-i', src, '-filter_complex', fc, '-frames:v', '1', base])
    out = f'work/{name}.jpg'
    vf = ','.join(text_filter(name, i, t) for i, t in enumerate(texts)) or 'null'
    R.ff(['-i', base, '-vf', vf, '-q:v', '2', '-frames:v', '1', out])
    return out


def work_slide(name, w):
    t = [dict(text=f"„{w['name']}“", font=R.PF_I, size=58 if len(w['name']) < 24 else 44, y=1010),
         dict(text=w['artist'], font=R.LATO, size=40, y=1086),
         dict(text=f"{w['material']}  ·  {w['size']}", font=R.LATO, size=30, y=1146, color='white@0.85', maxw=1000),
         dict(text=R.euro(w['price']), font=R.LATO_B, size=50, y=1200)]
    return still(name, w, (960, 880), 500, t)


def cover_video(name, w, head, track, rnd, seconds=7.0):
    """Slide 1: the first work with the headline above, slow zoom, music."""
    t = [dict(text='CRELALA KUNST', font=R.LATO_B, size=30, y=52, color='white@0.85'),
         dict(text=head, font=R.PF_B, size=74, y=112, lh=1.12, maxw=980),
         dict(text=f"„{w['name']}“", font=R.PF_I, size=46 if len(w['name']) < 26 else 36, y=1088),
         dict(text=f"{w['artist']}  ·  {w['size']}  ·  {R.euro(w['price'])}", font=R.LATO, size=32, y=1148, maxw=1000),
         dict(text='Wischen für mehr  »', font=R.LATO_B, size=34, y=1240, box=True, boxcolor=f'{R.RED}@0.95')]
    img = still(name, w, (860, 740), 670, t, dark=0.35)
    audio = f'work/{name}.m4a'
    R.music_cut(track, seconds, audio, rnd)
    n = int(seconds * R.FPS)
    out = f'work/{name}.mp4'
    R.ff(['-loop', '1', '-i', img, '-i', audio, '-filter_complex',
          f"[0]scale={CW * 2}:{CH * 2},zoompan=z='1+0.035*on/{n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n}:s={CW}x{CH}:fps={R.FPS},format=yuv420p[v]",
          '-map', '[v]', '-map', '1:a', '-t', f'{seconds:.2f}', '-c:v', 'libx264', '-preset', 'medium', '-crf', '18',
          '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', out])
    return out, img


def end_slide(name, w):
    t = [dict(text='CRELALA KUNST', font=R.LATO_B, size=34, y=300, color='white@0.85'),
         dict(text='Alle Werke, Maße\nund Preise', font=R.PF_B, size=72, y=420, lh=1.15),
         dict(text='crelala.de  ·  Link in Bio', font=R.LATO_B, size=44, y=700, box=True, boxcolor=f'{R.RED}@0.95'),
         dict(text='Versandkostenfrei in Deutschland', font=R.LATO, size=36, y=830, color='white@0.9'),
         dict(text=f'Täglich neue Kunst: {R.IG_HANDLE}', font=R.LATO, size=34, y=900, color='white@0.8')]
    src, K = R.img(w['main']), 1
    fc = (f"[0]scale={CW // 6}:{CH // 6}:force_original_aspect_ratio=increase,crop={CW // 6}:{CH // 6},gblur=sigma=12,"
          f"scale={CW}:{CH},eq=brightness=-0.55:saturation=1.1")
    base = f'work/{name}_base.png'
    R.ff(['-i', src, '-vf', fc, '-frames:v', '1', base])
    out = f'work/{name}.jpg'
    R.ff(['-i', base, '-vf', ','.join(text_filter(name, i, x) for i, x in enumerate(t)), '-q:v', '2', '-frames:v', '1', out])
    return out


def pick_track(reels_state, rnd, day):
    """A track different from the recent reels (and from today's reel)."""
    tracks = [t for t in json.load(open('music/tracks.json', encoding='utf-8')) if t.get('enabled', True)]
    recent = {h.get('track') for h in reels_state['history'][-14:]} | {h.get('track') for h in load_state()['history'][-6:]}
    moods = ['weihnachten', 'elegant', 'modern'] if day.month == 12 and day.day <= 24 else ['elegant', 'modern', 'ruhig']
    pool = [t for t in tracks if t['file'] not in recent and t['mood'] in moods] or [t for t in tracks if t['file'] not in recent] or tracks
    return rnd.choice(pool)


def captions(ws, info, day):
    lines = [info['search'], '']
    for i, w in enumerate(ws):
        who = '' if info['artist'] else f" von {w['artist']}"
        lines.append(f"{i + 1}️⃣ „{w['name']}“{who} · {w['size']} · {R.euro(w['price'])}")
    lines += ['', '👉 Wischen Sie durch alle Werke.']
    tags = ' '.join(R.hashtags(ws, day))
    ig = '\n'.join(lines + ['', '🛒 Zu den Werken: Link in Bio → crelala.de', R.FOLLOW_IG, '', tags])
    fb = '\n'.join(lines + ['', '🛒 Zu den Werken: https://crelala.de/kunst/', R.FOLLOW_FB, '', tags])
    return ig, fb


def run(date, theme=None):
    day = dt.date.fromisoformat(date)
    rnd = random.Random('karussell-' + date)
    reels_state = json.load(open('state.json', encoding='utf-8')) if os.path.exists('state.json') else {'history': []}
    st = load_state()
    order = list(THEMES)
    rnd.shuffle(order)
    if st['history']:                                   # not the same theme as last time
        order.sort(key=lambda t: t == st['history'][-1].get('theme'))
    if day.month == 12 and day.day <= 22:
        order.insert(1, 'geschenk')
    order = ([theme] if theme else []) + order
    works = R.load_feed()
    for th, strict in [(t, s) for s in (True, False) for t in order]:
        got = choose(works, th, day, rnd, strict)
        if got:
            ws, info = got
            theme = th
            break
    else:
        raise SystemExit('Kein passendes Karussell gefunden: ' + '; '.join(f"{w['name']}: {r}" for w, r in R.REJECTED[:10]))
    out_dir = f'out/karussell-{date}'
    os.makedirs(out_dir, exist_ok=True)
    track = pick_track(reels_state, rnd, day)
    tag = f'k{date}'
    video, cover = cover_video(f'{tag}_s0', ws[0], info['head'], track, rnd)
    slides = [work_slide(f'{tag}_s{i + 1}', w) for i, w in enumerate(ws[1:])]     # work 1 is on the cover video
    slides.append(end_slide(f'{tag}_end', ws[1]))
    files = []
    os.replace(video, f'{out_dir}/01.mp4')
    files.append('01.mp4')
    for i, s in enumerate(slides):
        fn = f'{i + 2:02d}.jpg'
        os.replace(s, f'{out_dir}/{fn}')
        files.append(fn)
    os.replace(cover, f'{out_dir}/00_vorschau.jpg')
    ig, fb = captions(ws, info, day)
    open(f'{out_dir}/caption_instagram.txt', 'w', encoding='utf-8').write(ig)
    open(f'{out_dir}/caption_facebook.txt', 'w', encoding='utf-8').write(fb)
    meta = dict(date=date, theme=theme, head=info['head'], track=track['file'],
                track_title=f"{track['title']} – {track['artist']} (Mixkit)", files=files,
                works=[{k: w[k] for k in ('id', 'name', 'artist', 'price', 'link')} for w in ws])
    json.dump(meta, open(f'{out_dir}/meta.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    st['history'].append(dict(date=date, theme=theme, ids=[w['id'] for w in ws], artist=info['artist'] or None, head=info['raw'], track=track['file']))
    json.dump(st, open(STATE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write(f'dir={out_dir}\nname={os.path.basename(out_dir)}\n')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(f"## Karussell {date}: {theme}\n\n- " + '\n- '.join(f"[{w['name']} ({w['artist']})]({w['link']})" for w in ws)
                    + f"\n- Musik (Seite 1): {meta['track_title']}\n\n### Text Instagram\n\n```\n{ig}\n```\n")
    print(f"{date} {theme:9} {track['file']:22} " + ' | '.join(f"{w['name']} ({w['artist']})" for w in ws))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', default=berlin_now().date().isoformat())
    ap.add_argument('--theme', choices=['', 'kuenstler', 'thema', 'preis', 'geschenk'], default='')
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    if a.check:
        why = check(dt.date.fromisoformat(a.date))
        print(why or 'ok')
        sys.exit(1 if why else 0)
    run(a.date, a.theme or None)
