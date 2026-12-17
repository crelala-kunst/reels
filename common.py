"""Shared rules for reels.py and carousel.py: every phrase at most once per 30 days, new artists, Instagram collab names."""
import datetime as dt, json, os, re, urllib.request

PHRASE_DAYS = 30                  # mum, 17.12.2026: every opening line at most once a month (reels + carousels together)
ARTISTS = 'https://crelala.de/wp-json/wp/v2/crelala_artist?per_page=100&orderby=date&order=desc&_fields=id,date,title'
NEW_FROM = '2026-11-01'           # profiles older than this came with the website move, they are not "new"
WELCOME_AFTER = 7                 # days between the artist's profile going online and the welcome reel
WELCOME_GAP = 3                   # days between two welcome reels
MAX_COLLABS = 3                   # Instagram API limit per post
NOTES = 'hinweise.txt'            # problems the user should hear about; report_notes() turns them into a GitHub mail


def load(path, default):
    return json.load(open(path, encoding='utf-8')) if os.path.exists(path) else default


def note(msg):
    """Non-fatal problem: the post goes out anyway, the user gets told."""
    print(f'::warning::{msg}')
    with open(NOTES, 'a', encoding='utf-8') as f:
        f.write(f'- {msg}\n')


def report_notes():
    """Very last step, after everything is posted and remembered: a red run makes GitHub send a mail.
    The workflow still saves the state (it checks for the stored Instagram id, not for a green run)."""
    if not os.path.exists(NOTES):
        return
    text = open(NOTES, encoding='utf-8').read()
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(f'\n### Gepostet, aber mit Hinweisen\n\n{text}\n')
    print(text)
    raise SystemExit('GEPOSTET. Dieser Lauf ist nur rot, damit GitHub wegen der Hinweise oben eine Mail schickt.')


# ---------------------------------------------------------------- phrases
def last_used(day):
    """{phrase: date it was last used} from both histories (phrases with placeholders, e.g. 'Kunst von\\n{artist}')."""
    out = {}
    for path, key in (('state.json', 'hook'), ('carousel_state.json', 'head')):
        for h in load(path, {'history': []})['history']:
            if h.get(key) and h['date'] <= day.isoformat():
                out[h[key]] = max(out.get(h[key], ''), h['date'])
    return out


def fresh(phrases, day, strict=True):
    """Phrases not used within the last 30 days. Not strict: if there is none, the one unused for longest."""
    last, cut = last_used(day), (day - dt.timedelta(days=PHRASE_DAYS)).isoformat()
    ok = [p for p in phrases if last.get(p, '') <= cut]
    return ok if ok or strict or not phrases else [min(phrases, key=lambda p: last[p])]


# ---------------------------------------------------------------- new artists
def new_artists():
    """{name: date the profile went online} for artists added after the website move."""
    from html import unescape
    req = urllib.request.Request(ARTISTS, headers={'User-Agent': 'Mozilla/5.0 (crelala-reels)'})
    with urllib.request.urlopen(req, timeout=60) as r:
        return {unescape(a['title']['rendered']).strip(): a['date'][:10] for a in json.load(r) if a['date'] >= NEW_FROM}


def not_yet_welcomed(state):
    """-> (names that must not show up in any normal post yet, {new name: profile date})."""
    welcomed, hold = state.get('welcomed', {}), set(state.get('welcome_hold', []))
    try:
        new = {a: d for a, d in new_artists().items() if a not in welcomed}
    except Exception as e:                                 # shop API down: no welcome today, the daily post still works
        print(f'::warning::Künstlerliste nicht abrufbar ({type(e).__name__}), heute keine Begrüßung')
        new = {}
    # added by hand: new artists whose profile still carries the date of the website move
    new.update({a: d for a, d in state.get('welcome_extra', {}).items() if a not in welcomed})
    return set(new) | hold, {a: d for a, d in new.items() if a not in hold}


def welcome_due(new, state, day):
    """New artists whose profile is online for a week, oldest first; none if another welcome was just posted."""
    last = max(state.get('welcomed', {}).values(), default='')
    if last and (day - dt.date.fromisoformat(last)).days < WELCOME_GAP:
        return []
    return sorted((a for a, d in new.items() if (day - dt.date.fromisoformat(d)).days >= WELCOME_AFTER), key=new.get)


# ---------------------------------------------------------------- collab names
def norm(name):
    s = name.casefold()
    for a, b in (('ä', 'ae'), ('ö', 'oe'), ('ü', 'ue'), ('ß', 'ss')):
        s = s.replace(a, b)
    return re.sub(r'[^a-z]', '', s)


def collab_names(artists):
    """One list of Instagram names (first choice, second choice) per artist that has an entry in collab.json."""
    try:
        table = {norm(k): v for k, v in load('collab.json', {}).items() if not k.startswith('_')}
    except ValueError as e:
        note(f'collab.json ist kaputt, poste ohne Collab: {e}')
        return []
    return [(a, table[norm(a)]) for a in dict.fromkeys(artists) if table.get(norm(a))]
