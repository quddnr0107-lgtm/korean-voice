"""Apply the reviewed manuscript and v2 audio contract to the current radio page.

The complete private Worker is never an input to a public CI artifact. CI may
build and test the public daily page independently. A production Worker requires
the exact current private baseline plus a complete verified production index.
"""
from pathlib import Path
import argparse
import hashlib
import json

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BASELINE_SHA = '65f30a588567ecfe8dfc742854c187066b201eda114c513316217276b3f59467'
OLD_PAGE_SHA = '1f546fdf4606c931809d82d23815cd0739f1268645cdeccc66ca33619b55b260'
VERSION = 'chagok-bora-365-48k-v2-20261130'

def sha(data):
    return hashlib.sha256(data).hexdigest()

def replace_once(value, before, after):
    if value.count(before) != 1:
        raise ValueError('Unexpected integration shape: ' + before[:100])
    return value.replace(before, after)

def build_page(old_html, plan):
    if sha(old_html.encode()) != OLD_PAGE_SHA:
        raise ValueError('The public radio page changed; review it before patching')
    script = old_html.split('<script>', 1)[1].split('</script>', 1)[0]
    start = script.index('// Phrase-aligned Korean reading aids.')
    end = script.index('// The reading view follows real audio events;', start)
    script = script[:start] + script[end:]
    helpers = '\n'.join((ROOT / file).read_text() for file in [
        'chagok-radio/english-gloss.js', 'chagok-audit/english-reviewed.js',
        'chagok-audit/japanese-reviewed.js'])
    # All reviewed constants must initialize before the first lesson(day) call.
    script = replace_once(script, 'const isJa=', helpers + '\nconst isJa=')
    script = replace_once(script,
        'function lesson(d){const set=setFor(d);return isJa?{topic:set.topic,lines:japanese(d)}:set}',
        'function lesson(d){return {topic:setFor(d).topic,lines:isJa?reviewedJapanese(d):reviewedEnglish(d)}}\n'
        'function courseMeanings(d){return isJa?reviewedJapaneseMeanings(d):reviewedEnglishMeanings(d)}')
    if script.count('meanings(day)') != 2:
        raise ValueError('Unexpected Korean display consumers')
    script = script.replace('meanings(day)', 'courseMeanings(day)')
    script = replace_once(script, 'isJa ? radioJapaneseChunks(day, step) : radioEnglishChunks(day, step)',
        'isJa ? reviewedJapaneseChunks(day, step) : reviewedEnglishChunks(day, step)')
    script = replace_once(script, "const boraVersion = 'chagok-bora-365-48k-v1-20261129';",
        "const boraVersion = '" + VERSION + "';")
    script = replace_once(script,
        "const boraSentencesSHA = '385462b82b404579341dae968486f288ec87ca29b29461eafb1cb8348a065325';",
        "const boraSentencesSHA = '" + plan['sentences_sha256'] + "';\n"
        "const boraCorpusSHA = '" + plan['corpus_sha256'] + "';")
    script = replace_once(script, "metadata.schema === 'chagok-bora-site-day/v1'", "metadata.schema === 'chagok-bora-site-day/v2'")
    script = replace_once(script,
        '&& metadata.sentences_sha256 === boraSentencesSHA && metadata.language === lang',
        '&& metadata.sentences_sha256 === boraSentencesSHA && metadata.corpus_sha256 === boraCorpusSHA\n'
        '    && metadata.language === lang && metadata.profile === lang && metadata.translation_for === lang')
    script = replace_once(script,
        '&& track?.day === requestedDay && track.language === lang && track.sample_rate === 24000',
        '&& track?.day === requestedDay && track.language === lang && track.profile === lang\n'
        '    && track.translation_for === lang && track.sample_rate === 24000')
    script = replace_once(script,
        "&& cue.language === (position === 1 ? 'ko' : lang) && cue.start_sample === cursor",
        "&& cue.language === (position === 1 ? 'ko' : lang)\n"
        "      && cue.source_slot === (position === 1 ? 'ko_' + lang : lang) && cue.start_sample === cursor")
    if '</script' in script.lower():
        raise ValueError('Unsafe inline source')
    html = old_html.split('<script>', 1)[0] + '<script>' + script + '</script>' + old_html.split('</script>', 1)[1]
    # Keep small Korean reading aids legible on both the page and selected-step backgrounds.
    html = replace_once(html, '--muted:#647992', '--muted:#576d89')
    (HERE / 'reviewed-page.html').write_text(html)
    (HERE / 'reviewed-page.js').write_text(script)
    return html

def validate_index(index, plan):
    if not (index.get('schema') == 'chagok-bora-site-index/v2' and index.get('version') == VERSION
        and index.get('sentences_sha256') == plan['sentences_sha256']
        and index.get('corpus_sha256') == plan['corpus_sha256']
        and index.get('total_day_tracks') == 1460
        and index.get('publication_allowed') is True
        and set(index.get('profiles', {})) == {'en','ja','ko_en','ko_ja'}):
        raise ValueError('Unverified v2 index contract')
    for profile, payload in index['profiles'].items():
        if len(payload['days']) != 365:
            raise ValueError('Incomplete profile: ' + profile)
        count = 12 if profile.startswith('ko_') else 36
        for row in payload['days']:
            if len(row) != 5 or len(row[4]) != count or row[4][-1] + 15600 != row[2]:
                raise ValueError('Incomplete day cues: ' + profile)

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--source', type=Path)
    p.add_argument('--index', type=Path)
    p.add_argument('--plan', type=Path, default=HERE / 'bake-data/bake-plan.json')
    args = p.parse_args()
    plan = json.loads(args.plan.read_text())
    if plan['version'] != VERSION:
        raise ValueError('Wrong plan version')
    private = None
    if args.source:
        raw = args.source.read_bytes()
        if sha(raw) != BASELINE_SHA:
            raise ValueError('Worker changed; review the current live version before applying')
        private = raw.decode()
        start = private.index('const dayPage=')
        end = private.index('\n', start)
        old_html = json.loads(private[start + len('const dayPage='):end].removesuffix(';'))
    else:
        old_html = (ROOT / 'chagok-radio/radio-page.html').read_text()
    html = build_page(old_html, plan)
    report = dict(schema='chagok-reviewed-site-build/v1', version=VERSION,
        page_sha256=sha(html.encode()), page_bytes=len(html.encode()),
        corpus_sha256=plan['corpus_sha256'], sentences_sha256=plan['sentences_sha256'],
        reviewed_input_sha256=plan['reviewed_input_sha256'], legacy_audio_router_preserved=True)
    if args.index:
        if private is None:
            raise ValueError('A production Worker requires the private current baseline')
        index = json.loads(args.index.read_text())
        validate_index(index, plan)
        adapter = (HERE / 'bora-v2-router.mjs').read_text()
        adapter = adapter.replace('__CORPUS_SHA__', plan['corpus_sha256']).replace('__SENTENCES_SHA__', plan['sentences_sha256'])
        adapter = replace_once(adapter, 'const BORA_V2_DAY_INDEX = null;',
            'const BORA_V2_DAY_INDEX = ' + json.dumps(index, ensure_ascii=False, separators=(',', ':')) + ';')
        adapter = adapter[:adapter.index('\nexport {')].rstrip() + '\n'
        candidate = private[:start] + 'const dayPage=' + json.dumps(html, ensure_ascii=False, separators=(',', ':')) + ';' + private[end:]
        candidate = replace_once(candidate, 'const learning={fetch(request,env,ctx){', adapter + '\nconst learning={fetch(request,env,ctx){')
        route = "if(u.pathname.startsWith('/audio/bora/'))return chagokBoraAudio(request,env,ctx);"
        candidate = replace_once(candidate, route,
            'if(u.pathname.startsWith(BORA_V2_PREFIX))return chagokBoraV2Audio(request,env,ctx);' + route)
        # Remove the explicitly permitted additions and prove all other private routes byte-identical.
        restored = candidate.replace(adapter + '\n', '', 1).replace('if(u.pathname.startsWith(BORA_V2_PREFIX))return chagokBoraV2Audio(request,env,ctx);', '', 1)
        at = restored.index('const dayPage='); stop = restored.index('\n', at)
        restored = restored[:at] + private[start:end] + restored[stop:]
        if restored != private:
            raise ValueError('An unrelated private route changed')
        (HERE / 'reviewed-candidate-worker.mjs').write_text(candidate)
        report.update(baseline_worker_sha256=BASELINE_SHA, worker_sha256=sha(candidate.encode()),
            worker_bytes=len(candidate.encode()), unrelated_routes_byte_identical=True,
            index_sha256=sha(args.index.read_bytes()))
    (HERE / 'reviewed-site-build.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))

if __name__ == '__main__':
    main()
