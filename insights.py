"""Learning loop: fetch Instagram results of our recent Reels and turn them into weights for reels.py.

python insights.py            (env META_TOKEN, optional IG_USER_ID / FB_PAGE_ID)

1. Lists the account's recent Reels and matches each to its state.json history entry
   (by stored media id, else by posting date).
2. Fetches views, reach, average watch time, shares, saves, likes, comments (needs token permission
   instagram_manage_insights) and stores them in state['stats'].
3. Scores every post that is at least 2 days old relative to the median post and averages the scores per
   template, track, mood and hook (with shrinkage towards 1, so 1-2 lucky posts don't decide everything).
   -> state['learn'] (used by reels.py) and state['track_scores'] (used by pick_track).
Never fails the workflow: problems are printed as warnings.
"""
import datetime as dt, json, os, statistics
from zoneinfo import ZoneInfo

from post_meta import API, MetaError, call, discover, warn

METRICS = ['views', 'reach', 'saved', 'shares', 'likes', 'comments', 'total_interactions', 'ig_reels_avg_watch_time']
MIN_AGE, MAX_AGE = 2, 60        # days: learn only from settled posts, ignore very old ones
PRIOR = 3                       # shrinkage: a feature needs several posts to move far from 1
try:
    BERLIN = ZoneInfo('Europe/Berlin')
except Exception:                                  # Windows without tzdata (local tests)
    BERLIN = dt.timezone(dt.timedelta(hours=1))


SLOTS = ['18:00', '18:30', '19:00', '19:30', '20:00']     # same as reels.py


def day_group(day):
    return 'mo-do' if day.weekday() <= 3 else 'fr' if day.weekday() == 4 else 'sa-so'


def time_slot(t):
    """Nearest posting slot if the reel went out within 14 min of it (processing takes a few minutes), else None."""
    mins = t.hour * 60 + t.minute
    best = min(SLOTS, key=lambda s: abs(int(s[:2]) * 60 + int(s[3:]) - mins))
    return best if abs(int(best[:2]) * 60 + int(best[3:]) - mins) <= 14 else None


def value(item):
    v = (item.get('values') or [{}])[0].get('value')
    return v if v is not None else (item.get('total_value') or {}).get('value')


def media_insights(token, mid):
    try:
        data = call('GET', f'{API}/{mid}/insights', dict(metric=','.join(METRICS), access_token=token)).get('data', [])
        return {d['name']: value(d) for d in data}
    except MetaError as e:
        if 'permission' in str(e).lower() or '(#10)' in str(e) or 'OAuth' in str(e):
            raise
        out = {}                                   # one metric unknown in this API version -> ask one by one
        for m in METRICS:
            try:
                d = call('GET', f'{API}/{mid}/insights', dict(metric=m, access_token=token)).get('data', [])
                out[m] = value(d[0]) if d else None
            except MetaError:
                out[m] = None
        return out


def score(s):
    views = s.get('views') or s.get('reach') or 0
    secs = s.get('seconds') or 15
    watch = (s.get('ig_reels_avg_watch_time') or 0) / 1000 / secs if s.get('ig_reels_avg_watch_time') else 0.5
    return (views * (0.5 + min(watch, 1.5)) + 30 * (s.get('shares') or 0) + 20 * (s.get('saved') or 0)
            + 10 * (s.get('comments') or 0) + 3 * (s.get('likes') or 0))


def learn(stats, today):
    posts = [s for s in stats.values() if (today - dt.date.fromisoformat(s['date'])).days >= MIN_AGE]
    if not posts:
        return {}
    raw = [score(s) for s in posts]
    med = statistics.median(raw) or 1
    rel = [min(4.0, max(0.25, r / med)) for r in raw]
    out = {'posts': len(posts), 'updated': today.isoformat()}
    for kind in ('template', 'track', 'mood', 'hook', 'slot', 'slot_group'):
        groups = {}
        for s, r in zip(posts, rel):
            if s.get(kind):
                groups.setdefault(s[kind], []).append(r)
        out[kind] = {k: round((sum(v) + PRIOR) / (len(v) + PRIOR), 3) for k, v in groups.items()}
    return out


def main():
    token = os.environ.get('META_TOKEN')
    if not token:
        warn('META_TOKEN fehlt – keine Instagram-Zahlen')
        return
    state = json.load(open('state.json', encoding='utf-8'))
    today = dt.datetime.now(BERLIN).date()
    ig = os.environ.get('IG_USER_ID') or discover(token)[0]
    media = call('GET', f'{API}/{ig}/media', dict(fields='id,timestamp,media_product_type,permalink', limit=70,
                                                 access_token=token)).get('data', [])
    by_ig = {h['ig']: h for h in state['history'] if h.get('ig')}
    stats = {}                     # fetched fresh every day, never saved: the repo is public
    used = {id(h) for h in by_ig.values()}
    for m in media:
        if m.get('media_product_type') != 'REELS':
            continue
        posted_at = dt.datetime.strptime(m['timestamp'], '%Y-%m-%dT%H:%M:%S%z').astimezone(BERLIN)
        posted = posted_at.date()
        if (today - posted).days > MAX_AGE:
            continue
        h = by_ig.get(m['id'])
        if not h:                                  # older posts without stored id: same date, not yet matched
            h = next((x for x in reversed(state['history']) if x['date'] == posted.isoformat() and id(x) not in used
                      and not x.get('ig')), None)
            if not h:
                continue                           # not one of ours (posted by hand)
            used.add(id(h))
        s = dict(date=posted.isoformat(), **{k: h.get(k) for k in ('template', 'track', 'mood', 'hook', 'seconds')})
        slot = time_slot(posted_at)                # real publishing time from Instagram (late/manual posts count right)
        if slot:
            s.update(slot=slot, slot_group=f'{day_group(posted)} {slot}')
        s.update(media_insights(token, m['id']))
        stats[m['id']] = s
    state.pop('stats', None)
    state['learn'] = learn(stats, today)           # only relative weights (e.g. groesse 1.3) are stored
    if state['learn'].get('track'):
        state['track_scores'] = state['learn']['track']
    json.dump(state, open('state.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    # public repo: logs are public, so no view/like numbers here, only how many posts were evaluated
    print(f"Instagram-Zahlen: {len(stats)} Reels geholt, {state['learn'].get('posts', 0)} davon zum Lernen alt genug.")

if __name__ == '__main__':
    try:
        main()
    except MetaError as e:
        hint = (' → Beim neuen Token das Recht „instagram_manage_insights“ anhaken.'
                if 'permission' in str(e).lower() or '(#10)' in str(e) else '')
        warn(f'Instagram-Zahlen nicht abrufbar: {str(e)[:300]}{hint}')
