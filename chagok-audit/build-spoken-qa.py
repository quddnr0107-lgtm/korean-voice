"""Join authenticated recognition evidence with explicit, audio-bound review.

This never treats missing evidence, an ASR mismatch, or a replaced MP3 as a pass.
Publication is an explicit final option and is refused while any item remains
unresolved. A written equivalence review does not claim manual audio listening.
"""
from __future__ import annotations
import argparse
import collections
import importlib
import json
from pathlib import Path

c = importlib.import_module('bake-common')
asr = importlib.import_module('asr-audit')


def build(plan, jobs, inventory, evidence, review, repairs=None, *, approve=False):
    repairs = repairs or {}
    c.require(inventory.get('schema') == 'chagok-bora-v2-restored/v1'
              and inventory.get('complete') is True
              and inventory.get('corpus_sha256') == plan['corpus_sha256'], 'qa_inventory_contract')
    actual = {row['id']: row for row in inventory.get('clips', [])}
    c.require(len(actual) == len(inventory.get('clips', [])) == len(jobs)
              and set(actual) == set(jobs)
              and all(c.HASH.fullmatch(row.get('mp3_sha256', '')) for row in actual.values()),
              'qa_inventory_coverage')
    c.require(review.get('schema') == 'chagok-bora-explicit-spoken-review/v1'
              and review.get('corpus_sha256') == plan['corpus_sha256']
              and review.get('reviewer') == 'assistant'
              and review.get('manual_listening_claimed') is False,
              'qa_explicit_review_contract')
    decisions = {row['id']: row for row in review.get('decisions', [])}
    c.require(len(decisions) == len(review.get('decisions', []))
              and set(decisions) <= set(jobs), 'qa_review_selection')
    rows, input_hashes = {}, []
    for digest, report in evidence:
        c.require(c.HASH.fullmatch(digest or '')
                  and report.get('schema') == 'chagok-asr-collection/v1'
                  and report.get('corpus_sha256') == plan['corpus_sha256']
                  and report.get('sentences_sha256') == plan['sentences_sha256']
                  and report.get('publication_allowed') is False,
                  'qa_collection_contract')
        items = report.get('results', [])
        c.require(len({row['id'] for row in items}) == len(items)
                  and report.get('checked') == len(items), 'qa_collection_counts')
        input_hashes.append(digest)
        for row in items:
            ident = row.get('id')
            c.require(ident in jobs and row.get('source_sha256') == ident
                      and row.get('source') == jobs[ident]['text']
                      and row.get('language') == jobs[ident]['lang']
                      and row.get('prompt_used') is False, 'qa_evidence_source')
            if ident in rows:
                c.require(rows[ident] == row, 'qa_duplicate_evidence_conflict')
            rows[ident] = row
    c.require(sorted(review.get('collection_sha256', [])) == sorted(input_hashes),
              'qa_review_stale_collection')
    c.require(set(repairs) <= set(jobs), 'qa_unexpected_repair')
    results, unresolved, used_decisions = [], [], set()
    for ident, job in sorted(jobs.items()):
        mp3_sha = actual[ident]['mp3_sha256']
        repair = repairs.get(ident)
        row = rows.get(ident)
        result = dict(id=ident, mp3_sha256=mp3_sha)
        if repair is not None:
            c.require(repair.get('mp3_sha256') == mp3_sha
                      and repair.get('approval_basis') == 'both_normalized_exact',
                      'qa_selected_repair_audio')
            for model in ('small', 'turbo'):
                attempt = repair.get('asr', {}).get(model, {})
                c.require(attempt.get('mp3_sha256') == mp3_sha
                          and attempt.get('exact_normalized') is True
                          and asr.normalized(attempt.get('text', '')) == asr.normalized(job['text']),
                          'qa_repair_recognition_mismatch')
            result.update(status='asr_exact', basis='approved_repair_both_recognizers')
        elif row is None:
            unresolved.append(dict(result, reason='missing_authenticated_recognition'))
            continue
        else:
            c.require(row.get('mp3_sha256') == mp3_sha, 'qa_recognition_for_different_audio')
            attempts = row.get('attempts', [])
            c.require(isinstance(attempts, list) and attempts, 'qa_recognition_attempt_missing')
            for attempt in attempts:
                c.require(isinstance(attempt.get('text'), str)
                          and attempt.get('exact_normalized')
                          == (asr.normalized(attempt['text']) == asr.normalized(job['text'])),
                          'qa_false_exact_claim')
            if row.get('status') == 'matched':
                c.require(attempts[-1]['exact_normalized'] is True, 'qa_exact_transcript_mismatch')
                result.update(status='asr_exact', basis='authenticated_recognition')
            else:
                decision = decisions.get(ident)
                if decision is None:
                    unresolved.append(dict(result, reason='explicit_review_required',
                                           source=job['text'], language=job['lang']))
                    continue
                c.require(decision.get('mp3_sha256') == mp3_sha
                          and decision.get('status') in ('reviewed_equivalent', 'reviewed_uncertain')
                          and isinstance(decision.get('reason'), str) and decision['reason'].strip()
                          and isinstance(decision.get('basis'), str) and decision['basis'].strip(),
                          'qa_review_decision_invalid')
                used_decisions.add(ident)
                result.update(status=decision['status'], reason=decision['reason'], basis=decision['basis'])
        results.append(result)
    c.require(used_decisions == set(decisions), 'qa_unused_or_superseded_review')
    complete = not unresolved and len(results) == len(jobs)
    return dict(schema='chagok-bora-spoken-qa/v1', corpus_sha256=plan['corpus_sha256'],
                sentences_sha256=plan['sentences_sha256'], complete=complete,
                publication_allowed=bool(approve and complete), expected=len(jobs),
                checked=len(results), statuses=dict(collections.Counter(row['status'] for row in results)),
                review_method='Independent unprompted recognition and explicit written review; no manual listening claimed.',
                collection_sha256=input_hashes, repaired_clips=len(repairs),
                unresolved=unresolved, results=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('data-dir', 'inventory', 'review', 'output'):
        parser.add_argument('--' + key, required=True)
    parser.add_argument('--collection', required=True, action='append')
    parser.add_argument('--overlay-dir')
    parser.add_argument('--overlay-sha256')
    parser.add_argument('--approve', action='store_true')
    args = parser.parse_args()
    _, plan, jobs, _, _ = c.verify_plan(args.data_dir)
    inventory_raw, inventory = c.read_json(args.inventory)
    review_raw, review = c.read_json(args.review)
    evidence = []
    for path in args.collection:
        raw, report = c.read_json(path)
        evidence.append((c.sha(raw), report))
    repairs = None
    c.require(bool(args.overlay_dir) == bool(args.overlay_sha256), 'qa_overlay_pin_required')
    if args.overlay_dir:
        r = importlib.import_module('repair-common')
        _, repairs, _ = r.load_overlay(args.overlay_dir, args.overlay_sha256, args.data_dir)
        c.require(inventory.get('repair_overlay_sha256') == args.overlay_sha256,
                  'qa_overlay_inventory_mismatch')
    report = build(plan, jobs, inventory, evidence, review, repairs, approve=args.approve)
    report.update(clip_inventory_sha256=c.sha(inventory_raw), review_sha256=c.sha(review_raw),
                  builder_sha256=c.sha(Path(__file__).read_bytes()))
    c.write_json(args.output, report)
    print(json.dumps({key: value for key, value in report.items()
                      if key not in ('results', 'unresolved', 'collection_sha256')}, ensure_ascii=False))
    c.require(not args.approve or report['complete'], 'qa_approval_has_unresolved_audio')


if __name__ == '__main__':
    main()
