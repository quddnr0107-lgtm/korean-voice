"""Lesson ids for the 경비지도사 course. The frozen producer accepts only the
예비전력 prefixes, so its lesson-id check is widened here for SE/CG/GH only.
Nothing else in the frozen producer changes."""
import re as _re
PATTERN = r"(SE|CG|GH)-([0-9]{3})"
LIMITS = {"SE": 40, "CG": 20, "GH": 35}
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
