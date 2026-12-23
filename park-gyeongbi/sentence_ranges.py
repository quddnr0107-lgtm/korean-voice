"""Sentence ranges for Park Sojeong lessons. Every character is preserved.
A sentence is one chunk. Only a sentence longer than WHOLE characters is cut
further, at the frozen recipe's clause boundaries."""
import hashlib, json, re
from pathlib import Path

TERM = re.compile(r"""(?P<mark>[.!?。！？]+["')\]”’』」]*)(?=\s|$)""")
SINGLE_HANGUL_LABEL = {'가','나','다','라','마','바','사','아','자','차','카','타','파','하'}
CLAUSE = re.compile(r"[.!?。！？][\"')\]”’』」]*[ \t]*(?=\s|$)|[,，、;；:：][ \t]+")
WHOLE = 260
_OV = Path(__file__).with_name('overrides.json')
OVERRIDES = json.loads(_OV.read_text()) if _OV.exists() else {}

def split_chunk(raw):
    offsets = [0]
    for m in TERM.finditer(raw):
        end = m.end()
        if not raw[end:].strip():
            continue
        prefix = raw[offsets[-1]:m.start()].strip().lstrip('「『"\'(“‘[')
        if m.group('mark') == '.' and (prefix.isascii() and prefix.isdecimal() or prefix in SINGLE_HANGUL_LABEL):
            continue
        while end < len(raw) and raw[end].isspace():
            end += 1
        if raw[offsets[-1]:end].strip():
            offsets.append(end)
    offsets.append(len(raw))
    parts = [raw[a:b] for a, b in zip(offsets, offsets[1:])]
    assert ''.join(parts) == raw and all(p.strip() for p in parts)
    return offsets, parts

def clause_ranges(text, limit):
    start, end, out = 0, len(text), []
    cuts = [m.end() for m in CLAUSE.finditer(text)] + [end]
    while end - start > limit:
        candidates = [c for c in cuts if start < c <= start + limit and text[start:c].strip()]
        assert candidates, 'clause_exceeds_chunk_limit'
        cut = max(candidates)
        out.append((start, cut))
        start = cut
    if text[start:end].strip():
        out.append((start, end))
    elif out:
        out[-1] = (out[-1][0], end)
    return out

def exact_ranges(source, limit):
    ov = OVERRIDES.get(hashlib.sha256(source.encode()).hexdigest(), {})
    whole, limit = ov.get('whole', WHOLE), ov.get('limit', limit)
    lines = [m.start() for m in re.finditer(r"[^\r\n]+", source) if m[0].strip()]
    assert lines
    edges = [0, *lines[1:], len(source)]
    ranges = []
    for a, b in zip(edges, edges[1:]):
        offsets, _ = split_chunk(source[a:b])
        for o1, o2 in zip(offsets, offsets[1:]):
            s, e = a + o1, a + o2
            if e - s <= whole:
                ranges.append((s, e))
            else:
                ranges.extend((s + x, s + y) for x, y in clause_ranges(source[s:e], limit))
    assert ''.join(source[x:y] for x, y in ranges) == source
    return ranges
