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
    text, after = spec['text'], spec['after']
    require(isinstance(after, int) and 1 <= after < spec['n'] and spec['plan_sha256'] and isinstance(text, str)
            and 8 <= len(text) <= 160 and '\n' not in text and text.strip() == text)
    os.umask(0o077)
    ns.validate_snapshot(os.getuid(), a.uid, socket.if_nameindex(), Path('/proc/net/route').read_text(),
                         os.readlink('/proc/self/ns/net'), a.host_netns, Path('/proc/net/ipv6_route').read_text())
    require(not any(os.environ.get(k) for k in ['GH_TOKEN', 'GITHUB_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_URL']))
    import synthesize_park_sojeong as synth, gyeongbi_ids, torch, soundfile as sf
    gyeongbi_ids.patch(synth)
    from sentence_ranges import exact_ranges
    synth.source_ranges = exact_ranges
    source = (text + '\n').encode('utf-8')
    plan = synth.make_plan(source, a.lesson)
    require(len(plan['chunks']) == 1)
    profile = synth.load_profile()
    synth.validate_plan(plan, source, profile); synth.require_renderable(plan); synth.verify_model(a.model, profile)
    model = synth.load_model(a.model, profile)
    spoken = plan['chunks'][0]['spoken_text']; chars = len(spoken.replace(' ', ''))
    orig_seed = torch.manual_seed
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
        score = (not ok, sil, dur)
        if best is None or score < best[0]: best = (score, seed, wave, dur, sil, ok)
        if ok: break
    del model
    require(best is not None and best[5])
    a.out.mkdir(parents=True, exist_ok=False)
    name = f'{a.lesson}-fix-insert-{after + 1:03d}.wav'
    sf.write(a.out / name, best[2], 24000, subtype='FLOAT')
    row = {'after': after, 'text': text, 'file': name, 'samples': len(best[2]), 'seed': best[1], 'dur': best[3], 'sil': best[4]}
    (a.out / f'{a.lesson}-fix.json').write_text(json.dumps({'lesson': a.lesson, 'plan_sha256': spec['plan_sha256'], 'sentences': [], 'inserts': [row]},
                                                         ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')
    print('inserted sentence rendered', best[3], 's')

if __name__ == '__main__':
    try:
        main()
    except Exception:
        raise SystemExit('Insert stopped: spec, isolation, synthesis, or export verification failed') from None
