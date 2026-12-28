"""Download the pinned public model with bounded back-off, then check every digest."""
import sys, time
from pathlib import Path
from huggingface_hub import snapshot_download
import synthesize_park_sojeong as s
p = s.load_profile()['model']; path = Path(sys.argv[1])
for wait in (30, 90, 180, 300, None):
    try: snapshot_download(repo_id=p['repository'], revision=p['revision'], allow_patterns=list(p['files']), local_dir=path, max_workers=2); break
    except Exception as e:
        if wait is None: raise
        print('retry after', wait, type(e).__name__, flush=True); time.sleep(wait)
s.verify_model(path); print('pinned model verified')
