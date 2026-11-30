"""Strict, audio-hash-bound English/Korean ASR transcript triage.

This classifies collected evidence, not pronunciation quality. No MP3 is played,
no source is rewritten, and no publication approval is issued. Source text and
every original ASR attempt remain unchanged in the output.
"""
from __future__ import annotations

import argparse
import collections
import copy
import difflib
import importlib
import json
from pathlib import Path
import re
import unicodedata

c = importlib.import_module('bake-common')
recognizer = importlib.import_module('asr-audit')
VERSION = 'chagok-en-ko-strict-triage/v1'
LANGUAGES = ('en', 'ko')
PUNCTUATION = set('.,!?;:()[]{}"“”「」『』')
EN_NUMBER_SPELLINGS = {'one': '1', 'first': '1st'}
KO_NUMBER_PATTERNS = ((re.compile(r'(?<![가-힣A-Za-z0-9])한\s+마리(?=(?:가|를|는|도|의|와|야|만)?(?:\s|[.!?,;:]|$))'), '1마리'),)
NEGATIONS = {"can't", "cannot", "don't", "doesn't", "didn't", "isn't", "aren't", 'not', 'never', 'no'}


def normalized(text, language):
    """Retain lexical boundaries in English and meaningful symbols in both.

    In particular Here is != Here's, a board != aboard, and 1.5 != 15.
    Korean whitespace is orthographic and may be omitted by the recognizer.
    """
    text = unicodedata.normalize('NFKC', text).casefold().replace('’', "'").replace('‘', "'")
    if language == 'en':
        tokens = re.findall(r"[a-z]+(?:'[a-z]+)*|\d+(?:\.\d+)?(?:st|nd|rd|th)?|[^\w\s]|[^\x00-\x7f]+", text)
        return tuple(token for token in tokens if token not in PUNCTUATION)
    if language == 'ko':
        result = []
        for index, char in enumerate(text):
            if char.isspace():
                continue
            between_digits = index > 0 and index + 1 < len(text) and text[index - 1].isdigit() and text[index + 1].isdigit()
            if char in PUNCTUATION and not between_digits:
                continue
            result.append(char)
        return tuple(result)
    raise ValueError('triage_language_invalid')


def number_equivalent(source, transcript, language):
    """Only source-anchored, enumerated number notation; no homophone rules."""
    expected, heard = normalized(source, language), normalized(transcript, language)
    if language == 'en':
        return (len(expected) == len(heard) and expected != heard
                and all(a == b or EN_NUMBER_SPELLINGS.get(a) == b for a, b in zip(expected, heard)))
    changed = source
    for pattern, replacement in KO_NUMBER_PATTERNS:
        changed = pattern.sub(replacement, changed)
    return changed != source and normalized(changed, language) == heard


def differences(source, transcript, language):
    expected, heard = normalized(source, language), normalized(transcript, language)
    joiner = ' ' if language == 'en' else ''
    return [dict(operation=kind, expected=joiner.join(expected[a:b]),
                 recognized=joiner.join(heard[x:y]))
            for kind, a, b, x, y in difflib.SequenceMatcher(None, expected, heard, autojunk=False).get_opcodes()
            if kind != 'equal']


def classify(source, transcript, language):
    expected, heard = normalized(source, language), normalized(transcript, language)
    if not expected or not heard:
        return dict(equivalent=False, kind='empty_or_unrecognized_text',
                    reason='원문 또는 인식 결과에 비교할 말이 없습니다.')
    if expected == heard:
        return dict(equivalent=True, kind='normalized_exact',
                    reason='대소문자·문장 부호·허용한 공백 처리 후 원문과 정확히 일치합니다.')
    if number_equivalent(source, transcript, language):
        return dict(equivalent=True, kind='explicit_number_notation',
                    reason='원문에 한정한 숫자 표기 규칙(one→1, first→1st, 한 마리→1마리)만 다릅니다.')
    kind, reason = 'lexical_or_syllable_difference', '원문과 다른 단어 또는 음절이 있어 음성을 재확인해야 합니다.'
    edits = differences(source, transcript, language)
    if language == 'en':
        if (expected[:2] == ('here', 'is') and heard[:1] == ("here's",)
                and expected[2:] == heard[1:]):
            kind, reason = 'contraction_requires_review', 'Here is가 Here\'s로 축약됐습니다. 뜻이 비슷해도 음절이 달라 자동 동등 처리하지 않습니다.'
        elif (tuple('mussel' if token == 'muscle' else token for token in heard) == expected
              and 'mussel' in expected):
            kind, reason = 'homophone_word_requires_review', 'mussel이 다른 단어 muscle로 표기됐습니다. 발음·문맥 재확인이 필요하며 자동 동등 처리하지 않습니다.'
        elif (set(expected) & NEGATIONS) != (set(heard) & NEGATIONS):
            kind, reason = 'negation_difference', '긍정·부정을 바꾸는 말이 다르게 인식됐습니다.'
        elif any(edit['operation'] == 'insert' for edit in edits):
            kind, reason = 'possible_extra_speech', '원문에 없는 말이 인식됐습니다. 실제 추가 음성인지 인식기의 추측인지 확인해야 합니다.'
        elif any(edit['operation'] == 'delete' for edit in edits):
            kind, reason = 'possible_missing_word', '원문의 말이 인식 결과에서 빠졌습니다. 실제 누락 여부를 확인해야 합니다.'
        elif any((set(edit['expected'].split()) | set(edit['recognized'].split())) &
                 {'a', 'an', 'the', 'in', 'on', 'at', 'to', 'for', 'and'} for edit in edits):
            kind, reason = 'article_or_preposition_difference', '관사·전치사·접속사 등이 달라졌습니다. 표기 차이로 합격 처리하지 않습니다.'
    else:
        raw_source, raw_heard = ''.join(expected), ''.join(heard)
        if '종이에' in raw_source and '종이의' in raw_heard:
            kind, reason = 'korean_particle_difference', '장소를 나타내는 이에가 소유 관계의 의로 인식됐습니다. 조사가 달라 재확인이 필요합니다.'
        elif raw_source.endswith('칠할까해') and ('칠할거' in raw_heard or '칠할꺼' in raw_heard):
            kind, reason = 'korean_ending_or_modality_difference', '문장 끝의 칠할까 해가 다른 종결 표현으로 인식됐습니다. 어미·말뜻을 재확인해야 합니다.'
    return dict(equivalent=False, kind=kind, reason=reason)


def validate_row(row, jobs):
    c.require(isinstance(row, dict) and row.get('language') in LANGUAGES, 'triage_row_language')
    ident, language, source = row.get('id'), row['language'], row.get('source')
    c.require(isinstance(ident, str) and c.HASH.fullmatch(ident) and ident in jobs
              and isinstance(source, str) and c.job_id(language, source) == ident
              and row.get('source_sha256') == ident and jobs[ident]['text'] == source
              and jobs[ident]['lang'] == language, 'triage_source_binding')
    c.require(isinstance(row.get('mp3_sha256'), str) and c.HASH.fullmatch(row['mp3_sha256'])
              and row.get('prompt_used') is False and row.get('automatic_approval') is False
              and row.get('status') == 'review_required', 'triage_audio_or_status_binding')
    c.require(row.get('references') == jobs[ident].get('references', []), 'triage_reference_binding')
    attempts = row.get('attempts')
    c.require(isinstance(attempts, list) and 1 <= len(attempts) <= 2
              and all(isinstance(a, dict) for a in attempts)
              and [a.get('model') for a in attempts] == ['small', 'turbo'][:len(attempts)],
              'triage_recognizer_coverage')
    for attempt in attempts:
        c.require(attempt.get('revision') == recognizer.MODELS[attempt['model']]['revision']
                  and isinstance(attempt.get('text'), str), 'triage_recognizer_binding')
        expected, heard = recognizer.normalized(source), recognizer.normalized(attempt['text'])
        errors = recognizer.edit_distance(expected, heard)
        c.require(type(attempt.get('exact_normalized')) is bool
                  and attempt['exact_normalized'] == (expected == heard)
                  and type(attempt.get('character_errors')) is int
                  and attempt['character_errors'] == errors
                  and type(attempt.get('cer')) in (int, float)
                  and abs(attempt['cer'] - errors / max(len(expected), 1)) < 1e-12,
                  'triage_transcript_metrics_changed')


def triage_row(row):
    language, source = row['language'], row['source']
    comparisons = []
    for attempt in row['attempts']:
        result = classify(source, attempt['text'], language)
        comparisons.append(dict(model=attempt['model'], **result,
                                differences=differences(source, attempt['text'], language)))
    equivalent = [x for x in comparisons if x['equivalent']]
    safe = bool(equivalent)
    kinds = sorted({x['kind'] for x in comparisons})
    if safe:
        priority = None
        reason = '적어도 한 인식 결과가 엄격한 원문 일치 또는 명시적 숫자 표기 규칙을 충족합니다.'
    else:
        lower_risk = {'contraction_requires_review', 'homophone_word_requires_review'}
        priority = 3 if set(kinds) <= lower_risk else 2
        short_source = len(recognizer.normalized(source)) <= 8
        extra_words = any(len(edit['recognized'].split()) >= 3 and edit['operation'] == 'insert'
                          for result in comparisons for edit in result['differences']) if language == 'en' else False
        if 'negation_difference' in kinds or extra_words or short_source:
            priority = 1
        reason = ' / '.join(dict.fromkeys(result['reason'] for result in comparisons))
    output = copy.deepcopy(row)
    output['triage'] = dict(status='safe_text_equivalent' if safe else 'review_required',
                            rule_version=VERSION, priority=priority, kinds=kinds, reason=reason,
                            accepted_models=[x['model'] for x in equivalent],
                            attempt_analysis=comparisons, human_listening_performed=False,
                            confirmed_pronunciation_error=False,
                            repair_candidate_if_confirmed=not safe,
                            publication_approved=False)
    return output


def review_groups(results):
    """Keep lexical homophones and syllable-changing contractions separate."""
    groups = {'homophone_word_review_candidates': [], 'contraction_only_review_candidates': []}
    for row in results:
        comparisons = row['triage']['attempt_analysis']
        for key, kind in (('homophone_word_review_candidates', 'homophone_word_requires_review'),
                          ('contraction_only_review_candidates', 'contraction_requires_review')):
            matches = [item for item in comparisons if item['kind'] == kind]
            if not matches:
                continue
            other = [item['model'] for item in comparisons
                     if item['kind'] not in (kind, 'normalized_exact')]
            groups[key].append(dict(id=row['id'], mp3_sha256=row['mp3_sha256'], source=row['source'],
                                    references=copy.deepcopy(row['references']),
                                    attempts=copy.deepcopy(row['attempts']),
                                    matching_models=[item['model'] for item in matches],
                                    other_word_or_syllable_differences_present=bool(other),
                                    models_with_other_differences=other,
                                    automatic_approval=False, human_listening_performed=False))
    return groups


def build_report(data_dir, input_path, collection_path):
    _, plan, jobs, _, _ = c.verify_plan(data_dir)
    input_raw, rows = c.read_json(input_path)
    collection_raw, collection = c.read_json(collection_path)
    c.require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), 'triage_input_rows')
    c.require(collection.get('schema') == 'chagok-asr-collection/v1'
              and collection.get('version') == c.VERSION
              and collection.get('corpus_sha256') == plan['corpus_sha256']
              and collection.get('sentences_sha256') == plan['sentences_sha256']
              and collection.get('publication_allowed') is False, 'triage_collection_binding')
    collected = collection.get('results')
    c.require(isinstance(collected, list) and collection.get('checked') == len(collected)
              and len({row['id'] for row in collected}) == len(collected), 'triage_collection_coverage')
    expected = [row for row in collected if row.get('status') != 'matched']
    c.require(rows == expected and len({row['id'] for row in rows}) == len(rows),
              'triage_input_is_not_current_collection_review_list')
    selected = [row for row in rows if row.get('language') in LANGUAGES]
    results = []
    for row in selected:
        validate_row(row, jobs)
        results.append(triage_row(row))
    counts = {}
    for language in LANGUAGES:
        group = [r for r in results if r['language'] == language]
        counts[language] = dict(total=len(group),
                               safe_text_equivalent=sum(r['triage']['status'] == 'safe_text_equivalent' for r in group),
                               review_required=sum(r['triage']['status'] == 'review_required' for r in group))
    report = dict(schema='chagok-asr-en-ko-triage/v1', rule_version=VERSION,
                  corpus_sha256=plan['corpus_sha256'], sentences_sha256=plan['sentences_sha256'],
                  input_path=str(input_path), input_sha256=c.sha(input_raw),
                  collection_path=str(collection_path), collection_sha256=c.sha(collection_raw),
                  script_sha256=c.sha(Path(__file__).read_bytes()),
                  source_collection_complete=collection.get('complete'),
                  source_collection_checked=collection['checked'], source_collection_expected=collection['expected'],
                  input_review_rows=len(rows), ignored_other_language_rows=len(rows) - len(selected),
                  triaged_scope_complete=True, total=len(results), counts_by_language=counts,
                  safe_text_equivalent=sum(v['safe_text_equivalent'] for v in counts.values()),
                  review_required=sum(v['review_required'] for v in counts.values()),
                  kinds=dict(collections.Counter(kind for row in results for kind in row['triage']['kinds'])),
                  priorities=dict(collections.Counter(str(row['triage']['priority']) for row in results)),
                  publication_allowed=False, automatic_approval=False, human_listening_performed=False,
                  policy=dict(normalization='English word boundaries, apostrophes and numeric punctuation are retained; Korean whitespace may vary.',
                              numeric_rules=['English one → 1', 'English first → 1st', 'Korean standalone 한 마리 → 1마리'],
                              contractions_auto_equivalent=False, homophone_words_auto_equivalent=False,
                              cer_threshold_approval=False,
                              mp3_hash_basis='Preserved from validated collector evidence; local MP3 bytes were not reread in this transcript-only task.',
                              interpretation='ASR disagreements are candidates for listening/review, not confirmed pronunciation defects.'),
                  candidates=[dict(id=r['id'], mp3_sha256=r['mp3_sha256'], language=r['language'],
                                   priority=r['triage']['priority'], kinds=r['triage']['kinds'])
                              for r in sorted(results, key=lambda row:(row['triage']['priority'] or 9, row['id']))
                              if r['triage']['status'] == 'review_required'],
                  **review_groups(results), results=results)
    # Collection may be refreshed while this command runs: never emit stale scope
    # as though it represented the newly collected snapshot.
    c.require(Path(input_path).read_bytes() == input_raw and Path(collection_path).read_bytes() == collection_raw,
              'triage_collection_changed_during_run_retry')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=c.HERE / 'bake-data')
    parser.add_argument('--input', type=Path, default=c.HERE / 'asr-reuse-collected/review-required.json')
    parser.add_argument('--collection', type=Path, default=c.HERE / 'asr-reuse-collected/summary.json')
    parser.add_argument('--output', type=Path, default=c.HERE / 'asr-reuse-en-ko-triage.json')
    args = parser.parse_args()
    c.require(not args.output.is_symlink()
              and args.output.resolve() not in {args.input.resolve(), args.collection.resolve()}
              and not args.output.resolve().is_relative_to(args.data_dir.resolve()),
              'triage_output_must_not_replace_evidence')
    report = build_report(args.data_dir, args.input, args.collection)
    c.write_json(args.output, report)
    print(json.dumps({key:report[key] for key in ('input_sha256', 'source_collection_checked', 'source_collection_expected',
                                                  'input_review_rows', 'total', 'counts_by_language', 'safe_text_equivalent',
                                                  'review_required', 'publication_allowed')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
