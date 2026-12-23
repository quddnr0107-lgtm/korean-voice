"""Speech-only spellings for the Park Sojeong voice. Screen scripts stay as written;
only the text read aloud changes. Every rule must match at least once."""
import re
RULES = {
 'SE-012': [('실무Ⅰ', '실무 일'), ('실무Ⅱ', '실무 이')],
 'CG-010': [('ACCREDITED POLICE', '어크레디티드 폴리스')],
 'GH-006': [('MI6', '엠아이육'), ('MI5', '엠아이오'), ('GSG-9', '지에스지 나인'), ('KNP-868', '케이엔피 팔육팔')],
}
REGEX = {
 'GH-007': [(r'(?<![A-Za-z])a(?![A-Za-z])', '에이'), (r'(?<![A-Za-z])b(?![A-Za-z])', '비')],
}
def speech(lesson, text):
    for old, new in RULES.get(lesson, []):
        if old not in text: raise ValueError('speech rule unused')
        text = text.replace(old, new)
    for pat, new in REGEX.get(lesson, []):
        text, n = re.subn(pat, new, text)
        if not n: raise ValueError('speech rule unused')
    return text
