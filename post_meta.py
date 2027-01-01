"""Publish today's reel to Instagram (Reel + Story) and the Facebook Page (Reel + Story) via the Meta Graph API.

python post_meta.py out/<date>-<template>

Env: META_TOKEN (system-user token, never expires); optional IG_USER_ID, FB_PAGE_ID (else found from the token),
     IG_LOCATION_ID (Facebook place/page id to tag as location; else the Page itself if it has an address).
Uses resumable upload (file bytes go straight to Meta, no public URL needed).
The Reels are the must; Stories and the location tag are extras: if Meta refuses them, the run still succeeds.
"""
import datetime as dt, json, os, sys, time, urllib.error, urllib.parse, urllib.request

import common as C

API = 'https://graph.facebook.com/v23.0'
RUP = 'https://rupload.facebook.com'


class MetaError(Exception):
    pass


def call(method, url, params=None, data=None, headers=None):
    body = data if data is not None else (urllib.parse.urlencode(params).encode() if params and method == 'POST' else None)
    if params and method == 'GET':
        url += '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read().decode() or '{}')
    except urllib.error.HTTPError as e:
        raise MetaError(f'Meta-Fehler {e.code} bei {url.split("?")[0]}: {e.read().decode()[:800]}')


def warn(msg):
    print(f'::warning::{msg}')


UPLOAD_PAUSES = (30, 60, 120)                             # Meta's upload server fails now and then, the same file works later


def ig_upload(token, ig, video, params):
    """Create a resumable IG container and upload the bytes -> container id. A failed upload is repeated with a fresh
    container; an error while creating the container (wrong collab, wrong place) is raised at once."""
    data = open(video, 'rb').read()
    for pause in (*UPLOAD_PAUSES, None):
        c = call('POST', f'{API}/{ig}/media', dict(upload_type='resumable', access_token=token, **params))
        cid = c['id']
        try:
            call('POST', c.get('uri') or f'{RUP}/ig-api-upload/v23.0/{cid}', data=data,
                 headers={'Authorization': f'OAuth {token}', 'offset': '0', 'file_size': str(len(data))})
            return cid
        except (MetaError, OSError) as e:                 # OSError: connection lost or timeout
            if pause is None:
                raise
            print(f'Upload zu Instagram fehlgeschlagen, neuer Versuch in {pause} s. {str(e)[:300]}', flush=True)
            time.sleep(pause)


def ig_container(token, ig, video, params):
    """Upload the video and wait until Instagram has processed it -> container id."""
    cid = ig_upload(token, ig, video, params)
    for _ in range(60):                                   # up to 10 min processing
        st = call('GET', f'{API}/{cid}', dict(fields='status_code,status', access_token=token))
        if st.get('status_code') == 'FINISHED':
            return cid
        if st.get('status_code') in ('ERROR', 'EXPIRED'):
            raise MetaError(f'Instagram konnte das Video nicht verarbeiten: {st}')
        time.sleep(10)
    raise MetaError('Instagram: Verarbeitung dauert zu lange')


# ---------------------------------------------------------------- collab partners: an extra, must never stop a post
def pick_collabs(token, ig, artists):
    """Instagram names Meta accepts for these artists. Each name is tried on its own in an empty container that is never
    published, so one wrong name doesn't cost the other artists their invitation."""
    ok = []
    try:
        for artist, names in C.collab_names(artists):
            if len(ok) >= C.MAX_COLLABS:
                break
            errors = []
            for name in names:
                try:
                    call('POST', f'{API}/{ig}/media', dict(media_type='REELS', upload_type='resumable',
                                                          collaborators=json.dumps([name]), access_token=token))
                    ok.append(name)
                    break
                except Exception as e:
                    errors.append(f'@{name}: {str(e)[:300]}')
            else:
                C.note(f'Collab mit {artist} geht nicht, Post kommt ohne. {" | ".join(errors)}')
    except Exception as e:
        C.note(f'Collab-Prüfung fehlgeschlagen, Post kommt trotzdem: {str(e)[:300]}')
    return ok


def find_posted(token, ig, caption, since):
    """Did a publish call that reported an error go through after all? -> media id or None."""
    time.sleep(20)
    for m in call('GET', f'{API}/{ig}/media', dict(fields='id,caption,timestamp', limit=5, access_token=token)).get('data', []):
        t = dt.datetime.strptime(m['timestamp'], '%Y-%m-%dT%H:%M:%S%z').timestamp()
        if t >= since - 60 and (m.get('caption') or '')[:60].strip() == caption[:60].strip():
            return m['id']
    return None


def publish(token, ig, caption, attempts):
    """attempts = [(label, function -> container id)], best first. Goes on to the next one after an error, but never posts twice."""
    for i, (label, build) in enumerate(attempts):
        since = None
        try:
            cid = build()
            since = time.time()
            mid = call('POST', f'{API}/{ig}/media_publish', dict(creation_id=cid, access_token=token))['id']
        except Exception as e:
            mid = find_posted(token, ig, caption, since) if since else None
            if not mid:
                if i == len(attempts) - 1:
                    raise
                C.note(f'Posten {label} hat nicht geklappt, nächster Versuch {attempts[i + 1][0]}. {str(e)[:300]}')
                continue
        try:
            link = call('GET', f'{API}/{mid}', dict(fields='permalink', access_token=token)).get('permalink', '')
        except Exception:
            link = ''                                    # posted is posted: the link is only for the log
        return mid, link


def instagram(token, ig, video, caption, cover_ms, location=None, collabs=()):
    base = dict(media_type='REELS', caption=caption, share_to_feed='true', thumb_offset=str(cover_ms))
    col = dict(collaborators=json.dumps(list(collabs))) if collabs else {}
    loc = dict(location_id=location) if location else {}
    variants = [('mit Collab + Ort', {**col, **loc}), ('mit Collab ohne Ort', col), ('ohne Collab', loc), ('ohne Extras', {})]
    attempts, seen = [], []
    for label, extra in variants:
        if extra not in seen:
            seen.append(extra)
            attempts.append((label, lambda p={**base, **extra}: ig_container(token, ig, video, p)))
    return publish(token, ig, caption, attempts)


def show_collabs(token, mid, collabs):
    """Log whether the invitations are out (the artist still has to accept in the app)."""
    if not collabs:
        return
    try:
        data = call('GET', f'{API}/{mid}/collaborators', dict(access_token=token)).get('data', [])
        print('Collab-Einladungen:', ', '.join(f"@{c.get('username')} ({c.get('invite_status')})" for c in data) or 'von Meta nicht gemeldet')
    except Exception as e:
        print(f'Collab-Status nicht abrufbar: {str(e)[:200]}')


def instagram_story(token, ig, video):
    cid = ig_container(token, ig, video, dict(media_type='STORIES'))
    return call('POST', f'{API}/{ig}/media_publish', dict(creation_id=cid, access_token=token))['id']


def page_token(token, page):
    return call('GET', f'{API}/{page}', dict(fields='access_token', access_token=token))['access_token']


def fb_upload(ptoken, page, edge, video, finish):
    st = call('POST', f'{API}/{page}/{edge}', dict(upload_phase='start', access_token=ptoken))
    vid = st['video_id']
    data = open(video, 'rb').read()
    call('POST', st.get('upload_url') or f'{RUP}/video-upload/v23.0/{vid}', data=data,
         headers={'Authorization': f'OAuth {ptoken}', 'offset': '0', 'file_size': str(len(data))})
    call('POST', f'{API}/{page}/{edge}', dict(upload_phase='finish', video_id=vid, access_token=ptoken, **finish))
    return vid


def facebook(ptoken, page, video, caption):
    return fb_upload(ptoken, page, 'video_reels', video, dict(video_state='PUBLISHED', description=caption))


def facebook_story(ptoken, page, video):
    return fb_upload(ptoken, page, 'video_stories', video, {})


def discover(token):
    """Find the Facebook Page and its linked Instagram business account the token may manage."""
    pages = call('GET', f'{API}/me/accounts', dict(fields='id,name,instagram_business_account{id,username}', access_token=token)).get('data', [])
    for p in pages:
        if p.get('instagram_business_account'):
            print(f"Gefunden: Facebook-Seite „{p['name']}“ ({p['id']}), Instagram @{p['instagram_business_account'].get('username')}")
            return p['instagram_business_account']['id'], p['id']
    names = ', '.join(p.get('name', '?') for p in pages) or 'keine'
    raise MetaError(f'Keine Facebook-Seite mit verbundenem Instagram-Konto für diesen Token gefunden (Seiten: {names}). '
                    'Systemnutzer braucht Zugriff auf Seite UND Instagram-Konto, Instagram muss mit der Seite verbunden sein.')


def find_location(token, page):
    """Location to tag: IG_LOCATION_ID, else the Page itself when it has an address (gallery)."""
    if os.environ.get('IG_LOCATION_ID'):
        return os.environ['IG_LOCATION_ID']
    try:
        loc = call('GET', f'{API}/{page}', dict(fields='location', access_token=token)).get('location') or {}
        return page if loc.get('latitude') or loc.get('street') else None
    except MetaError:
        return None


def remember(meta):
    """Write the Instagram media id into state.json so insights.py can match results to template/track/hook."""
    try:
        state = json.load(open('state.json', encoding='utf-8'))
        for h in reversed(state['history']):
            if h['date'] == meta['date'] and h['ids'] == [w['id'] for w in meta['works']]:
                h['ig'] = meta['posted']['instagram']
                break
        json.dump(state, open('state.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    except (OSError, KeyError, ValueError) as e:
        warn(f'state.json nicht aktualisiert: {e}')


def main(out_dir):
    token, ig, page = os.environ.get('META_TOKEN'), os.environ.get('IG_USER_ID'), os.environ.get('FB_PAGE_ID')
    if not token:
        raise SystemExit('POST_MODE=live, aber das Secret META_TOKEN fehlt (Doc 139, Schritt 5 + 8).')
    if not (ig and page):
        ig, page = discover(token)
    meta = json.load(open(f'{out_dir}/meta.json', encoding='utf-8'))
    video = f'{out_dir}/reel.mp4'
    cover_ms = int(meta.get('cover_at', 3.0) * 1000)
    location = find_location(token, page)
    print('Ort:', location or '–')
    collabs = pick_collabs(token, ig, [w['artist'] for w in meta['works']])
    print('Collab:', ', '.join('@' + c for c in collabs) or '–')
    ig_id, ig_link = instagram(token, ig, video, open(f'{out_dir}/caption_instagram.txt', encoding='utf-8').read(), cover_ms, location, collabs)
    print('Instagram Reel:', ig_id, ig_link)
    meta['posted'] = dict(instagram=ig_id, instagram_link=ig_link)
    remember(meta)                                       # at once: a later retry must never post Instagram twice
    show_collabs(token, ig_id, collabs)
    ptoken = page_token(token, page)
    meta['posted']['facebook'] = facebook(ptoken, page, video, open(f'{out_dir}/caption_facebook.txt', encoding='utf-8').read())
    print('Facebook Reel:', meta['posted']['facebook'])
    for name, fn in (('instagram_story', lambda: instagram_story(token, ig, video)),
                     ('facebook_story', lambda: facebook_story(ptoken, page, video))):
        try:
            meta['posted'][name] = fn()
            print(name, meta['posted'][name])
        except MetaError as e:                           # extras must never break the daily post
            warn(f'{name} nicht gepostet: {str(e)[:300]}')
    json.dump(meta, open(f'{out_dir}/meta.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    C.report_notes()


if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except MetaError as e:
        raise SystemExit(str(e))
