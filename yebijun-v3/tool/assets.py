"""Fetch the pictures a storyboard uses: lecture-assets (public, pinned commit) or yebijun-v3/photos/ in this repo."""
import json, os, shutil, sys, urllib.request
story, out = sys.argv[1:3]; j = json.load(open(story)); ref = j['asset_ref']
here = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'photos')
for sc in j['scenes']:
    p = sc[-1].get('photo')
    if not p: continue
    dst = os.path.join(out, p)
    if os.path.exists(dst): continue
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if p.startswith('v3/'):
        shutil.copy(os.path.join(here, p[3:]), dst); print('local', p); continue
    url = f'https://raw.githubusercontent.com/quddnr0107-lgtm/lecture-assets/{ref}/' + urllib.request.quote(p)
    urllib.request.urlretrieve(url, dst); print('asset', p)
