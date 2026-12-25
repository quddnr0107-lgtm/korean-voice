"""Re-render single broken sentences of one 경비지도사 lesson with other seeds (same voice, same text).
The stored lectures used seed 5192 for every sentence; a few sentences came out stretched or with long silences.
Egress: one WAV per fixed sentence + fix.json (numbers only), into a draft (non-public) release by the caller.
Runs inside the same verified network-free namespace as run_batches.py."""
import argparse, hashlib, json, os, socket
from pathlib import Path
import namespace_guard as ns

SEEDS = [5301, 5302, 5303, 5304, 5305]

def require(ok):
    if not ok: raise ValueError('invalid fix scope')

def quality(wave, chars):
    import numpy as np
    x = np.asarray(wave, dtype=np.float32); hop = 1200
    rms = np.sqrt(np.convolve(x * x, np.ones(hop) / hop, 'valid')[::hop] + 1e-12)
    loud = 20 * np.log10(rms) > -40
    run = best = 0
    for v in (loud[4:-4] if len(loud) > 8 else []):
        run = 0 if v else run + 1; best = max(best, run)
    dur = len(x) / 24000; sil = best * hop / 24000
    ok = sil < 1.0 and dur <= 0.28 * chars + 1.2
    return ok, round(dur, 2), round(sil, 2)

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--host-netns', required=True); p.add_argument('--uid', type=int, required=True)
    p.add_argument('--lesson', required=True); p.add_argument('--targets', required=True)
    for name in ('source', 'model', 'out'): p.add_argument('--' + name, type=Path, required=True)
    a = p.parse_args()
    entry = json.loads(Path(__file__).with_name('manifest.json').read_text())['lessons'][a.lesson]
    targets = sorted({int(t) for t in a.targets.split(',') if t})
    require(targets and all(1 <= t <= entry['n'] for t in targets) and a.source.name == a.lesson + '.txt')
    os.umask(0o077)
    ns.validate_snapshot(os.getuid(), a.uid, socket.if_nameindex(), Path('/proc/net/route').read_text(),
                         os.readlink('/proc/self/ns/net'), a.host_netns, Path('/proc/net/ipv6_route').read_text())
    require(not any(os.environ.get(k) for k in ['GH_TOKEN', 'GITHUB_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_URL']))
    import synthesize_park_sojeong as synth, gyeongbi_ids, torch, soundfile as sf
    gyeongbi_ids.patch(synth)
    from sentence_ranges import exact_ranges
    synth.source_ranges = exact_ranges
    source = a.source.read_bytes()
    require(hashlib.sha256(source).hexdigest() == entry['source_sha256'])
    plan = synth.make_plan(source, a.lesson)
    require(plan['plan_sha256'] == entry['plan_sha256'] and len(plan['chunks']) == entry['n'])
    profile = synth.load_profile()
    synth.validate_plan(plan, source, profile); synth.require_renderable(plan); synth.verify_model(a.model, profile)
    model = synth.load_model(a.model, profile)
    orig_seed = torch.manual_seed
    a.out.mkdir(parents=True, exist_ok=False)
    done, cache = [], {}
    for t in targets:
        chunk = plan['chunks'][t - 1]; spoken = chunk['spoken_text']; chars = len(spoken.replace(' ', ''))
        key = hashlib.sha256(spoken.encode()).hexdigest()
        if key not in cache:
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
            cache[key] = best
        best = cache[key]
        if best is None or not best[5]:
            done.append({'index': t, 'fixed': False, 'seed': best and best[1], 'dur': best and best[3], 'sil': best and best[4]}); continue
        name = f'{a.lesson}-fix-{t:03d}.wav'
        sf.write(a.out / name, best[2], 24000, subtype='FLOAT')
        done.append({'index': t, 'fixed': True, 'seed': best[1], 'dur': best[3], 'sil': best[4], 'samples': len(best[2]), 'file': name})
    del model
    (a.out / f'{a.lesson}-fix.json').write_text(json.dumps({'lesson': a.lesson, 'plan_sha256': entry['plan_sha256'], 'sentences': done}, sort_keys=True) + '\n')
    print('fixed', sum(d['fixed'] for d in done), 'of', len(done))

if __name__ == '__main__':
    try:
        main()
    except Exception:
        raise SystemExit('Fix stopped: source, isolation, synthesis, or export verification failed') from None
