"""Replace only the daily reading page; preserve all source, audio routes and bindings."""
from pathlib import Path
import argparse
import hashlib
import json
import re

ROOT = Path(__file__).parent
BASELINE_SHA = 'f8dcaeb9c34eefbf4f1a8f2856375048246b3d9b93a18c67b94dc1c0bad19e0e'

def sha(data):
    return hashlib.sha256(data).hexdigest()

def build(source_path):
    raw = source_path.read_bytes()
    if sha(raw) != BASELINE_SHA:
        raise ValueError('Worker changed; inspect current deployment before applying this patch')
    original = raw.decode()
    start = original.index('const dayPage=')
    end = original.index('\n', start)
    old_html = json.loads(original[start + len('const dayPage='):end].removesuffix(';'))
    script = old_html.split('<script>', 1)[1].split('</script>', 1)[0]
    # Each manipulation has an exact count so a future source change cannot silently misapply.
    def replace(old, new):
        nonlocal script
        if script.count(old) != 1:
            raise ValueError('Unexpected adapter shape: ' + old[:80])
        script = script.replace(old, new)
    replace("if(isJa)document.querySelector('footer a').href='/ja?full=1';", "if(isJa)el('fullCourseLink').href='/ja?full=1';")
    replace("document.title='차곡차곡 365 · 오늘의 '+language;", "document.title='차곡차곡 365 · '+language+' 한 손 라디오';")
    old_show = re.search(r'^function show\(\)\{.*\}$', script, re.M)
    if not old_show:
        raise ValueError('Existing show function not found')
    helpers = '\n'.join((ROOT / n).read_text() for n in ['english-gloss.js', 'japanese-gloss.js', 'radio-ui.js'])
    replace(old_show.group(), helpers)
    replace('  running = false; token++; clearSpeechTimers();', '  running = false; radioSetPlayback(false); token++; clearSpeechTimers();')
    replace('  refresh(); if (!running) return;', '  refresh(); if (!running) return;\n  radioSetPlayback(false);')
    replace("      el('status').textContent = '김보라 · ' + label", "      radioSetPlayback(true);\n      el('status').textContent = '김보라 · ' + label")
    replace('      const ended = ++token; clearTimeout(watchdog);', '      radioSetPlayback(false);\n      const ended = ++token; clearTimeout(watchdog);')
    replace("window.addEventListener('pagehide', stop);\nshow();", "window.addEventListener('pagehide', stop);\nradioInit();\nshow();")
    shell = (ROOT / 'radio-shell.html').read_text()
    if shell.count('<!-- RADIO_SCRIPT -->') != 1 or '</script' in script.lower():
        raise ValueError('Unsafe or missing script slot')
    html = shell.replace('<!-- RADIO_SCRIPT -->', '<script>\n' + script + '\n</script>')
    candidate = original[:start] + 'const dayPage=' + json.dumps(html, ensure_ascii=False, separators=(',', ':')) + ';' + original[end:]
    (ROOT / 'radio-page.html').write_text(html)
    (ROOT / 'radio-page.js').write_text(script)
    (ROOT / 'candidate-worker.mjs').write_text(candidate)
    report = {
        'schema': 'chagok-radio-build/v1',
        'baseline_worker_sha256': sha(raw),
        'worker_sha256': sha(candidate.encode()),
        'page_sha256': sha(html.encode()),
        'page_bytes': len(html.encode()),
        'worker_bytes': len(candidate.encode()),
        'only_daily_page_changed': candidate[:start] == original[:start] and candidate[candidate.index('\n', start):] == original[end:],
        'audio_version': 'chagok-bora-365-48k-v1-20261129',
    }
    (ROOT / 'radio-build.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source', nargs='?', type=Path, default=ROOT / 'source-worker.mjs')
    build(parser.parse_args().source)
