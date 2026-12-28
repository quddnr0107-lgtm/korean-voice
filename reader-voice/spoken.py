"""화면 글 → 소리로 낼 글. 화면 글은 바꾸지 않는다."""
import re
NATIVE = {1: '한', 2: '두', 3: '세', 4: '네', 5: '다섯', 6: '여섯', 7: '일곱', 8: '여덟', 9: '아홉', 10: '열'}
def sentences(t): return [x for x in re.split(r'(?<=[.!?])["\'’”)]*\s+', t.strip()) if re.search('[가-힣]', x)]
UNIT = '명|대|개|자루|권|부|통|벌|곳|가지|번'
def native_list(m):
    # 「각각 2·1·7대」는 이, 일, 일곱 대가 아니라 두 대, 한 대, 일곱 대로 읽는다
    n = [int(x) for x in re.split('[·ㆍ]', m[1])]
    return ', '.join(f'{NATIVE[x]} {m[2]}' for x in n) if all(1 <= x <= 10 for x in n) else m[0]
def say(t, norm):
    t = re.sub(r'F\s?\+\s?(\d)\s?[~∼]\s?F\s?\+\s?(\d)년', r'에프 플러스 \1년에서 에프 플러스 \2년', t); t = re.sub(r'F\s?\+\s?(\d)년', r'에프 플러스 \1년', t)
    t = t.replace('P-999K', '피 구구구 케이').replace('감염증-19', '감염증 19'); t = re.sub(r'(?<=[가-힣])\s*→\s*(?=[가-힣])', '에서 ', t); t = re.sub(r'(?<=[가-힣])\s*[~∼]\s*(?=[가-힣])', '에서 ', t)
    t = re.sub(r'×(?=[는은표가])', '엑스', t); t = re.sub(r'○(?=[는은표가])', '동그라미', t)
    t = re.sub(rf'(?<![\d.,제])(\d{{1,2}}(?:[·ㆍ]\d{{1,2}})+)\s?({UNIT})(?=[와과를을이가씩의입인로은는,.\s]|$)', native_list, t)
    t = re.sub('\\(([\u4e00-\u9fff\uf900-\ufaff\\s,·ㆍ]+)\\)', '', t)
    t = re.sub(r'(?<![가-힣])((?:[시도군구읍면동][·ㆍ])+[시도군구읍면동])(?=[가-힣\s,.)]|$)', lambda m: re.sub('[·ㆍ]', '', m[1]), t)
    t = re.sub(r'(?<![\d.,제])(10|[1-9])\s?(부|권|통|벌|켤레)(?=[를을이가씩와과,.\s]|$)', lambda m: NATIVE[int(m[1])] + ' ' + m[2], t)
    t = re.sub(r'\s*[~∼]\s*(?=\d)', '에서 ', t); t = re.sub(r'[‘’“”"\'「」『』]', '', t); t = re.sub(r'\s*\(\s*', ', ', t); t = re.sub(r'\s*\)\s*(?=[가-힣])', ' ', t).replace(')', '')
    t = norm(t)[0]
    t = re.sub(r'\s*[ㆍ·]\s*', ', ', t); t = re.sub(r'\s+([,.])', r'\1', t); t = re.sub(r',(\s*,)+', ',', t)
    return re.sub(r'\s+', ' ', t).strip()
