"""Publish today's reel to Instagram (Reel + Story) and the Facebook Page (Reel + Story) via the Meta Graph API.

python post_meta.py out/<date>-<template>

Env: META_TOKEN (system-user token, never expires); optional IG_USER_ID, FB_PAGE_ID (else found from the token),
     IG_LOCATION_ID (Facebook place/page id to tag as location; else the Page itself if it has an address).
Uses resumable upload (file bytes go straight to Meta, no public URL needed).
The Reels are the must; Stories and the location tag are extras: if Meta refuses them, the run still succeeds.
"""
import json, os, sys, time, urllib.error, urllib.parse, urllib.request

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


def ig_container(token, ig, video, params):
    """Create a resumable IG container, upload the bytes, wait until processed -> container id."""
    c = call('POST', f'{API}/{ig}/media', dict(upload_type='resumable', access_token=token, **params))
    cid = c['id']
    data = open(video, 'rb').read()
    call('POST', c.get('uri') or f'{RUP}/ig-api-upload/v23.0/{cid}', data=data,
         headers={'Authorization': f'OAuth {token}', 'offset': '0', 'file_size': str(len(data))})
    for _ in range(60):                                   # up to 10 min processing
        st = call('GET', f'{API}/{cid}', dict(fields='status_code,status', access_token=token))
        if st.get('status_code') == 'FINISHED':
            return cid
        if st.get('status_code') in ('ERROR', 'EXPIRED'):
            raise MetaError(f'Instagram konnte das Video nicht verarbeiten: {st}')
        time.sleep(10)
    raise MetaError('Instagram: Verarbeitung dauert zu lange')


def instagram(token, ig, video, caption, cover_ms, location=None):
    params = dict(media_type='REELS', caption=caption, share_to_feed='true', thumb_offset=str(cover_ms))
    try:
        cid = ig_container(token, ig, video, dict(params, location_id=location) if location else params)
    except MetaError as e:
        if not location:
            raise
        warn(f'Ort konnte nicht markiert werden, poste ohne Ort ({str(e)[:200]})')
        cid = ig_container(token, ig, video, params)
    pub = call('POST', f'{API}/{ig}/media_publish', dict(creation_id=cid, access_token=token))
    link = call('GET', f"{API}/{pub['id']}", dict(fields='permalink', access_token=token)).get('permalink', '')
    return pub['id'], link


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
    ig_id, ig_link = instagram(token, ig, video, open(f'{out_dir}/caption_instagram.txt', encoding='utf-8').read(), cover_ms, location)
    print('Instagram Reel:', ig_id, ig_link)
    meta['posted'] = dict(instagram=ig_id, instagram_link=ig_link)
    remember(meta)                                       # at once: a later retry must never post Instagram twice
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


if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except MetaError as e:
        raise SystemExit(str(e))
