"""Publish a rendered carousel (out/karussell-<date>/) to Instagram (video + photos, CAROUSEL) and the Facebook Page
(photos as one post; the music video slide is Instagram-only).

python post_carousel.py out/karussell-<date>

Env: META_TOKEN, optional IG_USER_ID / FB_PAGE_ID, GH_TOKEN + GITHUB_REPOSITORY (to host the photos: the Graph API
only takes photo URLs, so the JPEGs are put on the branch 'karussell-medien' of this public repo and read from
raw.githubusercontent.com; they are photos of works that are public on crelala.de anyway).
"""
import base64, json, os, sys, time, urllib.error, urllib.request

import common as C
from post_meta import API, MetaError, call, discover, ig_container, page_token, pick_collabs, publish, show_collabs, warn

BRANCH = 'karussell-medien'


def gh(method, path, body=None):
    req = urllib.request.Request(f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Authorization': f"Bearer {os.environ['GH_TOKEN']}", 'Accept': 'application/vnd.github+json'})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode() or '{}')


def host_photos(out_dir, files):
    """Put the JPEGs on the media branch -> raw URLs."""
    try:
        gh('GET', f'/branches/{BRANCH}')
    except urllib.error.HTTPError:
        sha = gh('GET', '/git/ref/heads/main')['object']['sha']
        gh('POST', '/git/refs', {'ref': f'refs/heads/{BRANCH}', 'sha': sha})
    folder = os.path.basename(out_dir)
    urls = {}
    for fn in files:
        if not fn.endswith('.jpg'):
            continue
        path = f'{folder}/{fn}'
        body = {'message': f'Karussell {folder} {fn}', 'branch': BRANCH,
                'content': base64.b64encode(open(f'{out_dir}/{fn}', 'rb').read()).decode()}
        try:                                               # retry of the same day: overwrite
            body['sha'] = gh('GET', f'/contents/{path}?ref={BRANCH}')['sha']
        except urllib.error.HTTPError:
            pass
        gh('PUT', f'/contents/{path}', body)
        urls[fn] = f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/{BRANCH}/{path}"
    for u in urls.values():                                # Meta must be able to read them
        with urllib.request.urlopen(urllib.request.Request(u, method='HEAD'), timeout=60) as r:
            if r.status != 200:
                raise MetaError(f'Bild nicht erreichbar: {u}')
    return urls


def wait_ready(token, cid):
    for _ in range(60):
        st = call('GET', f'{API}/{cid}', dict(fields='status_code', access_token=token))
        if st.get('status_code') in (None, 'FINISHED'):
            return cid
        if st.get('status_code') in ('ERROR', 'EXPIRED'):
            raise MetaError(f'Instagram konnte ein Element nicht verarbeiten: {st}')
        time.sleep(5)
    raise MetaError('Instagram: Verarbeitung dauert zu lange')


def build(token, ig, out_dir, files, urls, caption, collabs):
    children = []
    for fn in files:
        if fn.endswith('.mp4'):
            children.append(ig_container(token, ig, f'{out_dir}/{fn}', dict(media_type='VIDEO', is_carousel_item='true')))
        else:
            c = call('POST', f'{API}/{ig}/media', dict(image_url=urls[fn], is_carousel_item='true', access_token=token))
            children.append(wait_ready(token, c['id']))
    extra = dict(collaborators=json.dumps(list(collabs))) if collabs else {}
    parent = call('POST', f'{API}/{ig}/media', dict(media_type='CAROUSEL', children=','.join(children), caption=caption,
                                                     access_token=token, **extra))
    return wait_ready(token, parent['id'])


def instagram(token, ig, out_dir, files, urls, caption, collabs=()):
    tries = ([('mit Collab', list(collabs))] if collabs else []) + [('ohne Collab', [])]
    return publish(token, ig, caption, [(label, lambda c=c: build(token, ig, out_dir, files, urls, caption, c)) for label, c in tries])


def facebook(ptoken, page, files, urls, message):
    ids = []
    for fn in files:
        if fn in urls:
            ids.append(call('POST', f'{API}/{page}/photos', dict(url=urls[fn], published='false', access_token=ptoken))['id'])
    params = dict(message=message, access_token=ptoken)
    for i, x in enumerate(ids):
        params[f'attached_media[{i}]'] = json.dumps({'media_fbid': x})
    return call('POST', f'{API}/{page}/feed', params)['id']


def remember(meta, key, value):
    st = json.load(open('carousel_state.json', encoding='utf-8'))
    for h in reversed(st['history']):
        if h['date'] == meta['date']:
            h[key] = value
            break
    json.dump(st, open('carousel_state.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def main(out_dir):
    token, ig, page = os.environ.get('META_TOKEN'), os.environ.get('IG_USER_ID'), os.environ.get('FB_PAGE_ID')
    if not token:
        raise SystemExit('CAROUSEL_MODE=live, aber das Secret META_TOKEN fehlt.')
    if not (ig and page):
        ig, page = discover(token)
    meta = json.load(open(f'{out_dir}/meta.json', encoding='utf-8'))
    st = json.load(open('carousel_state.json', encoding='utf-8'))
    last = next((h for h in reversed(st['history']) if h['date'] == meta['date']), {})
    urls = host_photos(out_dir, meta['files'])
    meta['posted'] = {}
    if not last.get('ig'):                                  # a retry never posts Instagram twice
        collabs = pick_collabs(token, ig, [w['artist'] for w in meta['works']])
        print('Collab:', ', '.join('@' + c for c in collabs) or '–')
        ig_id, link = instagram(token, ig, out_dir, meta['files'], urls,
                                open(f'{out_dir}/caption_instagram.txt', encoding='utf-8').read(), collabs)
        print('Instagram Karussell:', ig_id, link)
        remember(meta, 'ig', ig_id)
        show_collabs(token, ig_id, collabs)
        meta['posted'].update(instagram=ig_id, instagram_link=link)
    if not last.get('fb'):
        try:
            fb_id = facebook(page_token(token, page), page, meta['files'], urls,
                             open(f'{out_dir}/caption_facebook.txt', encoding='utf-8').read())
            print('Facebook Beitrag:', fb_id)
            remember(meta, 'fb', fb_id)
            meta['posted']['facebook'] = fb_id
        except MetaError as e:                              # Instagram is the must, Facebook the extra
            warn(f'Facebook nicht gepostet: {str(e)[:300]}')
    json.dump(meta, open(f'{out_dir}/meta.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    C.report_notes()


if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except MetaError as e:
        raise SystemExit(str(e))
