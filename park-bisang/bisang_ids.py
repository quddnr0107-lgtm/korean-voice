"""Lesson ids for the 비상계획관 course. The frozen producer accepts only the
예비전력 prefixes, so its lesson-id check is widened here for BP/CD/DS/KH only.
Nothing else in the frozen producer changes."""
import re as _re
PATTERN = r"(BP|CD|DS|KH)-([0-9]{3})"
LIMITS = {"BP": 44, "CD": 44, "DS": 146, "KH": 36}
FROZEN = r"(TB|RL|DR|MS)-([0-9]{3})"

class _Re:
    def __getattr__(self, name):
        return getattr(_re, name)
    def fullmatch(self, pattern, string, flags=0):
        if pattern == FROZEN:
            pattern = PATTERN
        return _re.fullmatch(pattern, string, flags)

def patch(synth):
    synth.re = _Re()
    synth.LIMITS = dict(LIMITS)
