"""Compare pinned original-audio Reazon evidence with existing Japanese ASR.

Read-only evidence comparison. It does not approve, synthesize, replace, publish,
or change any gate. Missing earlier model attempts remain explicitly missing.
"""
from __future__ import annotations
import argparse
import collections
import copy
import importlib
import json
from pathlib import Path
import unicodedata

t = importlib.import_module('asr-ja-triage')
c, safe = t.c, t.safe
ROOT = Path(__file__).resolve().parent
VERSION = 'chagok-ja-three-model-crosscheck/v1'
SUPPORTING = {'normalized_literal_exact', 'safe_same_word_orthography'}
DIAGNOSTIC_PREFIXES = ('ここから、', '今朝、', '今日、', '見て、', '海の', '私の',
                       'お昼に', '紙に', '池に', 'あの', 'あと', 'この', 'もう', 'たった')

# Exact source/transcript pairs independently read in the first collected part.
# These annotations add no accepted spelling or pronunciation aliases. Every
# category here remains review-only, and they apply only to both exact strings.
_MANUAL_PAIRS = [
    ('この紙に塔を描いてくれる？','紙にとうかいてくれる','difference',
     '원문의 この와 목적격 を가 전사에 없음. 塔(とう)·描いて(かいて) 부분은 읽기가 설명되어도 누락이 남음.'),
    ('タコ。','こう','difference','たこ가 こう로 전사되어 첫 음절·모음 길이가 다름.'),
    ('パパイヤ。','パイア','difference','ぱぱいや의 일부 ぱ와 や 계열 음절이 줄어든 전사.'),
    ('私の新しい絵本の中のカキを見分けられるよ。','新しい絵本の中の柿を見分けられるよ','difference',
     '私の가 누락됨. カキ(굴)/柿(감)는 かき라는 읽기가 겹치지만 뜻은 다르며, 앞부분 누락이 별도로 남음.'),
    ('私のためにお椀を描いてくれる？','私のためにお罠を描いてくれる','difference',
     'お椀(おわん)이 お罠(おわな)로 전사됨. ん/な의 음절 차이를 유지.'),
    ('タツノオトシゴ。','二つの落とし子','difference',
     'たつのおとしご와 ふたつのおとしご는 앞의 ふ가 다름. 같은 어명의 단순 한자 표기로 승인하지 않음.'),
    ('ムシクイを見つけてみて。','くいを見つけてみて','difference','명사 むしくい의 むし가 전사에 없음.'),
    ('ポンチョ。','館長','difference','ぽんちょ와 명사 かんちょう는 첫 음절과 마지막 모음 길이가 다름.'),
    ('キャベツを少し味見してみてください。','少しあにしてみてください','difference',
     'キャベツを가 누락되고 あじみ가 あに로 전사됨. 목적어와 동작의 차이를 각각 유지.'),
    ('私のかばんに絆創膏を入れてください。','私のカバンに絆草稿を入れてください','conditional',
     '원문 絆創膏는 ばんそうこう. 비표준 絆草稿의 전체 독음은 확인되지 않았으므로 글자별 읽기를 원문에 맞춰 선택하지 않음.'),
    ('絵筆。','熱','difference','えふで 대신 熱이라는 다른 명사가 전사됨. 통상 읽기 ねつ는 원문과 다름.'),
    ('最初の授業が始まる直前に、学校でやっと私の青い絵筆が見つかったよ。',
     '最初の授業が始まる直前に学校でやっとわたしの青いカウレが見つかったよ','difference',
     '絵筆(えふで)가 カウレ(かうれ)로 전사됨. 私/わたし의 표기 동등과 별개인 명사 음절 차이.'),
    ('カボチャを少し味見してみて。','かぼちゃを少し示してみて','difference',
     '味見して(あじみして)가 示して(しめして)라는 다른 동작으로 전사됨. カボチャ/かぼちゃ는 같은 표기 관계.'),
    ('タンジェリンを一つ。','リンを一つ','difference','たんじぇりん의 앞부분 たんじぇ가 전사에 없음.'),
    ('私の新しい本の中のオヒョウを見分けられるよ。','私の新しい本の中のお票を見分けられるよ','homophone',
     'オヒョウ(おひょう)와 お+票(ひょう)의 분절음은 겹칠 수 있음. 어명과 표의 의미·억양 일치나 정상 표기임을 승인하지 않음.'),
    ('キジ。','生','conditional','生는 せい/しょう/なま/き 등 여러 읽기가 있음. キジ(きじ)에 맞춰 독음을 만들어내지 않음.'),
    ('深紅。','べ','difference','원문 深紅의 기준 읽기 しんく와 전사 べ의 음절이 다름.'),
    ('朱色。','いろ','difference','朱色(しゅいろ)의 앞부분 しゅ가 전사에 없음.'),
]
MANUAL_REVIEWS = {(source,text):dict(category={'difference':'observed_phoneme_word_or_grammar_difference',
    'conditional':'conditional_reading_or_spelling_review','homophone':'established_homophone_review'}[kind],
    reason_ko=reason,source_sha256=c.job_id('ja',source),transcript_sha256=c.sha(text.encode()),
    scope='Exact source and transcript strings only; no acceptance alias.')
    for source,text,kind,reason in _MANUAL_PAIRS}


def literal_normalized(text):
    """Same literal comparison declared by the pinned Reazon runner; no kana fold."""
    return ''.join(x for x in unicodedata.normalize('NFKC', text).lower() if x.isalnum())


def file_ref(path, raw, pointer):
    return dict(path=str(Path(path)), sha256=c.sha(raw), json_pointer=pointer)


def classify_text(source, text, model, index):
    analysis = t.analyze_attempt(source, dict(text=text, model=model), index)
    literal = literal_normalized(source) == literal_normalized(text)
    omitted_prefix = None
    if not analysis['effective_helper']['equivalent']:
        for prefix in DIAGNOSTIC_PREFIXES:
            if not source.startswith(prefix):continue
            remaining = source[len(prefix):]
            suffix = t.analyze_attempt(remaining, dict(text=text,model=model),index)
            if suffix['effective_helper']['equivalent'] or suffix['homophone_established_reading_match']:
                omitted_prefix = dict(source_fragment=prefix, source_preferred_reading=safe.reading(prefix),
                    remaining_source=remaining, suffix_analysis=suffix,
                    note='Diagnostic deletion only. The omitted prefix remains a source difference; this is never an acceptance rewrite.')
                break
    if literal:
        category = 'normalized_literal_exact'
    elif analysis['effective_helper']['equivalent']:
        category = 'safe_same_word_orthography'
    elif analysis['homophone_established_reading_match']:
        category = 'established_homophone_review'
    elif (analysis['homophone_conditional_reading_match']
          or analysis['uncertain_spelling_rewrite_matches_whole_source']
          or analysis['uncertain_spelling_with_final_lengthening']
          or analysis['uncertain_spelling_with_long_vowel_variant']):
        category = 'conditional_reading_or_spelling_review'
    elif (omitted_prefix or analysis['observed_difference_notes'] or analysis['length_or_ending_evidence']
          or analysis['additional_transcribed_tail']
          or analysis['effective_helper']['kind'] == 'review_final_lengthening'
          or analysis['homophone_with_final_lengthening']):
        category = 'observed_phoneme_word_or_grammar_difference'
    else:
        category = 'unresolved_written_difference'
    manual = MANUAL_REVIEWS.get((source,text))
    if manual and category not in SUPPORTING:
        category = manual['category']
    reasons = []
    for field in ('reviewed_spelling_rules', 'homophone_evidence', 'uncertain_spelling_evidence', 'observed_difference_notes'):
        reasons.extend(e['basis_ko'] for e in analysis[field])
    if analysis['length_or_ending_evidence']:
        reasons.append('모음 길이·어말·분절 차이 또는 표기 가능성을 별도로 보존함. 음성의 길이를 승인하지 않음.')
    if analysis['additional_transcribed_tail']:
        reasons.append('원문 뒤에 추가 전사 내용이 있음. 실제 발화 또는 ASR 환각인지는 확정하지 않음.')
    if omitted_prefix:
        reasons.append('원문 앞의 '+repr(omitted_prefix['source_fragment'])+'가 전사에 없음. 남은 문장만 기존 표기/동음어 규칙으로 일치하며, 누락을 동등 처리하지 않음.')
    if manual:reasons.append(manual['reason_ko'])
    if not reasons:
        reasons.append({
            'normalized_literal_exact': 'NFKC·대소문자·문장부호 정리 뒤 원문 글자열과 일치함. 읽기·억양까지 입증하지는 않음.',
            'safe_same_word_orthography': '기존 안전 helper의 동일 단어 표기/가나 규칙으로 문장 전체가 일치함.',
            'unresolved_written_difference': '현재 등록된 좁은 표기·동음어 규칙으로 문장 전체의 차이를 설명하지 못함.',
        }.get(category, '기존 분류 규칙의 검토 항목이며 실제 녹음의 결함을 확정하지 않음.'))
    return dict(category=category, verbatim_exact=source == text, normalized_literal_exact=literal,
                supports_source_written_form=category in SUPPORTING,
                remaining_source_difference=category not in SUPPORTING,
                lexical_homophone_only=category == 'established_homophone_review',
                reasons_ko=list(dict.fromkeys(reasons)), analysis=analysis, omitted_source_prefix=omitted_prefix,
                exact_pair_manual_review=copy.deepcopy(manual),
                audio_listened=False, pronunciation_defect_confirmed=False, automatic_approval=False)


def compare_bound_row(prior, row, prior_reference, reazon_reference, artifact_pins):
    source = prior['source']
    c.require(row.get('id') == prior['id'] and row.get('source_sha256') == prior['source_sha256']
              and row.get('source') == source and row.get('mp3_sha256') == prior['mp3_sha256'],
              'crosscheck_source_or_audio_changed')
    previous = {}
    for index, attempt in enumerate(prior['attempts']):
        model = attempt['model']
        c.require(model in ('small', 'turbo') and model not in previous, 'crosscheck_prior_models_invalid')
        reference = dict(prior_reference, json_pointer=prior_reference['json_pointer'] + f'/attempts/{index}')
        previous[model] = dict(present=True, text=attempt['text'], transcript_sha256=c.sha(attempt['text'].encode()),
            model=dict(family='Whisper', name=model, revision=attempt['revision']), evidence_file=reference,
            raw_attempt=copy.deepcopy(attempt), classification=classify_text(source, attempt['text'], model, index))
    slots = {name:previous.get(name, dict(present=False, text=None, model=dict(family='Whisper', name=name),
             reason='No executed attempt for this model is present in the collected prior evidence.')) for name in ('small', 'turbo')}
    transcribed = row.get('status') == 'transcribed'
    new_class = classify_text(source, row['text'], 'reazonspeech-k2-v2', 2) if transcribed else dict(
        category='recognition_evidence_unavailable', supports_source_written_form=False,
        remaining_source_difference=True, automatic_approval=False,
        reason='The runner reports an error or deferral; no transcript correspondence is inferred.')
    slots['reazon'] = dict(present=transcribed, execution_status=row.get('status'),
        text=row.get('text'), transcript_sha256=c.sha(row['text'].encode()) if transcribed else None,
        model=copy.deepcopy(row['model']), evidence_file=reazon_reference,
        artifact_refs=[dict(artifact_id=pin['artifact_id'], artifact_sha256=pin['artifact_sha256'],
            run_id=pin['run_id'], source_commit=pin['source_commit'],
            logical_member='results/' + row['key'] + '.reazon.json',
            individual_member_sha256=None,
            note='The collected record supplies the authenticated container SHA and member identity, not a separate raw member-file SHA.')
            for pin in artifact_pins], classification=new_class)
    prior_differences = [name for name, item in previous.items()
                         if item['classification']['remaining_source_difference']]
    prior_support = [name for name, item in previous.items() if item['classification']['supports_source_written_form']]
    support = new_class['supports_source_written_form']
    if support:
        relation = 'reazon_written_support_with_prior_disagreement' if prior_differences else 'reazon_written_support_also_present_earlier'
    elif prior_support:
        relation = 'reazon_difference_despite_prior_written_support'
    else:
        relation = 'no_model_establishes_source_written_equivalence'
    return dict(id=prior['id'], source_sha256=prior['source_sha256'], source=source,
        source_preferred_reading=safe.reading(source),
        source_reading_alternatives=copy.deepcopy(prior['triage'].get('source_reading_alternatives', [])),
        mp3_sha256=row['mp3_sha256'], receipt_sha256=row['receipt_sha256'], mp3_bytes=row.get('mp3_bytes'),
        references=copy.deepcopy(prior.get('references', [])), models=slots,
        actual_transcript_models=sum(item['present'] for item in slots.values()),
        previous_category=prior['triage']['category'], previous_triage=copy.deepcopy(prior['triage']),
        reazon_category=new_class['category'], relation=relation,
        reazon_supports_source_written_form=support,
        prior_supporting_models=prior_support, prior_models_with_differences=prior_differences,
        prior_differences_preserved=True, reazon_difference_preserved=not support,
        review_support_for_retaining_original=support, retention_approved=False,
        original_prior_evidence=copy.deepcopy(prior), original_reazon_evidence=copy.deepcopy(row),
        audio_listened=False, pronunciation_defect_confirmed=False, automatic_approval=False,
        publication_allowed=False)


def crosscheck(reazon_path, triage_path, request_path, output_path, manuscript_path=None):
    paths = [Path(p) for p in (reazon_path, triage_path, request_path)]
    raw = [p.read_bytes() for p in paths]
    report, prior_report, request = [json.loads(value) for value in raw]
    manuscript = Path(manuscript_path) if manuscript_path else ROOT/'reviewed-sentences.json'
    manuscript_raw = manuscript.read_bytes()
    c.require(c.sha(manuscript_raw) == safe.EXPECTED_MANUSCRIPT_SHA256, 'crosscheck_manuscript_changed')
    sources = {c.job_id('ja', row['ja']):row['ja'] for row in json.loads(manuscript_raw)}
    c.require(report.get('schema') == 'chagok-ja-followup-collection/v1'
              and request.get('schema') == 'chagok-ja-followup-request/v1'
              and report.get('request_sha256') == c.sha(raw[2])
              and request.get('reviewed_input_sha256') == c.sha(manuscript_raw), 'crosscheck_request_binding_invalid')
    for flag, expected in dict(additional_evidence_only=True, automatic_approval=False,
                              publication_allowed=False, synthesize=False, publish_audio=False, deploy=False).items():
        c.require(report.get(flag) is expected and request.get(flag) is expected, 'crosscheck_action_boundary_changed')
    for field in ('version', 'repository', 'request_id', 'corpus_sha256', 'sentences_sha256',
                  'script_sha256', 'model', 'runtime', 'runtime_wheel_sha256', 'settings'):
        c.require(report.get(field) == request.get(field), 'crosscheck_collection_identity_changed:' + field)
    c.require(request['model']['repo'] == 'reazon-research/reazonspeech-k2-v2'
              and request['settings']['expected_text_prompt'] is False, 'crosscheck_independent_model_invalid')
    prior_rows = prior_report['results']; rows = report['results']; cases = request['cases']
    prior = {row['id']:(index,row) for index,row in enumerate(prior_rows)}
    case_map = {row['id']:row for row in cases}
    c.require(len(prior) == len(prior_rows) and len(case_map) == len(cases)
              and set(case_map) == set(prior) and report.get('expected') == len(cases), 'crosscheck_scope_changed')
    artifacts = {pin['artifact_id']:pin for pin in report['artifacts']}
    c.require(len(artifacts) == len(report['artifacts']), 'crosscheck_duplicate_artifact')
    out = []; seen = set()
    for index, row in enumerate(rows):
        ident = row.get('id'); key = row.get('key')
        c.require(ident in prior and ident in sources and ident not in seen
                  and key == ident + '--original' and row.get('input_kind') == 'original'
                  and row.get('candidate_seed') is None and row.get('candidate_artifact') is None,
                  'crosscheck_duplicate_or_nonoriginal_evidence')
        seen.add(ident); prior_index, old = prior[ident]
        c.require(row.get('schema') == 'chagok-ja-followup-result/v1' and row.get('language') == 'ja'
                  and row.get('source') == sources[ident] and old.get('source') == sources[ident]
                  and row.get('source_sha256') == old.get('source_sha256') == ident,
                  'crosscheck_source_not_in_frozen_course')
        for field in ('mp3_sha256', 'receipt_sha256'):
            c.require(c.HASH.fullmatch(row.get(field,''))
                      and row[field] == case_map[ident]['original'][field], 'crosscheck_audio_receipt_pin_changed')
        for field in ('request_sha256', 'script_sha256', 'model', 'runtime', 'settings'):
            c.require(row.get(field) == report.get(field), 'crosscheck_result_identity_changed:' + field)
        c.require(row.get('prompt_used') is False and row.get('automatic_approval') is False,
                  'crosscheck_result_prompt_or_approval_changed')
        ids = row.get('evidence_artifact_ids')
        c.require(isinstance(ids,list) and ids and len(ids) == len(set(ids)) and set(ids) <= set(artifacts),
                  'crosscheck_artifact_reference_invalid')
        pins = [artifacts[x] for x in ids]
        c.require(any(pin.get('prepared_sha256') == row.get('prepared_sha256') for pin in pins)
                  and all(c.HASH.fullmatch(pin.get('artifact_sha256','')) for pin in pins),
                  'crosscheck_prepared_or_artifact_pin_changed')
        if row.get('status') == 'transcribed':
            c.require(row.get('model_executed') is True and isinstance(row.get('text'),str)
                      and row.get('exact_normalized') is (literal_normalized(row['source']) == literal_normalized(row['text'])),
                      'crosscheck_transcript_status_changed')
        else:
            c.require(row.get('status') in ('error','deferred_over_30_seconds'), 'crosscheck_result_status_unknown')
        out.append(compare_bound_row(old, row, file_ref(paths[1],raw[1],f'/results/{prior_index}'),
                    file_ref(paths[0],raw[0],f'/results/{index}'), pins))
    out.sort(key=lambda row:(row.get('references',[{}])[0].get('day',999), row.get('references',[{}])[0].get('level',99),row['id']))
    statuses = dict(collections.Counter(row['status'] for row in rows))
    missing = sorted(set(case_map)-seen)
    c.require(report.get('recorded') == len(rows) and report.get('statuses') == statuses
              and report.get('recognized') == statuses.get('transcribed',0)
              and report.get('normalized_exact') == sum(row.get('exact_normalized') is True for row in rows)
              and report.get('normalized_different') == sum(row.get('exact_normalized') is False for row in rows)
              and report.get('missing_ids') == missing
              and report.get('complete') is (statuses.get('transcribed',0) == len(cases)),
              'crosscheck_collection_coverage_inconsistent')
    counts = dict(collections.Counter(row['reazon_category'] for row in out))
    value = dict(schema=VERSION, input_refs=dict(reazon=file_ref(paths[0],raw[0],''),
        prior_triage=file_ref(paths[1],raw[1],''),request=file_ref(paths[2],raw[2],''),
        manuscript=file_ref(manuscript,manuscript_raw,'')),
        crosscheck_script_sha256=c.sha(Path(__file__).read_bytes()),
        triage_rules_sha256=c.sha((ROOT/'asr-ja-triage.py').read_bytes()),
        reading_helper_sha256=c.sha((ROOT/'asr-japanese-reading.py').read_bytes()),
        expected=len(cases), compared_rows=len(out), missing_reazon_ids=sorted(set(case_map)-seen),
        collection_complete=report.get('complete'), counts=counts,
        relation_counts=dict(collections.Counter(row['relation'] for row in out)),
        actual_transcript_model_counts=dict(collections.Counter(str(row['actual_transcript_models']) for row in out)),
        reazon_written_support_rows=sum(row['reazon_supports_source_written_form'] for row in out),
        previous_regeneration_candidates_with_reazon_written_support=sum(row['previous_category']=='regeneration_candidate_pending_audio'
            and row['reazon_supports_source_written_form'] for row in out),
        source_and_audio_pins_compared=True, audio_bytes_rechecked=False, raw_asr_member_files_rechecked=False,
        verification_boundary=report.get('verification_boundary'),
        policy=[
            'Each transcript is compared separately; a safer earlier model never hides a Reazon difference, and a Reazon match never deletes earlier differences.',
            'Normalized literal exactness removes punctuation/spacing and applies NFKC/lowercase only; kana/kanji spellings use the existing narrow helper/rules.',
            'Homophones, conditional readings, long vowels, particles and omitted/added words are review evidence, not blanket approval.',
            'Missing turbo attempts are not invented. A third model family does not imply that three transcripts exist for every clip.',
            'File references hash the actual collected JSON files. Artifact references preserve authenticated container hashes; absent individual member hashes are not fabricated.',
            'Written correspondence may support explicit review of retaining an original. It does not approve retention, certify recorded pronunciation/pitch, or change publication gates.',
        ],
        audio_listened=False, pronunciation_defects_confirmed=0, automatic_approval=False,
        retention_approved=False, publication_allowed=False, results=out)
    c.write_json(output_path,value)
    print(json.dumps({key:value[key] for key in ('expected','compared_rows','counts','relation_counts',
        'actual_transcript_model_counts','reazon_written_support_rows','previous_regeneration_candidates_with_reazon_written_support')},ensure_ascii=False))
    return value


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--reazon',default=str(ROOT/'asr-ja-followup-collected/summary.json'))
    p.add_argument('--triage',default=str(ROOT/'asr-reuse-ja-triage.json'))
    p.add_argument('--request',default=str(ROOT/'asr-ja-followup-request.json'))
    p.add_argument('--output',default=str(ROOT/'asr-ja-crosscheck.json'))
    p.add_argument('--manuscript')
    a=p.parse_args();crosscheck(a.reazon,a.triage,a.request,a.output,a.manuscript)


if __name__=='__main__':main()
