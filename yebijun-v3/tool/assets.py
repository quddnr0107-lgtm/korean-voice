"""Download the lecture-assets files a storyboard uses (public repository, pinned commit)."""
import json, os, sys, urllib.request
story, out = sys.argv[1:3]; j = json.load(open(story)); ref = j['asset_ref']
for _, _, st in j['scenes']:
    p = st.get('photo')
    if not p: continue
    dst = os.path.join(out, p)
    if os.path.exists(dst): continue
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    url = f'https://raw.githubusercontent.com/quddnr0107-lgtm/lecture-assets/{ref}/' + urllib.request.quote(p)
    urllib.request.urlretrieve(url, dst); print('asset', p)
