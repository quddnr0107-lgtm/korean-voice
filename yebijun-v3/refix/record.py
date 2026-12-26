"""Re-record listed units of the live 보라 lectures with other seeds (offline, unprivileged namespace).
Prints lesson/unit numbers and durations only. Usage: record.py ENGINE SRC_DIR ITEMS_JSON SEEDS OUT_DIR"""
import json, os, signal, subprocess, sys, tempfile, time
from pathlib import Path
engine, src, items, seeds, out = Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3]), [int(x) for x in sys.argv[4].split(',')], Path(sys.argv[5])
sys.path.insert(0, str(engine / 'bora-production'))
import planning, runtime
recipe = runtime.read_json(engine / 'bora-production' / 'recipe.json')
out.mkdir(mode=0o700, parents=True); rows = []; assert len({i[:2] for i, _ in items}) == 1, 'one course per process (torch threads can be set only once)'; t00 = time.time()
signal.signal(signal.SIGALRM, runtime.alarm)
for course in sorted({i[:2] for i, _ in items}):
    renderer = None
    for ident, units in items:
        if ident[:2] != course: continue
        if not (src / f'{ident}.txt').exists(): print(ident, 'no text, skipped', flush=True); continue
        text = (src / f'{ident}.txt').read_text('utf-8').strip('\r\n') + '\n'
        plan = planning.build_plan(ident, text); overlay = runtime.course_pronunciation('single_pass', course)
        if overlay: plan = overlay.apply_to_plan(plan)
        if renderer is None: renderer = runtime.make_renderer(recipe, 'single_pass', course=course)
        for k in units:
            unit = plan['units'][k]
            for seed in seeds:
                renderer.seeds = (seed,); renderer.settings['seeds'] = [seed]; renderer.settings_sha256 = runtime.identity(renderer.settings)
                row = dict(id=ident, unit=k, seed=seed, start_cp=unit['start_cp'], end_cp=unit['end_cp'], source_sha256=plan['source_sha256'], ok=False)
                with tempfile.TemporaryDirectory(dir=os.environ.get('RUNNER_TEMP')) as td:
                    try:
                        signal.alarm(recipe['unit_timeout_seconds'])
                        with runtime.quiet(): r = renderer.render_unit(unit, Path(td) / 'u')
                    except TimeoutError: r = {'status': 'timeout'}
                    finally: signal.alarm(0)
                    row['status'] = r.get('status')
                    if r.get('status') == 'passed' and r.get('natural_eos') is True:
                        name = f'{ident}.u{k:04d}.s{seed}.flac'
                        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(Path(td) / 'u' / 'final.wav'), '-c:a', 'flac', '-sample_fmt', 's32', str(out / name)], check=True)
                        row.update(ok=True, file=name, seconds=round(r['sample_count'] / r['sample_rate'], 2))
                rows.append(row); print(ident, k, seed, row['status'], row.get('seconds'), round(time.time() - t00), flush=True)
                (out / 'rows.json').write_text(json.dumps(rows))
    if renderer: runtime.close_renderer(renderer)
print('units', len({(r['id'], r['unit']) for r in rows}), 'takes', len(rows), 'ok', sum(r['ok'] for r in rows))
