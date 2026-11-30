"""Triage collected Japanese ASR text without claiming to have heard the MP3s.

No network/audio mutation/approval. Source, MP3 hash and every original model
attempt are preserved. Re-run against the latest collector review-required.json.
"""
from __future__ import annotations
import argparse
import collections
import difflib
import hashlib
import importlib
import json
from pathlib import Path
import re

safe = importlib.import_module('asr-japanese-reading')
c = importlib.import_module('bake-common')
ROOT = Path(__file__).resolve().parent
VERSION = 'chagok-ja-text-triage/v2'

# Same lexeme/spelling only, applied to the transcript when the exact source
# fragment occurs. The entire sentence still has to pass the original helper.
# These additions do not alter the frozen helper or its reading dictionary.
SPELLINGS = [
    ('comb_kanji','くし','櫛','빗을 뜻하는 くし의 한자 표기.'),
    ('time_ni_kanji','ときに','時に','시간 명사 とき의 한자 표기; 조사 に 유지.'),
    ('time_wa_kanji','ときは','時は','시간 명사 とき의 한자 표기; 조사 は 유지.'),
    ('after_de_kanji','のあとで','の後で','시간상 뒤를 뜻하는 あとの 한자 표기; の/で 유지.'),
    ('lake_historical_spelling','湖','水海','みずうみ의 역사적 동일 단어 표기; 출처는 보고서에 기록.'),
    ('bivalve_number','二枚貝','2枚貝','같은 명사 二枚貝의 숫자 표기.'),
    ('anchovy_partial_kana','カタクチイワシ','片口いわし','片口鰯의 일부를 가나로 쓴 동일 어명.'),
    ('stork_partial_kana','コウノトリ','こうの鳥','コウノトリ의 마지막 とり를 鳥로 쓴 표기.'),
    ('private_partial_kana','私専用','わたし専用','私専用의 私만 같은 읽기 わたし로 쓴 표기.'),
    ('hedgehog_partial_kana','ハリネズミ','針ネズミ','針鼠의 뒤쪽을 가나로 쓴 동일 동물명.'),
    ('indigo_partial_kana','藍色','アイ色','あいいろ의 앞부분 あい만 가나로 쓴 표기.'),
    ('seahorse_partial_kana','タツノオトシゴ','たつの落としご','竜の落とし子의 일부를 같은 읽기의 가나로 쓴 표기.'),
    ('lynx_partial_kana','オオヤマネコ','おお山猫','大山猫의 大를 おお로 쓴 표기. 문장부호 차이는 기존 규칙과 같게 처리.'),
]

# Different words/spellings: these rewrites are DIAGNOSTIC ONLY. Even a full
# sentence match after these substitutions can never produce a safe verdict.
# The shared reading is independently stated; pykakasi equality is not used.
HOMOPHONES = [
    ('draw_write_te','描いて','書いて','かいて','描いて에는 えがいて도 가능; 書いて는 かいて. 그림을 그리는 문맥에서 かいて가 공통 읽기.'),
    ('draw_write_plain','描く','書く','かく','描く에는 えがく도 가능; 書く와 공통 읽기는 かく.'),
    ('bird_counter_story','一羽','一話','いちわ','새 한 마리의 羽와 이야기/회차의 話는 뜻이 다르지만 여기서 읽기는 いちわ.'),
    ('bird_counter_numeric_story','一羽','1話','いちわ','숫자 1과 話의 결합도 いちわ로 읽을 수 있으나 원문의 羽와 다른 단어.'),
    ('crawl_paste','はって','貼って','はって','원문은 기어가다(這う); 붙이다(貼る)의 활용형과 같은 분절음.'),
    ('crawl_stretch','はって','張って','はって','원문은 기어가다(這う); 팽팽히 치다(張る)의 활용형과 같은 분절음.'),
    ('paper_hair','紙','髪','かみ','종이와 머리카락은 같은 가나 읽기지만 다른 명사. 억양은 확인하지 않음.'),
    ('pond_imperative','池','行け','いけ','연못과 가다의 명령형은 같은 가나 읽기지만 다른 뜻.'),
    ('fluorescent_tendency','蛍光ペン','傾向ペン','けいこうぺん','蛍光와 傾向의 가나 읽기는 けいこう; 뒤의 ペン은 유지.'),
    ('waterfall_cook','滝','炊き','たき','폭포와 炊く의 연용형은 같은 가나 읽기지만 다른 뜻.'),
    ('toucan_bridge','オオハシ','大橋','おおはし','큰부리새와 큰 다리/성씨 표기의 가나 읽기가 겹침.'),
    ('starfish_manpower','ヒトデ','人手','ひとで','불가사리와 일손은 다른 단어.'),
    ('starfish_turnout','ヒトデ','人出','ひとで','불가사리와 사람들의 외출/인파는 다른 단어.'),
    ('starfish_segmentation','ヒトデ','人で','ひとで','명사+조사로 분절되어도 가나 열은 같을 수 있으나 원문 어명과 다름.'),
    ('climb_four_oclock','よじ登って','4時登って','よじのぼって','よじ의 ASR 분절을 4時로 바꾼 사례. 원문의 동작 의미를 승인하지 않음.'),
    ('climb_four_characters','よじ登って','四字登って','よじのぼって','よじ를 四字로 표기한 사례. 시간·글자 수 의미로 원문을 바꾸면 안 됨.'),
    ('salmon_sake','サケ','酒','さけ','연어와 술은 다른 명사. 가나 열만 같음.'),
    ('pheasant_fabric','キジ','生地','きじ','꿩과 천/반죽은 다른 명사. 가나 열만 같음.'),
    ('heron_fraud','サギ','詐欺','さぎ','왜가리류와 사기는 다른 명사. 가나 열만 같음.'),
    ('sparrow_person_name','スズメ','鈴芽','すずめ','鈴芽에는 공식 작품 자료에 すずめ라는 인명 읽기가 있음. 새 이름의 정상 한자 표기로 승인하지 않음.'),
    ('tower_grade','塔','等','とう','等에 とう라는 읽기가 있으나 など 등도 가능함. 이 전사가 とう를 나타낸 것인지는 별도 검토.'),
    ('march_update','行進','更新','こうしん','행진과 갱신은 별개 명사·동작이지만 모두 こうしん.'),
    ('oyster_writing','カキ','書き','かき','굴 어명과 書く의 연용형은 かき라는 분절음을 공유함.'),
    ('persimmon_writing','柿','書き','かき','감과 書く의 연용형은 다른 뜻이며 분절음은 かき.'),
    ('fig_single_axis','いちじく','一軸','いちじく','사전의 一軸 읽기는 いちじく. 무화과와 축/두루마리는 다른 단어.'),
    ('grape_martial_arts','ぶどう','武道','ぶどう','포도와 무도는 다른 단어이며 가나 읽기는 ぶどう.'),
    ('compass_confidence','方位磁針','方位自信','ほういじしん','磁針과 自信은 모두 じしん. 원문의 나침반 의미를 바꾸어 승인하지 않음.'),
    ('paper_deity','紙','神','かみ','종이와 신은 다른 명사. 가나 읽기가 같아도 억양·의미 일치를 주장하지 않음.'),
    ('pheasant_article','キジ','記事','きじ','꿩과 기사는 다른 명사이며 분절음은 きじ.'),
    ('copper_same_color','銅色','同色','どうしょく','銅色에는 どうしょく/あかがねいろ, 同色에는 どうしょく가 있음. 공통 읽기만 기록.'),
    ('humming_flower_title','鼻歌','花歌','はなうた','花歌에는 공식 음반명 はなうた가 있으나 일반적인 鼻歌의 동의 표기라고 인정하지 않음. 관찰 전사의 독음은 조건부.'),
    ('hedgehog_stretch','ハリネズミ','張りネズミ','はりねずみ','張り의 はり와 원문 어명의 はり가 겹침. 정상 어명 표기 針과는 구별.'),
    ('jellyfish_kurau_stem','クラゲ','喰らげ','くらげ','喰らう는 사전상 くらう이므로 喰ら 부분은 くら. 뒤의 げ와 가나 열이 맞을 수 있으나 정상 어명 표기는 아님.'),
    ('turn_kuru_segmentation','くるり','来るり','くるり','현대 동사 来る를 くる로 읽고 り를 붙이면 같은 가나 열. 来るり를 정상 부사 표기로 승인하지 않음.'),
    ('moose_herasu_stem','ヘラジカ','減らじか','へらじか','減らす의 고정된 어간 減ら(へら)와 じか를 재분절한 전사. 어명 의미 일치는 주장하지 않음.'),
    ('postcard_leaf_tree','はがき','葉が木','はがき','葉(は)+조사 が+木(き)로 재분절하면 はがき. 원문의 엽서를 다른 의미로 승인하지 않음.'),
    ('eagle_topic_death','にワシ','には死','にわし','に+ワシ와 に+조사 は(わ)+死(し)가 같은 분절음을 만들 수 있음. 이 정확한 구절 외 조사 정규화는 하지 않음.'),
    ('wapiti_topic_segmentation','にワピチ','にはピチ','にわぴち','に+ワピチ와 に+조사 は(わ)+ピチ의 재분절. 원문 어명 또는 조사 변경을 승인하지 않음.'),
    ('bird_counter_numeric_topic','一羽','1は','いちわ','1을 いち, は를 조사 わ로 읽으면 공통 읽기가 됨. は가 이 기능인지 전사만으로 확정하지 않음.'),
    ('bird_counter_position_topic','一羽','位置は','いちわ','位置(いち)+조사 は(わ)는 一羽의 いちわ와 같은 분절음. 새 마릿수의 의미는 별도.'),
    ('sardine_iwau_stem','イワシ','言わし','いわし','言う의 未然形 言わ(いわ)와 し로 재분절된 전사. 표준 어명 표기가 아니므로 읽기 근거만 기록.'),
]

# A possible reading of a polyphonic spelling/title is useful evidence, but
# must not be counted as an established homophone for automatic triage routing.
CONDITIONAL_HOMOPHONES = {'tower_grade','humming_flower_title','bird_counter_numeric_topic'}

# Readings of unusual ASR kanji strings are not independently established.
# A matching diagnostic rewrite only sends them to review, never to homophone
# assurance or regeneration based solely on their written appearance.
UNCERTAIN_SPELLINGS = [
    ('stoat_kanji','オコジョ','お子女','子女의 사전 읽기는 しじょ. 글자를 임의로 こ+じょ로 조합해 おこじょ와 동음이라고 승인하지 않음.'),
    ('goose_kanji','ガチョウ','画長','비표준 어명 표기. ASR의 한자 선택인지 실제 소리 차이인지 미확인.'),
    ('sardine_kanji','イワシ','岩氏','어명 대신 다른 한자 조합; 음성 확인이 필요함.'),
    ('calculator_kanji','電卓','伝託','でんたく를 의도했을 가능성은 있으나 비표준 한자 조합을 승인하지 않음.'),
    ('wolverine_kanji','クズリ','崩り','비표준 한자 표기의 독음 판정을 유보.'),
    ('coyote_kanji_one','コヨーテ','雇用手','コヨーテ와 다른 한자 조합. 장모음 포함 실제 읽기는 미확인.'),
    ('coyote_kanji_two','コヨーテ','小用手','小用의 읽기도 문맥에 따라 달라 자동 동음 처리하지 않음.'),
    ('balloon_kanji','風船','風戦','風戦은 원문의 정상 표기가 아님. 소리 확인 전 판정 유보.'),
    ('flashlight_kanji','懐中電灯','開注電灯','비표준 開注 표기의 독음을 단정하지 않음.'),
    ('bookmark_kanji','しおり','塩利','비표준 한자 조합으로 전사됨. 실제 읽기 미확인.'),
    ('tower_blade','塔','刀','刀의 통상 명사 읽기 かたな와 字音 とう를 구별해야 함. 字音만 골라 탑과 동음 처리하지 않음.'),
    ('walrus_voice','セイウチ','声打ち','声는 여러 읽기가 있어 이 비표준 합성어를 자동으로 せいうち라 읽지 않음.'),
    ('walrus_spirit','セイウチ','精打ち','精打ち는 어명의 정상 표기가 아니며 전체 어형의 읽기를 확인하지 못함.'),
    ('walrus_actor','セイウチ','声優知','声優知는 어명의 정상 표기가 아니며 통상 声優(せいゆう)와도 구분이 필요함.'),
    ('pink_particle_phonetics','ピンクを選んで','ピンクオエランで','전부 발음 문자로 쓴 가능성이 있으나 조사 を→オ는 자동 정규화하지 않음. 정확한 이 구절만 검토로 기록.'),
    ('apricot_unknown_kanji','あんず','暗図','暗図의 전체 어형 읽기를 확인하지 못함. あん+ず라는 문자별 조합을 승인 근거로 쓰지 않음.'),
    ('otter_river_lie','カワウソ','川嘘','川(かわ)+嘘(うそ)로 읽을 가능성은 있으나 정상 어명 표기 川獺와 다름. 합성어 읽기 판정 유보.'),
    ('fig_time_district','いちじく','一時区','一時는 いちじ/いっとき/ひととき 등이 가능. 비표준 一時区를 특정 읽기로 고정하지 않음.'),
    ('stork_armor','コウノトリ','甲の鳥','甲에는 こう/かぶと/きのえ 등이 있음. 이 문맥에서 こう라는 읽기라고 단정하지 않음.'),
    ('violet_corner','すみれ色','隅れ色','隅(すみ)+れ라고 해석할 가능성은 있으나 정상 색명 표기로 승인하지 않음.'),
    ('swift_sweet','アマツバメ','甘つばめ','甘를 あま로 읽을 가능성과 정상 어명 雨燕의 표기를 구별. 비표준 표기를 승인하지 않음.'),
    ('swift_heaven','アマツバメ','天ツバメ','天의 あま/てん 등 여러 읽기 중 하나를 원문에 맞춰 고르지 않음.'),
    ('penguin_silver','ペンギン','ペン銀','ペン+銀(ぎん)로 읽을 가능성은 있지만 펭귄의 정상 표기라고 인정하지 않음.'),
    ('weasel_different_standing','イタチ','異立ち','비표준 한자 혼합 어형의 전체 읽기가 미확인임.'),
    ('peacock_weakness','クジャク','苦弱','문자별 音을 선택해 くじゃく라고 맞추지 않음. 전체 어형의 읽기 미확인.'),
    ('bronze_motion','青銅色','精動色','精動色는 정상 색명이 아니며 色도 いろ/しょく 선택 문제가 있어 동음 판정 유보.'),
    ('copper_partial_color','銅色','どう色','色를 いろ/しょく 중 어떻게 발음했는지 전사만으로 고정할 수 없음.'),
    ('copper_ability_color','銅色','能色','能色의 전체 읽기와 색명 대응을 확인하지 못함.'),
    ('halibut_table','オヒョウ','お表','表의 ひょう/おもて 등 읽기 중 하나를 원문에 맞춰 선택하지 않음.'),
    ('starfish_object_spelling','ヒトデを','ヒトデお','다른 동음 표기를 처리한 뒤에도 목적격 を가 お로 남음. 조사 표기 차이는 별도 검토.'),
    ('seahorse_year_child','タツノオトシゴ','たつのお年子','年子(としご)로 분절했을 가능성은 있으나 어명 표기와 다름. 전사 전체의 읽기·의미를 승인하지 않음.'),
]

# These source-bound differences prioritize additional review; they NEVER prove an
# audio defect. A candidate requires two available attempts with no safe or
# pure-homophone/intonation match.
DIFFERENCE_RULES = [
    ('market_reading','市場',r'史上|しじょう','이 장소 문맥의 市場는 いちば. しじょう/史上 전사는 문맥 읽기 재확인이 필요함.'),
    ('hop_reading','跳んで',r'歯んで|貼んで|判んで|はんで','跳んでは とんで. 이전 pykakasi의 はんで 동등 판정은 근거가 되지 않음.'),
    ('today_reading','今日は',r'こんにちは','今日は의 きょうは와 인사말 こんにちは는 구별해야 함.'),
    ('meal_reading','ご飯',r'ごめし','이 원고의 ご飯은 ごはん. ごめし와 같게 처리하지 않음.'),
    ('bandage_reading','絆創膏',r'きずな|絆倉庫|絆走行|きずの号|傷の具','ばんそうこう와 다른 단어·음절의 전사가 관찰됨.'),
    ('wharf_reading','船着き場',r'船際|船木場|船敷場|船行き場|船隙間|船すき場','ふなつきば의 일부가 다른 단어/음절로 전사됨.'),
    ('ivory_reading','象牙色',r'しょーあいろ|昭和色|上外色|定外色','ぞうげいろ와 다른 색명/음절 전사.'),
    ('eraser_vowel','消しゴム',r'青液し|きしごむ','けしごむ의 け 부분이 다른 모음/음절로 전사됨.'),
    ('lynx_long_vowel','オオヤマネコ',r'おやまねこ','おおやまねこの 앞 장모음이 줄어든 전사.'),
    ('puffin_word','ニシツノメドリ',r'荷室|二室|日出','にしつのめどり의 일부가 다른 단어로 전사됨.'),
    ('butter_geminate','バター',r'ばったー','작은 っ가 추가됨. 장음·촉음 차이를 없애서 승인하지 않음.'),
    ('shore_phrase','海辺',r'お耳|海紅','うみべに行って의 핵심 구절이 다른 단어/음절로 전사됨.'),
    ('marlin_added_vowel','マカジキ',r'おまかじき','어명 앞에 お가 추가된 전사.'),
    ('puma_word','ピューマ',r'ぴゅーまん|ひゅーまん','어명 말미 ん 또는 첫 자음 차이.'),
    ('cereal_consonant','シリアル',r'ちりある','し와 ち의 자음 차이.'),
    ('pier_reading','桟橋',r'さくろ|桜星|桜橋','さんばし와 다른 단어/음절 전사.'),
    ('ray_vowel','アカエイ',r'赤絵|赤え','あかえい의 끝 모음/표기 차이.'),
    ('tower_word','塔',r'ぽー|こう描|こう書|どう書|にとを','とう를 포함한 명사/목적어가 다른 음절로 전사됨.'),
    ('silver_color','銀色',r'黄色|金色','은색이 노란색/금색의 다른 단어로 전사됨.'),
    ('finch_consonant','フィンチ',r'ぴんち|へいんち','ふぃんち와 다른 첫 자음/모음.'),
    ('ruler_reading','定規',r'時期|陶器|てーき|定期','じょうぎ와 다른 명사·음절 전사.'),
    ('swimsuit_reading','水着',r'みすき|見すぎ','みずぎ와 다른 자음/어말 길이.'),
    ('robin_word','コマドリ',r'こーま通り|駒通り','こまどり의 모음 길이/음절이 다른 전사.'),
    ('one_extra_geminate','一つ',r'ひとっつ','ひとつ에 작은 っ가 추가됨.'),
    ('march_word','行進',r'一瞬|一新|応に信|大妊娠|おくしん','こうしん과 다른 동작 명사·음절 전사. 更新의 こうしん 동음 사례와 구별.'),
    ('pen_consonant','ペン',r'てーん','ぺん과 다른 자음 및 모음 길이.'),
    ('taste_word','味見',r'稲む|飲む|地味|痴み|ちょこにして|少しやに|そこしやに','あじみ와 다른 동작/음절 전사.'),
    ('quinoa_word','キヌア',r'昨日','きぬあと 다른 어휘인 きのう 계열 전사.'),
    ('bowl_omission','お椀',r'おぉー|おー描|おー書|おあの|お案','おわんを의 명사/목적격 부분이 누락되거나 바뀐 전사.'),
    ('paintbrush_reading','絵筆',r'えふず|[fF][図字]|絵ふじ|家富士|^いつ$|やふず|絵をふつう|えおふつ|絵顔で|家顔腕','えふで와 다른 어말·단어·음절 전사.'),
    ('hum_omission','鼻歌を歌',r'花歌って|鼻歌うたう','はなうたをうたう의 명사/조사/동사 일부 누락 가능성.'),
    ('paddle_vowel','こいで',r'声で','こいで와 こえで의 모음 차이.'),
    ('apricot_vowel','あんず',r'おんず','あんず와 おんず의 첫 모음 차이.'),
    ('tangerine_vowel','タンジェリン',r'たんじりん|たんじゅりん','じぇ와 じ/じゅ의 모음 차이.'),
    ('scallop_verb','ホタテがいる',r'ゆる|緩る','いる가 ゆる 계열로 전사됨.'),
    ('poncho_consonant','ポンチョ',r'とんちょ','ぽ와 と의 자음 차이, 어말 길이도 별도 확인 필요.'),
    ('crawl_initial','はって',r'ふわって|会って|あって|終わって','はって의 첫 자음/음절이 바뀌거나 빠진 전사.'),
    ('salsa_omission','サルサソースを少し',r'さるさそーすこし|さるさそーす腰','を와 す 등 원문 일부가 빠진 전사.'),
    ('turkey_word','七面鳥',r'すれと読','しちめんちょう와 다른 음절/단어 전사.'),
    ('progressive_contraction','持っている',r'持ってる','いる의 い가 생략된 축약형. 뜻이 가까워도 원문 일치로 승인하지 않음.'),
    ('crown_word','王冠',r'交換|合間音','おうかん과 다른 명사/음절 전사.'),
    ('bivalve_voicing','二枚貝',r'2枚杯|2枚灰|2枚買い|[2二]枚回','にまいがい의 がい와 다른 표기/청음 읽기 가능성.'),
    ('bronze_word','青銅色',r'あの色|さああよーど|あようどん|さあどん|青どん|しーどおいる|しーどを色','색명 대부분이 다른 단어·음절로 전사됨. 色의 しょく/いろ 문제와 별도로 유지.'),
    ('draw_added_word','描いて',r'注意書いて|急に書いて','원문에 없는 부사/단어가 추가된 전사.'),
    ('goose_added_geminate','ガチョウ',r'がっちょ','がちょう에 작은 っ가 추가된 전사. 장음 표기 차이만으로 처리하지 않음.'),
    ('seal_copula_voicing','アザラシだよ',r'あざらしたよ','だよ가 たよ로 바뀐 전사. 종결부의 유성/무성 차이를 유지.'),
    ('train_word','電車',r'電子|伝承','でんしゃ가 でんし/でんしょう 등 다른 단어로 전사됨.'),
    ('sweater_word','セーター',r'せいだ','せーたー와 다른 어말·자음의 전사.'),
    ('squid_word','イカ。',r'行こう','いか와 동사 의지형 いこう는 다른 모음·어말임.'),
    ('pool_consonant_or_tail','プール。',r'^ふぅ','ぷーる와 다른 첫 자음 또는 어말 누락이 있는 전사.'),
    ('umbrella_vowel','傘。',r'^(こそ|かそ)$','かさ의 모음이 こそ/かそ로 바뀐 전사.'),
    ('kiwi_syllables','キウイ。',r'きゅうひ|9日','きうい와 다른 요음·자음·단어 전사.'),
    ('otter_syllables','カワウソ',r'皮を剃|顔嘘','かわうそ와 다른 단어·분절음 전사. 川嘘의 독음 불확실성과 구별.'),
    ('papaya_ending','パパイヤ。',r'ぱぱ(い)?よ','ぱぱいや의 어말이 よ로 바뀌거나 い가 빠진 전사.'),
    ('octopus_vowel','たこ。',r'^(とこ|そこ)$','たこの 첫 음절이 と/そ로 바뀐 전사.'),
    ('stork_long_vowel','コウノトリ',r'この鳥','こうのとり의 こう가 この로 줄어든 다른 단어 전사.'),
    ('mussel_object_verb','ムール貝を見分け',r'むーるが読み分け','むーるがいをみわけ의 어명·조사·동사 부분이 바뀐 전사.'),
    ('turtledove_ending','キジバト',r'生地端|生地畑','きじばとの 어말·유성이 다른 단어로 전사됨.'),
    ('navy_color_word','紺色',r'調色|ちょんいる','こんいろ가 다른 색명·음절로 전사됨.'),
    ('recognize_verb','見分けられる',r'見開けられる','みわけられる의 わ가 あ로 달라진 동사 전사.'),
    ('school_demonstrative','あの学校',r'うーん学校','あの가 다른 간투사로 대체된 전사.'),
    ('seahorse_consonant','タツノオトシゴ',r'たすのおとしご|多須のお年号|達のお年号','たつのおとしご의 자음·어말이 다른 전사. 같은 읽기의 たつの落としご와 구별.'),
    ('warbler_geminate','ムシクイ',r'もしっくり|むしっくい','むしくい에 없는 촉음 또는 다른 모음·음절이 관찰됨.'),
    ('wren_vowels','ミソサザイ',r'みすをさざい|みそさぞい|みすさざい','みそさざい의 모음 또는 음절이 달라진 전사.'),
    ('rink_place_suffix','スケート場',r'すけーと(か|課)','장소 접미사 じょう가 か로 전사됨.'),
    ('swift_consonant','アマツバメ',r'はまつばめ|甘つわめ','あまつばめ의 첫 음절 또는 ば가 달라진 전사.'),
    ('request_extra_geminate','見つけてみて',r'見つけてみって','みて의 요청 어미에 작은 っ가 추가된 전사.'),
    ('cod_vowel_and_verb','タラがいる',r'とらがいい|とらごい','たらがいる의 모음·조사·동사 어말이 다른 전사.'),
    ('opossum_word','オポッサム',r'おぼっさん','おぽっさむ와 다른 유성 자음·어말 전사.'),
    ('penguin_initial','ペンギン',r'てんぎん','ぺんぎん의 첫 자음이 て로 달라진 전사.'),
    ('salmon_vowel','サケ',r'先','さけ 대신 さき 등 다른 읽기인 명사가 전사됨. 酒의 さけ 동음 사례와 구별.'),
    ('beige_word','ベージュ',r'ぺーじ','べーじゅ가 ぺーじ로 전사됨. 첫 자음과 마지막 모음 차이를 유지.'),
    ('herring_length','ニシン',r'[2二]しーん','にしん에 없는 긴 모음이 전사됨.'),
    ('persimmon_geminate_length','柿。',r'かっきー','かき에 촉음과 긴 모음이 추가된 전사.'),
    ('wolverine_voicing','クズリ。',r'くっつり|くつり','くずり의 ず가 つ로 달라지고 일부 전사에는 촉음도 추가됨.'),
    ('waterfall_geminate','滝。',r'さっき|たっきー','たき에 없는 촉음·길이 또는 첫 자음 차이가 있음.'),
    ('magnet_initial','磁石。',r'ちいしょっく|ちしゃく','じしゃく의 자음·모음·촉음이 다른 전사.'),
    ('peacock_vowel','クジャク。',r'くじょく|駆逐','くじゃく가 くじょく/くちく 등 다른 음절·단어로 전사됨.'),
    ('halibut_initial','オヒョウ',r'ご評価|ごひょう|ご表','おひょう 앞의 お가 ご로 달라지고 일부는 뒤 음절도 추가됨.'),
    ('crimson_word','深紅',r'深目で|深べり|深狙い|深米|深べ','しんく와 다른 단어·음절을 나타내는 전사. 임의의 한자 독음을 고르지 않음.'),
    ('ring_missing_part','指輪',r'指を描|指を書','ゆびわ의 わ가 빠진 ゆび로 전사됨.'),
    ('kingfisher_vowel','カワセミ',r'かわすみ','かわせみ의 せ가 す로 달라진 전사.'),
    ('vermilion_word','朱色',r'ついろ|水色','しゅいろ가 ついろ 또는 별도 색명 みずいろ로 전사됨.'),
]

READING_SOURCES = [
    dict(rules=['lake_historical_spelling'],
        url='https://kotobank.jp/word/%E6%B9%96-138572',publisher='小学館 精選版日本国語大辞典／デジタル大辞泉',
        note='The みずうみ entry includes 水海 as an attested spelling of the same word.'),
    dict(rules=['fig_single_axis'],
        url='https://kotobank.jp/word/%E4%B8%80%E8%BB%B8-2006731',publisher='小学館 精選版日本国語大辞典',
        note='一軸 has the reading いちじく; its meaning differs from the fruit.'),
    dict(rules=['march_update'],
        url='https://kotobank.jp/word/%E8%A1%8C%E9%80%B2-495841',publisher='小学館 デジタル大辞泉',
        note='行進 is read こうしん.'),
    dict(rules=['march_update'],
        url='https://kotobank.jp/word/%E6%9B%B4%E6%96%B0-3276',publisher='小学館 デジタル大辞泉',
        note='更新 is also read こうしん; this establishes shared segments, not meaning or pitch equality.'),
    dict(rules=['copper_same_color'],
        url='https://kotobank.jp/word/%E9%8A%85%E8%89%B2-422551',publisher='小学館 デジタル大辞泉',
        note='銅色 has どうしょく and あかがねいろ readings.'),
    dict(rules=['copper_same_color'],
        url='https://kotobank.jp/word/%E5%90%8C%E8%89%B2-580596',publisher='小学館 デジタル大辞泉',
        note='同色 has the reading どうしょく.'),
    dict(rules=['jellyfish_kurau_stem'],
        url='https://kotobank.jp/word/%E9%A3%9F%E3%82%89%E3%81%86-485412',publisher='小学館 デジタル大辞泉',
        note='喰らう is read くらう; only the fixed 喰ら stem is used to describe the nonstandard ASR segmentation.'),
    dict(rules=['sparrow_person_name'],
        url='https://www.sony.com/ja/transcript/CrunchyrollAnimeAwards2024/Full.html',publisher='Sony official event transcript',
        note='The official transcript supplies the personal name 岩戸鈴芽 with the reading いわとすずめ. It does not make 鈴芽 the normal bird spelling.'),
    dict(rules=['humming_flower_title'],
        url='https://tower.jp/label/t-paletterecords',publisher='T-Palette Records official label',
        note='The title 花歌-はなうた- is attested. No assertion that 花歌 is a normal synonym/spelling of 鼻歌; observed reading remains conditional.'),
    dict(rules=['tower_grade'],
        url='https://kotobank.jp/word/%E7%AD%89-579345',publisher='小学館 デジタル大辞泉',
        note='等 has multiple readings including とう, など and ら. Do not select とう solely to fit the source.'),
    dict(rules=['stoat_kanji'],
        url='https://kotobank.jp/word/%E5%AD%90%E5%A5%B3-519344',publisher='小学館 デジタル大辞泉',
        note='子女 is read しじょ; no permission to synthesize おこじょ from arbitrary character readings.'),
    dict(rules=['wolverine_kanji'],
        url='https://kotobank.jp/word/%E5%B4%A9%E3%82%8C%E3%82%8B-483662',publisher='小学館 デジタル大辞泉',
        note='崩れる is くずれる, with classical くづる of the lower-bigrade type. This does not establish 崩り as くずり.'),
    dict(rules=['pheasant_article'],
        url='https://kotobank.jp/word/%E8%A8%98%E4%BA%8B-11502',publisher='小学館 デジタル大辞泉',
        note='記事 is read きじ, matching segments of the bird name but not its meaning.'),
]

def apply_rules(source, text, rules):
    result=safe.normalized(text); applied=[]
    for rule in rules:
        code, expected, observed, *detail=rule
        if expected in source and safe.normalized(observed) in result:
            result=result.replace(safe.normalized(observed),safe.normalized(expected))
            applied.append(dict(rule=code,source_fragment=expected,observed_fragment=observed,
                **({'shared_reading':detail[0],'basis_ko':detail[1]} if len(detail)==2 else {'basis_ko':detail[0]})))
    return result,applied

def written_differences(source,text):
    a,b=safe.normalized(source),safe.normalized(text)
    return [dict(operation=op,expected=a[i:j],observed=b[k:l])
        for op,i,j,k,l in difflib.SequenceMatcher(a=a,b=b,autojunk=False).get_opcodes() if op!='equal']

def analyze_attempt(source,attempt,index):
    text=attempt['text'];base=safe.classify(source,text)
    spelled,spelling_rules=apply_rules(source,text,SPELLINGS)
    effective=safe.classify(source,spelled)
    rewritten,homophones=apply_rules(source,spelled,HOMOPHONES)
    for evidence in homophones:
        evidence['requires_reading_disambiguation']=evidence['rule'] in CONDITIONAL_HOMOPHONES
    after_homophones=safe.classify(source,rewritten)
    conditional=any(e['requires_reading_disambiguation'] for e in homophones)
    uncertain_text,uncertain=apply_rules(source,rewritten,UNCERTAIN_SPELLINGS)
    after_uncertain=safe.classify(source,uncertain_text)
    issues=[dict(rule=code,source_fragment=fragment,basis_ko=note)
        for code,fragment,pattern,note in DIFFERENCE_RULES
        if fragment in source and re.search(pattern,safe.normalized(text))]
    length_candidates=[]
    # Diagnosis only: every lengthening/deletion remains non-equivalent.
    if not effective['equivalent']:
        for suffix in ('ー','ぁ','あ','ぉ','お','う'):
            if spelled.endswith(suffix) and safe.verifyequivalent(source,spelled[:-1]):
                length_candidates.append(dict(kind='sentence_final_extension',observed_suffix=suffix))
        if safe.normalized(source).replace('ー','')==spelled.replace('ー',''):
            length_candidates.append(dict(kind='long_vowel_mark_difference'))
        if 'カレイ' in source and 'かれー' in spelled:
            length_candidates.append(dict(kind='flounder_curry_spelling',basis_ko='カレイ/カレー는 다른 단어 표기. 장모음·억양 확인을 별도로 유지.'))
        if 'オオカミ' in source and safe.verifyequivalent(source,spelled.replace('おーかみ','おおかみ')):
            length_candidates.append(dict(kind='long_vowel_spelling'))
        if 'プール' in source and safe.verifyequivalent(source,spelled.replace('ぷぅる','ぷーる')):
            length_candidates.append(dict(kind='nonstandard_long_vowel_spelling',basis_ko='ぷぅる는 プール의 비표준 모음 표기 가능성. 실제 길이는 전사만으로 승인하지 않음.'))
        if after_uncertain['kind']=='review_final_lengthening' and (uncertain or conditional):
            length_candidates.append(dict(kind='sentence_final_extension_after_uncertain_spelling',
                basis_ko='불확실 표기를 진단용으로 치환해도 いいな의 문장 끝 모음 늘임이 따로 남음.'))
    added_tail=None
    for size in range(1,min(80,len(spelled))):
        if safe.verifyequivalent(source,spelled[:-size]):
            added_tail=spelled[-size:];break
    return dict(index=index,model=attempt['model'],transcript_sha256=c.sha(text.encode()),
        base_helper=base,effective_helper=effective,reviewed_spelling_rules=spelling_rules,
        homophone_evidence=homophones,
        homophone_rewrite_matches_whole_source=bool(homophones) and after_homophones['equivalent'],
        homophone_requires_reading_disambiguation=conditional,
        homophone_established_reading_match=bool(homophones) and after_homophones['equivalent'] and not conditional,
        homophone_conditional_reading_match=bool(homophones) and after_homophones['equivalent'] and conditional,
        homophone_with_final_lengthening=bool(homophones) and after_homophones['kind']=='review_final_lengthening',
        homophone_additional_differences=bool(homophones) and not after_homophones['equivalent'],
        homophone_remaining_differences=written_differences(source,rewritten) if homophones and not after_homophones['equivalent'] else [],
        uncertain_spelling_evidence=uncertain,
        uncertain_spelling_rewrite_matches_whole_source=bool(uncertain) and after_uncertain['equivalent'],
        uncertain_spelling_with_final_lengthening=bool(uncertain or conditional) and after_uncertain['kind']=='review_final_lengthening',
        uncertain_spelling_remaining_differences=written_differences(source,uncertain_text) if uncertain and not after_uncertain['equivalent'] else [],
        length_or_ending_evidence=length_candidates,observed_difference_notes=issues,
        additional_transcribed_tail=added_tail,written_differences=written_differences(source,text))

def classify_row(row):
    source=row['source'];analyses=[analyze_attempt(source,a,i) for i,a in enumerate(row['attempts'])]
    safe_indices=[a['index'] for a in analyses if a['effective_helper']['equivalent']]
    homophone_indices=[a['index'] for a in analyses if a['homophone_established_reading_match']]
    conditional_indices=[a['index'] for a in analyses if a['homophone_conditional_reading_match']]
    intonation_indices=[a['index'] for a in analyses if a['effective_helper']['kind']=='review_final_lengthening'
        or (a['homophone_with_final_lengthening'] and not a['homophone_requires_reading_disambiguation'])]
    uncertain_indices=[a['index'] for a in analyses if a['uncertain_spelling_rewrite_matches_whole_source']
        or a['homophone_conditional_reading_match'] or a['uncertain_spelling_with_final_lengthening']]
    length_indices=[a['index'] for a in analyses if a['length_or_ending_evidence']]
    context_codes={'market_reading','hop_reading','today_reading','meal_reading'}
    contexts=any(note['rule'] in context_codes for a in analyses for note in a['observed_difference_notes'])
    noted=any(a['observed_difference_notes'] for a in analyses)
    extra_tail=any(a['additional_transcribed_tail'] for a in analyses)
    if safe_indices:category='safe_written_equivalence';next_action='retain_text_equivalence_evidence'
    elif homophone_indices:category='homophone_review';next_action='review_homophone_context_and_additional_evidence'
    elif intonation_indices:category='sentence_final_lengthening_review';next_action='verify_sentence_ending_with_additional_evidence'
    elif uncertain_indices:category='uncertain_spelling_review';next_action='establish_reading_with_additional_evidence'
    elif length_indices:category='vowel_length_or_ending_review';next_action='review_vowel_length_and_ending'
    elif contexts:category='contextual_reading_review';next_action='recheck_contextual_reading_with_additional_evidence'
    elif len(analyses)>=2 and (noted or extra_tail):category='regeneration_candidate_pending_audio';next_action='compare_candidate_audio_and_evidence_before_explicit_selection'
    else:category='unresolved_transcript_review';next_action='review_unmatched_transcript_with_additional_evidence'
    has_homophone_evidence=any(a['homophone_evidence'] for a in analyses)
    unexplained_by_homophones=[a['index'] for a in analyses
        if not a['effective_helper']['equivalent'] and not a['homophone_established_reading_match']]
    return dict(category=category,safe_written_equivalence=bool(safe_indices),safe_attempt_indices=safe_indices,
        homophone_attempt_indices=homophone_indices,
        conditional_homophone_attempt_indices=conditional_indices,
        all_attempts_explained_by_homophones_or_safe_spellings=has_homophone_evidence and not unexplained_by_homophones,
        homophone_bundle_unexplained_attempt_indices=unexplained_by_homophones if has_homophone_evidence else [],
        other_attempts_have_differences=bool(safe_indices) and len(safe_indices)<len(analyses),
        second_model_present=any(a['model']=='turbo' for a in row['attempts']),
        second_model_needed=not safe_indices and not any(a['model']=='turbo' for a in row['attempts']),
        suggested_regeneration_candidate=category=='regeneration_candidate_pending_audio',
        next_action=next_action,audio_listened=False,pronunciation_defect_confirmed=False,
        automatic_approval=False,attempt_analyses=analyses)

def triage(input_path,output_path,homophones_path,manuscript_path=None):
    source_path=Path(input_path);raw=source_path.read_bytes();value=json.loads(raw)
    rows=value['results'] if isinstance(value,dict) else value
    c.require(isinstance(rows,list),'triage_input_rows_invalid')
    manuscript=Path(manuscript_path) if manuscript_path else ROOT/'reviewed-sentences.json'
    manuscript_raw=manuscript.read_bytes()
    c.require(c.sha(manuscript_raw)==safe.EXPECTED_MANUSCRIPT_SHA256,'triage_frozen_manuscript_changed')
    source_inventory={c.job_id('ja',r['ja']):r['ja'] for r in json.loads(manuscript_raw)}
    selected=[row for row in rows if row.get('language')=='ja'];seen=set();results=[]
    for row in selected:
        ident=row.get('id');attempts=row.get('attempts')
        c.require(ident not in seen and ident in source_inventory and row.get('source')==source_inventory[ident]
            and row.get('source_sha256')==ident and c.HASH.fullmatch(row.get('mp3_sha256','')),
            'triage_source_or_audio_identity_invalid')
        c.require(isinstance(attempts,list) and 1<=len(attempts)<=2
            and [a.get('model') for a in attempts]==['small','turbo'][:len(attempts)]
            and all(isinstance(a.get('text'),str) and isinstance(a.get('revision'),str) for a in attempts)
            and row.get('prompt_used') is False,'triage_recognizer_evidence_invalid')
        seen.add(ident)
        results.append(dict(row,triage=classify_row(row)))
    results.sort(key=lambda r:(r.get('references',[{}])[0].get('day',999),
        r.get('references',[{}])[0].get('level',99),r['id']))
    homophones=[row for row in results if any(a['homophone_evidence'] for a in row['triage']['attempt_analyses'])]
    counts=dict(collections.Counter(row['triage']['category'] for row in results))
    report=dict(schema='chagok-ja-asr-triage/v1',version=VERSION,input_path=str(source_path),
        input_sha256=c.sha(raw),input_rows=len(rows),japanese_rows=len(results),counts=counts,
        manuscript_sha256=c.sha(manuscript_raw),helper_version=safe.VERSION,
        helper_sha256=c.sha((ROOT/'asr-japanese-reading.py').read_bytes()),
        triage_script_sha256=c.sha(Path(__file__).read_bytes()),
        homophone_bundle_rows=len(homophones),
        homophone_rows_with_all_attempts_explained=sum(r['triage']['all_attempts_explained_by_homophones_or_safe_spellings'] for r in homophones),
        conditional_homophone_rows=sum(any(a['homophone_requires_reading_disambiguation'] for a in r['triage']['attempt_analyses']) for r in homophones),
        safe_rows_with_other_model_differences=sum(r['triage']['other_attempts_have_differences'] for r in results),
        second_model_needed=sum(r['triage']['second_model_needed'] for r in results),
        audio_listened=False,pronunciation_defects_confirmed=0,automatic_approval=False,publication_allowed=False,
        policy=[
            'This is classification of written ASR evidence, not a listening audit or confirmed diagnosis of pronunciation.',
            'All original source/MP3 hashes, model revisions and transcripts are preserved verbatim in each result.',
            'One safely matching model can establish written correspondence; every disagreeing attempt is retained and flagged.',
            'Homophone substitutions are diagnostic only. They never make a row safe, and additional differences are stated per attempt.',
            'A shared_reading is a possible common kana/mora sequence, not a claim about the recorded pronunciation or identical pitch accent.',
            'Vowel length, small kana, particles, endings, negation and omitted/added material are not globally relaxed.',
            'Unseen spellings remain unresolved. ASR mismatches alone do not establish a pronunciation defect.',
            'Candidate generation and ASR comparison may proceed. Audio is not automatically replaced; additional verification and explicit review are required for selection.',
            'Conditional readings of polyphonic kanji or titles remain uncertain and do not count as established homophone matches.',
            'The legacy category regeneration_candidate_pending_audio denotes a candidate needing additional evidence; it does not impose a mandatory listening prerequisite.',
            'Identical kanji text cannot reveal which ambiguous reading or pitch accent was actually spoken.'
        ],
        spelling_sources=[dict(READING_SOURCES[0],rule='lake_historical_spelling')],
        reading_sources=READING_SOURCES,conditional_homophone_rules=sorted(CONDITIONAL_HOMOPHONES),results=results)
    c.write_json(output_path,report)
    c.write_json(homophones_path,dict(schema='chagok-ja-asr-homophone-review/v1',input_sha256=c.sha(raw),
        triage_report_sha256=c.sha(c.encoded(report)),rows=len(homophones),automatic_approval=False,
        all_attempts_explained_rows=report['homophone_rows_with_all_attempts_explained'],
        conditional_reading_rows=report['conditional_homophone_rows'],
        rows_with_additional_or_unexplained_attempts=len(homophones)-report['homophone_rows_with_all_attempts_explained'],
        audio_listened=False,publication_allowed=False,results=homophones))
    print(json.dumps({k:report[k] for k in ('input_rows','japanese_rows','counts','homophone_bundle_rows',
        'homophone_rows_with_all_attempts_explained','safe_rows_with_other_model_differences',
        'second_model_needed','audio_listened','pronunciation_defects_confirmed')},ensure_ascii=False))
    return report

def followup(baseline_path,output_path):
    """Re-evaluate a saved subset while preserving its old evidence/verdicts."""
    raw=Path(baseline_path).read_bytes();old=json.loads(raw)
    selected=old.get('selected',old.get('results'))
    c.require(isinstance(selected,list),'followup_baseline_rows_invalid')
    results=[]
    for row in selected:
        c.require(row.get('language')=='ja' and isinstance(row.get('triage'),dict),'followup_baseline_row_invalid')
        updated=classify_row(row)
        results.append(dict(row,previous_triage=row['triage'],triage=updated,
            previous_category=row['triage']['category'],updated_category=updated['category']))
    report=dict(schema='chagok-ja-asr-followup/v1',version=VERSION,
        baseline_path=str(baseline_path),baseline_sha256=c.sha(raw),
        baseline_input_sha256=old.get('input_sha256'),rows=len(results),
        triage_script_sha256=c.sha(Path(__file__).read_bytes()),
        helper_sha256=c.sha((ROOT/'asr-japanese-reading.py').read_bytes()),
        previous_counts=dict(collections.Counter(r['previous_category'] for r in results)),
        updated_counts=dict(collections.Counter(r['updated_category'] for r in results)),
        category_transitions=dict(collections.Counter(r['previous_category']+' -> '+r['updated_category'] for r in results)),
        audio_listened=False,pronunciation_defects_confirmed=0,automatic_approval=False,
        reading_sources=READING_SOURCES,results=results)
    c.write_json(output_path,report)
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--homophones-output',required=True);p.add_argument('--manuscript')
    p.add_argument('--baseline',help='Optional previous subset/report for an evidence-preserving before/after report')
    p.add_argument('--followup-output')
    a=p.parse_args()
    p.error('--baseline and --followup-output must be supplied together') if bool(a.baseline)!=bool(a.followup_output) else None
    triage(a.input,a.output,a.homophones_output,a.manuscript)
    if a.baseline:followup(a.baseline,a.followup_output)

if __name__=='__main__':main()
