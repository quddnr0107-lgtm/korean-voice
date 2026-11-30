"""Conservative reading checks for the fixed Chagok Japanese manuscript.

This checks written/phonetic compatibility, never semantic or pitch-accent accuracy.
No general dictionary reading is used to auto-accept a transcript. Each source token
is matched against its exact spelling, a declared course reading, or a reviewed
orthographic alias. Unknown kanji stay literal and cannot gain a guessed reading.

`verifyequivalent` accepts only exact/script/declared-orthography equivalents.
`classify` also identifies a small, separate set of reviewable ASR homophones and
sentence-final lengthening. Those remain false by default and require an explicit
adjudication bound to the audio SHA in the caller. Long vowels, small kana, voicing,
negation, counters, particles, and endings are never globally erased or relaxed.
"""
from __future__ import annotations
from functools import lru_cache
import re
import unicodedata

VERSION = 'chagok-ja-safe-reading/v1'
EXPECTED_MANUSCRIPT_SHA256 = 'bf2b23f8b5daa1fe0b31837d379af46ff9c40de606b713f5a97e83d37a132b5c'
KANJI = re.compile(r'[\u3400-\u9fff\uf900-\ufaff々]')

# Independently authored readings for the actual course, not dictionary guesses.
# Longest matching source token wins. Alternative readings are only listed when
# both are ordinary readings of the same word in the actual course context.
_READINGS_TEXT = '''
今日は|きょうは
今日|きょう
今朝|けさ
明日|あした|あす
今|いま
朝|あさ
昼|ひる
夕|ゆう
ご飯|ごはん
一つ|ひとつ
一回|いっかい
一羽|いちわ
一番|いちばん
一緒|いっしょ
世界中|せかいじゅう
お母さん|おかあさん
助け|たすけ
少し|すこし
冷たい|つめたい
飲んで|のんで
必要|ひつよう
貸して|かして
探して|さがして
分からない|わからない
分かる|わかる
分けて|わけて
道|みち
帰り道|かえりみち
帰る|かえる
戻る|もどる
教えて|おしえて
出かける|でかける
出る|でる
前|まえ
練習|れんしゅう
家族|かぞく
泊まった|とまった
泊まって|とまって
持って|もって
見分けられる|みわけられる
見つかった|みつかった
見つけた|みつけた
見つけて|みつけて
見える|みえる
見て|みて
見る|みる
動いて|うごいて
静か|しずか
高い|たかい
背|せ
向こう|むこう
外|そと
木|き
描いて|かいて|えがいて
描く|かく|えがく
私専用|わたしせんよう
私|わたし
君|きみ
間|あいだ
食べ|たべ
終わったら|おわったら
思って|おもって
味見|あじみ
自分|じぶん
学校|がっこう
授業|じゅぎょう
最初|さいしょ
始まる|はじまる
直前|ちょくぜん
近く|ちかく
大きな|おおきな
紹介|しょうかい
中|なか
鳥|とり
行って|いって
選んで|えらんで
選ぶ|えらぶ
好き|すき
気に入って|きにいって
次|つぎ
塗ろう|ぬろう
塗って|ぬって
用意|ようい
代わり|かわり
入れて|いれて
小さな|ちいさな
生き物|いきもの
海|うみ
新しい|あたらしい
本|ほん
片足|かたあし
跳ぶ|とぶ
跳んで|とんで
走る|はしる
走って|はしって
歩く|あるく
歩いて|あるいて
踊る|おどる
踊って|おどって
行進|こうしん
回る|まわる
回って|まわって
伸び|のび
手|て
振り向く|ふりむく
振り向いて|ふりむいて
振る|ふる
振って|ふって
笑う|わらう
笑って|わらって
歌う|うたう
歌って|うたって
鼻歌|はなうた
泳ぐ|およぐ
泳いで|およいで
登る|のぼる
登って|のぼって
乗る|のる
乗って|のって
滑る|すべる
滑って|すべって
転がる|ころがる
転がって|ころがって
蹴る|ける
蹴って|けって
投げる|なげる
投げて|なげて
受け取る|うけとる
受け取って|うけとって
つま先|つまさき
桃|もも
梨|なし
柿|かき
船|ふね
お城|おしろ
塔|とう
家|いえ
橋|はし
電車|でんしゃ
飛行機|ひこうき
風船|ふうせん
王冠|おうかん
椅子|いす
お椀|おわん
お皿|おさら
時計|とけい
靴下|くつした
靴|くつ
帽子|ぼうし
手袋|てぶくろ
指輪|ゆびわ
豆腐|とうふ
ほうれん草|ほうれんそう
鉛筆削り|えんぴつけずり
鉛筆|えんぴつ
定規|じょうぎ
消しゴム|けしごむ
筆|ふで
封筒|ふうとう
日記帳|にっきちょう
メモ帳|めもちょう
蛍光ペン|けいこうぺん
電卓|でんたく
絵筆|えふで
磁石|じしゃく
地図|ちず
図表|ずひょう
七面鳥|しちめんちょう
公園|こうえん
図書館|としょかん
パン屋|ぱんや
博物館|はくぶつかん
動物園|どうぶつえん
水族館|すいぞくかん
海辺|うみべ
湖|みずうみ
遊び場|あそびば
庭|にわ
市場|いちば
農場|のうじょう
駅|えき
港|みなと
空港|くうこう
劇場|げきじょう
体育館|たいいくかん
スケート場|すけーとじょう
本屋|ほんや
キャンプ場|きゃんぷじょう
滝|たき
池|いけ
桟橋|さんばし
広場|ひろば
船着き場|ふなつきば
赤茶色|あかちゃいろ
赤|あか
青緑色|あおみどりいろ
青銅色|せいどうしょく
青|あお
緑|みどり
黄色|きいろ
紫|むらさき
茶色|ちゃいろ
灰色|はいいろ
白|しろ
黒|くろ
金色|きんいろ|こんじき
銀色|ぎんいろ
藍色|あいいろ
紺色|こんいろ
桃色|ももいろ
象牙色|ぞうげいろ
銅色|どうしょく|あかがねいろ
深紅|しんく
朱色|しゅいろ
色|いろ
水筒|すいとう
水着|みずぎ
歯ブラシ|はぶらし
傘|かさ
毛布|もうふ
枕|まくら
財布|さいふ
携帯電話|けいたいでんわ
充電器|じゅうでんき
懐中電灯|かいちゅうでんとう
笛|ふえ
方位磁針|ほういじしん
絆創膏|ばんそうこう
鍵|かぎ
腕時計|うでどけい
二枚貝|にまいがい
ムール貝|むーるがい
水|みず
紙|かみ
絵本|えほん
絵|え
空|そら
'''
READINGS = {parts[0]: tuple(parts[1:]) for line in _READINGS_TEXT.strip().splitlines()
            if (parts := line.split('|'))}

# Explicitly known spellings of the SAME course word. No synonym substitution.
# Ambiguous homophones such as 橋/箸, 梨/無し, 紙/神/髪 are not present here.
_ALIASES_TEXT = '''
一つ|1つ
一回|1回
一羽|1羽
一番|1番
世界中|世界じゅう
ご飯|ごはん|御飯
お母さん|おかあさん
かばん|鞄
ください|下さい
もらえ|貰え
いる|居る
ある|有る|在る
ここ|此処
そこ|其処
あそこ|彼処
りんご|林檎
あんず|杏
いちじく|無花果
ぶどう|葡萄
いちご|苺|莓
ざくろ|柘榴|石榴
キツネ|狐
クマ|熊
オオカミ|狼
フクロウ|梟
ウサギ|兎
リス|栗鼠
シカ|鹿
アライグマ|洗い熊|洗熊
カワウソ|川獺|獺
アナグマ|穴熊
ハリネズミ|針鼠
モグラ|土竜
コウモリ|蝙蝠
ネズミ|鼠
オオヤマネコ|大山猫
ノウサギ|野兎|野うさぎ
イタチ|鼬
ヤマアラシ|山嵐|山荒
シマリス|縞リス|縞栗鼠
ハタネズミ|畑鼠|畑ネズミ
トガリネズミ|尖りネズミ|尖り鼠
たこ|凧
タコ|蛸
はちみつ|蜂蜜
おかゆ|お粥
ほうれん草|ほうれんそう|菠薐草|法蓮草
とうもろこし|玉蜀黍
カボチャ|南瓜
ショウガ|生姜|生薑
ニンニク|大蒜
はがき|葉書|葉書き
しおり|栞
コマドリ|駒鳥
スズメ|雀
ハクチョウ|白鳥
ガチョウ|鵞鳥|鵝鳥
カモ|鴨
カモメ|鴎|鷗
ワシ|鷲
タカ|鷹
ハヤブサ|隼
サギ|鷺
ツル|鶴
コウノトリ|鸛
オウム|鸚鵡
ハト|鳩
キジバト|雉鳩
カラス|烏|鴉
ワタリガラス|渡りガラス|渡り烏|渡り鴉
ツグミ|鶫
ムシクイ|虫食い|虫喰い
ミソサザイ|鷦鷯
ツバメ|燕
アマツバメ|雨燕
オオハシ|大嘴
クジャク|孔雀
ウズラ|鶉
キジ|雉
はう|這う
はって|這って
うなずく|頷く
うなずいて|頷いて
ほほえむ|微笑む
ほほえんで|微笑んで
まばたき|瞬き
まばたきする|瞬きする
おじぎ|お辞儀
おじぎする|お辞儀する
たたく|叩く
たたいて|叩いて
見つかった|見付かった
見つけた|見付けた
見つけて|見付けて
クジラ|鯨
イルカ|海豚
サメ|鮫
カメ|亀
アザラシ|海豹
セイウチ|海象
イカ|烏賊
カニ|蟹
カキ|牡蠣
ホタテ|帆立
エビ|海老|蝦
クルマエビ|車海老|車エビ
クラゲ|海月|水母
ヒトデ|海星
タツノオトシゴ|竜の落とし子|龍の落とし子
アカエイ|赤エイ
ウナギ|鰻
マグロ|鮪
タラ|鱈
サケ|鮭
ニシン|鰊|鯡
イワシ|鰯
カタクチイワシ|片口鰯|片口イワシ
カレイ|鰈
メカジキ|目梶木
マカジキ|真梶木
オニカマス|鬼魳
'''
ALIASES = {parts[0]: tuple(parts[1:]) for line in _ALIASES_TEXT.strip().splitlines()
           if (parts := line.split('|'))}

# These are NOT promoted by verifyequivalent(). They explain ASR homographs whose
# phonemes can fit the source. Their spelling changes lexical meaning or category.
REVIEW_HOMOPHONES = {
    '描いて': ('書いて',),
    '描く': ('書く',),
    '一羽': ('1話', '一話'),
    'はって': ('貼って', '張って'),
}


def _clean(text: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFKC', text) if c.isalnum())


def _kana(text: str) -> str:
    # Full-size/small kana distinctions and the long-vowel mark remain intact.
    return ''.join(chr(ord(c) - 0x60) if '\u30a1' <= c <= '\u30f6' else c for c in text)


def normalized(text: str) -> str:
    return _kana(_clean(text))


# Complete kana vocabulary prevents a known animal alias from matching a prefix of another word (e.g. カメ inside カメラ).
_KANA_COURSE_WORDS = ['あんず', 'いちご', 'いちじく', 'うちわ', 'うなずく', 'おかゆ', 'おじぎする', 'くし', 'さくらんぼ', 'ざくろ', 'しおり', 'たこ', 'とうもろこし', 'はう', 'はがき', 'はちみつ', 'ぶどう', 'ほほえむ', 'まばたきする', 'りんご', 'アカエイ', 'アザラシ', 'アナグマ', 'アボカド', 'アマツバメ', 'アライグマ', 'イカ', 'イタチ', 'イルカ', 'イワシ', 'イーゼル', 'ウサギ', 'ウズラ', 'ウナギ', 'エビ', 'オウム', 'オオカミ', 'オオハシ', 'オオヤマネコ', 'オコジョ', 'オニカマス', 'オヒョウ', 'オポッサム', 'オレンジ', 'オートミール', 'カキ', 'カタクチイワシ', 'カップ', 'カニ', 'カフェ', 'カボチャ', 'カメ', 'カメラ', 'カモ', 'カモメ', 'カラス', 'カレイ', 'カレンダー', 'カワウソ', 'カワセミ', 'ガチョウ', 'キウイ', 'キジ', 'キジバト', 'キツネ', 'キヌア', 'キャベツ', 'クジャク', 'クジラ', 'クスクス', 'クズリ', 'クマ', 'クラゲ', 'クランベリー', 'クリップボード', 'クルマエビ', 'クレメンティン', 'クレヨン', 'グアバ', 'グレープフルーツ', 'ケール', 'コウノトリ', 'コウモリ', 'ココナッツ', 'コマドリ', 'コヨーテ', 'コンパス', 'コート', 'サギ', 'サケ', 'サメ', 'サルサソース', 'シカ', 'シマリス', 'シャツ', 'ショウガ', 'ショッピングモール', 'シリアル', 'シール', 'ジャケット', 'ジャム', 'ジャンプする', 'ジョギングする', 'スカンク', 'スカート', 'スキップする', 'スキーをする', 'スケッチブック', 'スケートをする', 'スズメ', 'スタジアム', 'スタンプ', 'ステンシル', 'スプーン', 'スープ', 'セイウチ', 'セロリ', 'セーター', 'タオル', 'タカ', 'タコ', 'タツノオトシゴ', 'タラ', 'タンジェリン', 'ターコイズブルー', 'チケット', 'チョコレート', 'チーズ', 'ツグミ', 'ツバメ', 'ツル', 'テーブル', 'デーツ', 'トガリネズミ', 'トラック', 'トースト', 'ニシツノメドリ', 'ニシン', 'ニンニク', 'ネクタリン', 'ネズミ', 'ネックレス', 'ノウサギ', 'ノート', 'ハクチョウ', 'ハタネズミ', 'ハト', 'ハヤブサ', 'ハリネズミ', 'バイソン', 'バインダー', 'バジル', 'バス', 'バター', 'バナナ', 'パイナップル', 'パスタ', 'パスポート', 'パセリ', 'パドルでこぐ', 'パパイヤ', 'パン', 'ヒトデ', 'ビーバー', 'ピューマ', 'ピンク', 'ファイル', 'フィンチ', 'フォーク', 'フクロウ', 'フムス', 'フラミンゴ', 'ブラックベリー', 'ブルーベリー', 'ブレスレット', 'ブロッコリー', 'ブーツ', 'プラム', 'プリン', 'プール', 'ヘラジカ', 'ベスト', 'ベージュ', 'ペリカン', 'ペン', 'ペンギン', 'ホタテ', 'ホチキス', 'ホテル', 'ボブキャット', 'ポスター', 'ポップコーン', 'ポンチョ', 'ポーチ', 'マカジキ', 'マグロ', 'マスク', 'マゼンタ', 'マフラー', 'マンゴー', 'マンタ', 'マンダリン', 'マーカー', 'マーモット', 'ミソサザイ', 'ムシクイ', 'メカジキ', 'メロン', 'モグラ', 'ヤマアラシ', 'ヨーグルト', 'ライム', 'ラズベリー', 'ラベル', 'ランプ', 'リス', 'レインコート', 'レストラン', 'レタス', 'レモン', 'ロケット', 'ロブスター', 'ロープ', 'ワシ', 'ワタリガラス', 'ワピチ', 'ワンピース']
for _word in _KANA_COURSE_WORDS:
    READINGS.setdefault(_word, (normalized(_word),))

# Known kana-only course tokens need no independent reading entry.
for _word in ALIASES:
    if _word not in READINGS and not KANJI.search(_word):
        READINGS[_word] = (normalized(_word),)
if set(ALIASES) - set(READINGS):
    raise RuntimeError('Orthographic alias has no explicitly declared source reading')
_KEYS = sorted(READINGS, key=len, reverse=True)
_BY_FIRST: dict[str, list[str]] = {}
for _key in _KEYS:
    _BY_FIRST.setdefault(_key[0], []).append(_key)


def _tokens(text: str):
    text = _clean(text)
    offset = 0
    while offset < len(text):
        word = next((key for key in _BY_FIRST.get(text[offset], ()) if text.startswith(key, offset)), None)
        if word is None:
            yield text[offset], None
            offset += 1
        else:
            yield word, READINGS[word]
            offset += len(word)


def uncovered_kanji(text: str) -> list[str]:
    """Fail the full-course coverage gate if an expected-source kanji is unknown."""
    return [word for word, readings in _tokens(text) if readings is None and KANJI.search(word)]


# Diagnostic readings for known transcript spellings are separate from acceptance.
# A reading match by itself MUST NOT authorize a transcript.
_DIAGNOSTIC_READINGS = dict(READINGS)
for _word, _variants in ALIASES.items():
    for _variant in _variants:
        _DIAGNOSTIC_READINGS.setdefault(_clean(_variant), READINGS[_word])
for _word, _variants in REVIEW_HOMOPHONES.items():
    for _variant in _variants:
        _DIAGNOSTIC_READINGS.setdefault(_clean(_variant), READINGS[_word])
_DIAGNOSTIC_READINGS.update({'箸': ('はし',), '髪': ('かみ',), '神': ('かみ',), '無し': ('なし',)})
_DIAGNOSTIC_BY_FIRST = {}
for _key in sorted(_DIAGNOSTIC_READINGS, key=len, reverse=True):
    _DIAGNOSTIC_BY_FIRST.setdefault(_key[0], []).append(_key)

def _diagnostic_tokens(text):
    text = _clean(text)
    offset = 0
    while offset < len(text):
        word = next((key for key in _DIAGNOSTIC_BY_FIRST.get(text[offset], ()) if text.startswith(key, offset)), None)
        if word is None:
            yield text[offset], None
            offset += 1
        else:
            yield word, _DIAGNOSTIC_READINGS[word]
            offset += len(word)


@lru_cache(maxsize=8192)
def reading(text: str) -> str:
    """Deterministic preferred course reading. Unknown kanji stay unconverted.

    This intentionally does not invent a reading for arbitrary ASR kanji and does
    not call pykakasi. Use verifyequivalent/classify for acceptance, not equality of
    this diagnostic string alone.
    """
    return ''.join(readings[0] if readings else _kana(word) for word, readings in _diagnostic_tokens(text))


@lru_cache(maxsize=8192)
def _pattern(source: str, include_homophones: bool = False):
    parts = []
    for word, readings in _tokens(source):
        if readings is None:
            parts.append(re.escape(_kana(word)))
            continue
        variants = {normalized(word), *(normalized(r) for r in readings),
                    *(normalized(a) for a in ALIASES.get(word, ()))}
        if include_homophones:
            variants.update(normalized(a) for a in REVIEW_HOMOPHONES.get(word, ()))
        parts.append('(?:' + '|'.join(re.escape(v) for v in sorted(variants, key=len, reverse=True)) + ')')
    return re.compile(''.join(parts))


def classify(source: str, transcript: str) -> dict:
    """Conservative triage; compatible != certified semantic/pitch correctness."""
    if not source.strip() or not transcript.strip():
        return {'equivalent': False, 'pronunciation_compatible': False, 'kind': 'empty_text'}
    src, heard = normalized(source), normalized(transcript)
    if not src or not heard:
        return {'equivalent': False, 'pronunciation_compatible': False, 'kind': 'empty_text'}
    if src == heard:
        kind = 'exact_orthography' if _clean(source) == _clean(transcript) else 'kana_script_equivalent'
        return {'equivalent': True, 'pronunciation_compatible': True, 'kind': kind}
    if _pattern(source).fullmatch(heard):
        return {'equivalent': True, 'pronunciation_compatible': True, 'kind': 'declared_orthographic_equivalent'}
    if _pattern(source, True).fullmatch(heard):
        return {'equivalent': False, 'pronunciation_compatible': True, 'kind': 'review_homophone'}
    # Only this sentence-final construction: never globally remove small vowels,
    # long-vowel marks, filled pauses, particles, or syllables from nouns.
    if src.endswith('いいな') and heard.endswith(('いいなぁ', 'いいなあ', 'いいなー')):
        if _pattern(source).fullmatch(heard[:-1]):
            return {'equivalent': False, 'pronunciation_compatible': True, 'kind': 'review_final_lengthening'}
    return {'equivalent': False, 'pronunciation_compatible': False, 'kind': 'mismatch'}


def verifyequivalent(source: str, transcript: str) -> bool:
    """True only for explicit lexical spellings/readings, with no CER relaxation."""
    return classify(source, transcript)['equivalent']
