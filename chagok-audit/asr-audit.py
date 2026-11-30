"""Independent, prompt-free recognition of the exact MP3 bytes used in the course.

An ASR disagreement is a review item, never silently promoted by a loose CER cutoff.
The recognition result is bound to source, model revision, and the actual MP3 SHA.
"""
from __future__ import annotations
import argparse
import collections
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'chagok-bora-full'))
MODELS = {
    'small': {'repo': 'Systran/faster-whisper-small', 'revision': '536b0662742c02347bc0e980a01041f333bce120',
              'sha256': '3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671',
              'files': ['model.bin', 'config.json', 'tokenizer.json', 'vocabulary.txt']},
    'turbo': {'repo': 'dropbox-dash/faster-whisper-large-v3-turbo', 'revision': '0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf',
              'sha256': 'e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da',
              'files': ['model.bin', 'config.json', 'preprocessor_config.json', 'tokenizer.json', 'vocabulary.json']},
}

def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def write(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')

def normalized(text):
    return ''.join(c.lower() for c in unicodedata.normalize('NFKC', text) if c.isalnum())

_kana = None
@lru_cache(maxsize=4096)
def reading(text, lang):
    if lang != 'ja':
        return normalized(text)
    global _kana
    if _kana is None:
        from pykakasi import kakasi
        _kana = kakasi()
    return normalized(''.join(p['hira'] for p in _kana.convert(text)))

def edit_distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        nxt = [i]
        for j, y in enumerate(b, 1):
            nxt.append(min(nxt[-1] + 1, row[j] + 1, row[j - 1] + (x != y)))
        row = nxt
    return row[-1]

def prepare_old(args):
    import publish_batches as storage
    source, jobs = storage.load_corpus(ROOT / 'chagok-bora-full/corpus.json.gz')
    pins = json.loads((Path(__file__).parent / 'bake-existing-checkpoints.json').read_text())
    if pins['corpus_sha256'] != source or pins['shards'] != 80:
        raise ValueError('Unexpected original corpus identity')
    github = storage.GitHub(pins['repository'])
    storage.restore(github, {'id': pins['release_id']}, source, jobs, args.clips, args.shard, 80, pins['assets'])
    selected = list(storage.chosen_jobs(jobs, args.shard, 80).values())
    if args.limit:
        groups = {lang: [j for j in selected if j['lang'] == lang] for lang in ['en', 'ja', 'ko']}
        selected = [j for lang in groups for j in groups[lang][:args.limit // 3]]
    for job in selected:
        storage.ready_pair(args.clips, job)
    write(args.jobs, selected)
    print(json.dumps({'prepared': len(selected), 'languages': dict(collections.Counter(j['lang'] for j in selected))}))

def download(args):
    from huggingface_hub import snapshot_download
    for name in args.model_names.split(','):
        pin = MODELS[name]; folder = Path(args.models) / name
        snapshot_download(repo_id=pin['repo'], revision=pin['revision'], local_dir=str(folder),
                          allow_patterns=pin['files'], token=False, max_workers=4)
        if sha(folder / 'model.bin') != pin['sha256']:
            raise ValueError('Recognition model hash mismatch')
    print(json.dumps({'recognizers_ready': args.model_names.split(',')}))

def transcribe(args):
    from faster_whisper import WhisperModel
    import publish_batches as storage
    if os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN'):
        raise ValueError('Do not pass publishing credentials to recognition')
    os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', HF_HUB_DISABLE_IMPLICIT_TOKEN='1')
    jobs = json.loads(Path(args.jobs).read_text()); output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    engines = {}; rows = []; started = time.monotonic()
    for n, job in enumerate(jobs):
        ident = job['id']; lang = job['lang']; path = Path(args.clips) / (ident + '.mp3')
        if lang not in ['en', 'ja', 'ko'] or not re.fullmatch('[a-f0-9]{64}', ident):
            raise ValueError('Invalid public speech job')
        pair = storage.ready_pair(args.clips, job)
        if pair is None:
            raise ValueError('Missing verified audio receipt')
        expected = job['text']; actual_hash = sha(path)
        result = {'id': ident, 'language': lang, 'source': expected, 'mp3_sha256': actual_hash,
                  'source_sha256': hashlib.sha256((lang + '\0' + expected).encode()).hexdigest(),
                  'prompt_used': False, 'attempts': [], 'status': 'review_required'}
        began = time.monotonic()
        for name in args.model_names.split(','):
            pin = MODELS[name]; folder = Path(args.models) / name
            if name not in engines:
                if sha(folder / 'model.bin') != pin['sha256']:
                    raise ValueError('Recognition model hash mismatch')
                engines[name] = WhisperModel(str(folder), device='cpu', compute_type='int8',
                                            cpu_threads=4, num_workers=1, local_files_only=True)
            segments, info = engines[name].transcribe(str(path), language=lang, beam_size=5, temperature=0,
                condition_on_previous_text=False, vad_filter=False, word_timestamps=False)
            recognized = ''.join(s.text for s in segments).strip()
            exact = normalized(expected) == normalized(recognized)
            same_reading = reading(expected, lang) == reading(recognized, lang)
            errors = edit_distance(reading(expected, lang), reading(recognized, lang))
            result['attempts'].append({'model': name, 'revision': pin['revision'], 'text': recognized,
                'exact_normalized': exact, 'same_reading': same_reading, 'character_errors': errors,
                'cer': errors / max(1, len(reading(expected, lang)))})
            if exact or (lang == 'ja' and same_reading):
                result['status'] = 'matched' if exact else 'matched_japanese_reading'
                break
        result['elapsed_seconds'] = round(time.monotonic() - began, 3)
        write(output / (ident + '.asr.json'), result)
        rows.append(result)
        if (n + 1) % 12 == 0:
            print(json.dumps({'checked': n + 1, 'total': len(jobs), 'review_required': sum(r['status'] == 'review_required' for r in rows)}), flush=True)
        summary = {'schema': 'chagok-speech-audit/v1', 'clips': len(rows), 'expected': len(jobs),
                   'complete': len(rows) == len(jobs), 'elapsed_seconds': round(time.monotonic() - started, 3),
                   'statuses': dict(collections.Counter(r['status'] for r in rows)),
                   'languages': dict(collections.Counter(r['language'] for r in rows)),
                   'prompt_used': False, 'results': rows}
        write(output / 'summary.json', summary)
    print(json.dumps({k: v for k, v in summary.items() if k != 'results'}), flush=True)

def main():
    p = argparse.ArgumentParser(); p.add_argument('mode', choices=['prepare-old', 'download-models', 'transcribe'])
    p.add_argument('--clips'); p.add_argument('--jobs'); p.add_argument('--models'); p.add_argument('--output')
    p.add_argument('--shard', type=int, default=0); p.add_argument('--limit', type=int, default=96)
    p.add_argument('--model-names', default='small,turbo'); args = p.parse_args()
    {'prepare-old': prepare_old, 'download-models': download, 'transcribe': transcribe}[args.mode](args)

if __name__ == '__main__':
    main()
