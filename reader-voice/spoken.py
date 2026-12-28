"""화면 글 → 소리로 낼 글. 화면 글은 바꾸지 않는다."""
import re
NATIVE = {1: '한', 2: '두', 3: '세', 4: '네', 5: '다섯', 6: '여섯', 7: '일곱', 8: '여덟', 9: '아홉', 10: '열'}
def sentences(t): return [x for x in re.split(r'(?<=[.!?])["\'’”)]*\s+', t.strip()) if re.search('[가-힣]', x)]
def say(t, norm):
    t = re.sub('\\(([\u4e00-\u9fff\uf900-\ufaff\\s,·ㆍ]+)\\)', '', t)
    t = re.sub(r'(?<![가-힣])((?:[시도군구읍면동][·ㆍ])+[시도군구읍면동])(?=[가-힣\s,.)]|$)', lambda m: re.sub('[·ㆍ]', '', m[1]), t)
    t = re.sub(r'(?<![\d.,제])(10|[1-9])\s?(부|권|통|벌|켤레)(?=[를을이가씩와과,.\s]|$)', lambda m: NATIVE[int(m[1])] + ' ' + m[2], t)
    t = re.sub(r'\s*[~∼]\s*(?=\d)', '에서 ', t); t = re.sub(r'[‘’“”"\'「」『』]', '', t); t = re.sub(r'\s*\(\s*', ', ', t); t = re.sub(r'\s*\)\s*(?=[가-힣])', ' ', t).replace(')', '')
    t = norm(t)[0]
    t = re.sub(r'\s*[ㆍ·]\s*', ', ', t); t = re.sub(r'\s+([,.])', r'\1', t); t = re.sub(r',(\s*,)+', ',', t)
    return re.sub(r'\s+', ' ', t).strip()
