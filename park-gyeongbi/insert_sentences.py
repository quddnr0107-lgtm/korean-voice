"""Render one NEW sentence to be inserted into a stored 경비지도사 lesson voice (same voice, same recipe).
The sentence text comes from the lesson's private storyboard (kit/<ID>.json "insert"), fetched outside this
namespace by render_one.py prep into a 0600 temp file. Nothing here touches the network.
Egress: one WAV + <ID>-fix.json (numbers only) for the caller to hand to a draft (non-public) release.
render_one.py splices it in after sentence "after" and shifts every later sentence by one."""
import argparse, json, os, socket
from pathlib import Path
import namespace_guard as ns
from fix_sentences import SEEDS, quality, require

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--host-netns', required=True); p.add_argument('--uid', type=int, required=True)
    p.add_argument('--lesson', required=True)
    for name in ('spec', 'model', 'out'): p.add_argument('--' + name, type=Path, required=True)
    a = p.parse_args()
    entry = json.loads(Path(__file__).with_name('manifest.json').read_text())['lessons'][a.lesson]
    spec = json.loads(a.spec.read_text(encoding='utf-8'))
    # Either one new sentence (after/text) or changed words for existing sentences (replace: [{index, text}]).
    jobs = [(r['index'], r['text']) for r in spec['replace']] if 'replace' in spec else [(None, spec['text'])]
    after = spec.get('after')
    require(spec['plan_sha256'] and 1 <= len(jobs) <= 12 and (after is None or isinstance(after, int) and 1 <= after < spec['n']))
    for idx, text in jobs:
        require(isinstance(text, str) and 8 <= len(text) <= 160 and '\n' not in text and text.strip() == text
                and (idx is None) == (after is not None) and (idx is None or isinstance(idx, int) and 1 <= idx <= spec['n']))
    os.umask(0o077)
    ns.validate_snapshot(os.getuid(), a.uid, socket.if_nameindex(), Path('/proc/net/route').read_text(),
                         os.readlink('/proc/self/ns/net'), a.host_netns, Path('/proc/net/ipv6_route').read_text())
    require(not any(os.environ.get(k) for k in ['GH_TOKEN', 'GITHUB_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_URL']))
    import synthesize_park_sojeong as synth, gyeongbi_ids, torch, soundfile as sf
    gyeongbi_ids.patch(synth)
    from sentence_ranges import exact_ranges
    synth.source_ranges = exact_ranges
    # Same order as the proven single-sentence path: every plan before the model is loaded.
    prog = os.environ.get('PROGRESS')                  # numbers only, so a slow run shows where it is
    def note(*v):
        if prog:
            with open(prog, 'a') as f: print(*v, file=f)
    plans = []
    for idx, text in jobs:
        source = (text + '\n').encode('utf-8')
        plan = synth.make_plan(source, a.lesson)
        require(len(plan['chunks']) == 1)
        plans.append((idx, text, source, plan))
    profile = synth.load_profile()
    for idx, text, source, plan in plans:
        synth.validate_plan(plan, source, profile); synth.require_renderable(plan)
    synth.verify_model(a.model, profile)
    model = synth.load_model(a.model, profile)
    note('plans', len(plans), 'model loaded')
    orig_seed = torch.manual_seed
    a.out.mkdir(parents=True, exist_ok=False)
    rows = []
    for idx, text, source, plan in plans:
        spoken = plan['chunks'][0]['spoken_text']; chars = len(spoken.replace(' ', ''))
        best = None
        for seed in SEEDS:
            torch.manual_seed = lambda _s, _seed=seed: orig_seed(_seed)
            try:
                wave, rate, eos = synth.generate_chunk(model, spoken, profile)
            except Exception:
                continue
            finally:
                torch.manual_seed = orig_seed
            ok, dur, sil = quality(wave, chars)
            note('sentence', idx or 0, 'seed', seed, 'chars', chars, 'dur', dur, 'sil', sil, 'ok', ok)
            score = (not ok, sil, dur)
            if best is None or score < best[0]: best = (score, seed, wave, dur, sil, ok)
            if ok: break
        require(best is not None and best[5])
        name = f'{a.lesson}-fix-insert-{after + 1:03d}.wav' if idx is None else f'{a.lesson}-fix-replace-{idx:03d}.wav'
        sf.write(a.out / name, best[2], 24000, subtype='FLOAT')
        row = {'text': text, 'file': name, 'samples': len(best[2]), 'seed': best[1], 'dur': best[3], 'sil': best[4]}
        rows.append({'after': after, **row} if idx is None else {'index': idx, **row})
    del model
    out = {'lesson': a.lesson, 'plan_sha256': spec['plan_sha256'], 'sentences': [],
           ('inserts' if after is not None else 'replaces'): rows}
    (a.out / f'{a.lesson}-fix.json').write_text(json.dumps(out, ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')
    print('sentences rendered', len(rows))

if __name__ == '__main__':
    try:
        main()
    except Exception:
        raise SystemExit('Insert stopped: spec, isolation, synthesis, or export verification failed') from None
