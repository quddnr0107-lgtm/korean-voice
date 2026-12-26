"""Re-render single broken sentences (same voice, same text, other seeds) inside a network-free namespace.
Writes up to KEEP candidates per sentence; pick_fix.py chooses. Prints numbers only."""
import argparse, json, os, socket, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import namespace_guard as ns
SEEDS = [5301, 5302, 5303, 5304, 5305, 5306, 5307, 5308]; KEEP = 3

def quality(wave, chars, commas):
    import numpy as np
    x = np.asarray(wave, dtype=np.float32); k = len(x) // 1200
    loud = 10 * np.log10((x[:k * 1200].reshape(k, 1200) ** 2).mean(1) + 1e-12) > -40
    run = best = 0
    for v in (loud[4:-4] if k > 8 else []): run = 0 if v else run + 1; best = max(best, run)
    dur, sil = len(x) / 24000, best * .05
    return sil < 1.0 and .11 * chars <= dur <= .26 * chars + 1.2 + .3 * commas and loud.any(), round(dur, 2), round(sil, 2)

def main():
    p = argparse.ArgumentParser(); p.add_argument('--host-netns', required=True); p.add_argument('--uid', type=int, required=True)
    for n in ('items', 'model', 'out'): p.add_argument('--' + n, type=Path, required=True)
    a = p.parse_args(); os.umask(0o077)
    ns.validate_snapshot(os.getuid(), a.uid, socket.if_nameindex(), Path('/proc/net/route').read_text(), os.readlink('/proc/self/ns/net'), a.host_netns, Path('/proc/net/ipv6_route').read_text())
    if any(os.environ.get(k) for k in ('GH_TOKEN', 'GITHUB_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN')): raise SystemExit('token present')
    import synthesize_park_sojeong as synth, torch, soundfile as sf
    profile = synth.load_profile(); synth.verify_model(a.model, profile); model = synth.load_model(a.model, profile)
    seed_fn = torch.manual_seed; a.out.mkdir(parents=True); report = {}
    for it in json.loads(a.items.read_text()):
        rows = []
        for seed in SEEDS:
            torch.manual_seed = lambda _s, _seed=seed: seed_fn(_seed)
            try: wave, rate, eos = synth.generate_chunk(model, it['spoken'], profile)
            except Exception: rows.append([seed, 0, 0, False]); continue
            finally: torch.manual_seed = seed_fn
            ok, dur, sil = quality(wave, it['chars'], it['commas']); rows.append([seed, dur, sil, bool(ok)])
            if ok: sf.write(a.out / f"{it['id']}-{seed}.wav", wave, 24000, subtype='PCM_16')
            if sum(r[3] for r in rows) >= KEEP: break
        report[it['id']] = rows; print(it['id'], rows, flush=True)
    (a.out / 'report.json').write_text(json.dumps(report))
if __name__ == '__main__': main()
