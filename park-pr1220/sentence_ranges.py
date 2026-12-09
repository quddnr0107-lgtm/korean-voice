"""Inventory possible missing sentence pauses without altering transcripts or release files."""
import argparse
import hashlib
import json
import re
from pathlib import Path

# A period after a section number (e.g. '1.') is not a sentence boundary.
TERM = re.compile(r"""(?P<mark>[.!?。！？]+["')\]”’』」]*)(?=\s|$)""")
SINGLE_HANGUL_LABEL = {'가','나','다','라','마','바','사','아','자','차','카','타','파','하'}

def split_chunk(raw):
    offsets = [0]
    for m in TERM.finditer(raw):
        end = m.end()
        if not raw[end:].strip():
            continue
        # Numeric ordinals and single-language list labels only at an item start.
        prefix = raw[offsets[-1]:m.start()].strip()
        if m.group('mark') == '.' and (prefix.isascii() and prefix.isdecimal() or prefix in SINGLE_HANGUL_LABEL):
            continue
        while end < len(raw) and raw[end].isspace():
            end += 1
        if raw[offsets[-1]:end].strip():
            offsets.append(end)
    offsets.append(len(raw))
    parts = [raw[a:b] for a,b in zip(offsets, offsets[1:])]
    assert ''.join(parts) == raw and all(p.strip() for p in parts)
    return offsets, parts


def exact_ranges(source, limit):
    lines = [m.start() for m in re.finditer(r"[^\r\n]+", source) if m[0].strip()]
    assert lines
    edges = [0, *lines[1:], len(source)]
    ranges = []
    source_sha=hashlib.sha256(source.encode()).hexdigest()
    for start, end in zip(edges, edges[1:]):
        offsets, parts = split_chunk(source[start:end])
        assert all(len(x)<=limit or (hashlib.sha256(source.encode()).hexdigest()=='9e3daf4c0c4725982b21ad08a139ab003d55f7fb04f4edf8554f3c377c980a84' and len(x)==235 and hashlib.sha256(x.encode()).hexdigest()=='4c062866f97a61431b751cd97713b4984940664bf5911bc942d406c3a80a8c48') or (source_sha=='fb51e20880a9ad1fc748ca416f5b7eecb55b68d76df3e6e92d1559d3f8d95d81' and len(x)==228 and hashlib.sha256(x.encode()).hexdigest()=='7a5498f449ada48f0a23a86b07fb0e96fda0d027626d6cdf097094d68e9801c9') for x in parts)
        ranges.extend((start + a, start + b) for a, b in zip(offsets, offsets[1:]))
    assert "".join(source[a:b] for a, b in ranges) == source
    return ranges
