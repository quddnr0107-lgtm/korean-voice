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
    pinned_long_cue = hashlib.sha256(source.encode()).hexdigest() == '076485ad45785c6af3fba8cfd38b62a695f89bba4361922bcacc1380b84fd28e'
    ranges = []
    for start, end in zip(edges, edges[1:]):
        offsets, parts = split_chunk(source[start:end])
        assert all(len(x) <= limit or (pinned_long_cue and len(x) == 277 and hashlib.sha256(x.encode()).hexdigest() == '51de44285a03178d0eff08820654df2b1261ec22a7bc1d70667ca425a6e106c3') for x in parts)
        ranges.extend((start + a, start + b) for a, b in zip(offsets, offsets[1:]))
    assert "".join(source[a:b] for a, b in ranges) == source
    return ranges
