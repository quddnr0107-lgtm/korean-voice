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
VERSION = 'chagok-ja-text-triage/v3'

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
    ('raccoon_partial_kana','アライグマ','洗いグマ','洗い熊의 熊만 같은 읽기의 가나로 쓴 동일 동물명.'),
    ('bring_past_kanji','持ってきた','持って来た','持ってくる의 과거형 きた를 来た로 표기. 원문의 과거형·조사·어순은 유지.'),
    ('honey_kanji_after_today','はちみつ','蜂蜜','はちみつ의 동일 한자 표기. 今日、はちみつ가 정규화될 때 今日は로 잘못 토큰화되는 보수적 거부만 보완.'),
    ('navy_partial_kana','紺色','こん色','紺色(こんいろ)의 紺만 같은 읽기의 가나로 쓴 표기.'),
    ('paddle_plain_kanji','パドルでこぐ','パドルで漕ぐ','노를 젓는 こぐ의 동일 동사 표기 漕ぐ. 이 정확한 동작 구절에만 적용.'),
    ('tiptoe_kanji','つま先','爪先','발끝을 뜻하는 つまさき의 동일 표기.'),
    ('wharf_partial_kana','船着き場','船つき場','船着き場(ふなつきば)의 着き를 같은 읽기의 가나로 쓴 표기.'),
    ('barracuda_partial_kana','オニカマス','鬼かます','鬼魳(おにかます)의 뒤쪽을 같은 읽기의 가나로 쓴 동일 어명.'),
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
    ('stay_stop_past','泊まった','止まった','とまった','숙박하다와 멈추다는 다른 뜻이지만 이 과거형은 とまった를 공유.'),
    ('stay_stop_progressive','泊まって','止まって','とまって','숙박하다와 멈추다는 다른 뜻이지만 이 て형은 とまって를 공유.'),
    ('comb_use','くし','駆使','くし','빗과 구사/자유자재로 사용함은 별개 단어이며 가나 읽기는 くし.'),
    ('bridge_chopsticks','橋','箸','はし','다리와 젓가락은 가나 읽기가 같고 의미·억양은 별개. 녹음의 억양은 미확인.'),
    ('bridge_edge','橋','端','はし','端의 명사 읽기 はし가 橋와 겹침. 端에는 다른 읽기도 있으며 의미·억양 일치를 승인하지 않음.'),
    ('castle_white','お城','お白','おしろ','白의 명사 읽기 しろ를 사용하면 おしろ. 비표준 お白가 이 읽기인지는 조건부로 남김.'),
    ('raccoon_rough','アライグマ','荒いグマ','あらいぐま','荒い(あらい)+グマ의 분절음이 어명과 겹치지만 동일 어명 표기로 승인하지 않음.'),
    ('falcon_early','ハヤブサ','早ぶさ','はやぶさ','早를 はや로 읽은 재분절 가능성. 정상 어명 표기 隼와 구별하고 비표준 독음은 조건부.'),
    ('papaya_dislike','パパイヤ','パパ嫌','ぱぱいや','パパ와 명사 嫌(いや)를 이어 읽으면 같은 가나 열. 과일 이름의 정상 표기로 승인하지 않음.'),
    ('bat_forest','コウモリ','こう森','こうもり','こう+森(もり)의 재분절은 같은 가나 열이지만 정상 어명 蝙蝠의 표기는 아님.'),
    ('postcard_tooth_mind','はがき','歯が気','はがき','歯(は)+조사 が+気(き)의 재분절. 엽서의 의미를 승인하지 않음.'),
    ('flashlight_tradition','懐中電灯','懐中伝統','かいちゅうでんとう','電灯과 伝統은 でんとう를 공유하는 다른 단어.'),
    ('compass_self','方位磁針','方位自身','ほういじしん','磁針과 自身은 じしん을 공유하는 다른 단어.'),
    ('compass_encirclement','方位磁針','包囲自身','ほういじしん','包囲(ほうい)+自身(じしん)이 나침반 명사와 같은 가나 열을 이루나 뜻은 다름.'),
    ('compass_earthquake','方位磁針','方位地震','ほういじしん','磁針과 地震은 じしん을 공유하는 다른 명사.'),
    ('warbler_ignore_eating','ムシクイ','無視食い','むしくい','無視(むし)+食い(くい)의 재분절. 정상 어명 표기 虫食い와 의미를 구별.'),
    ('wren_miso_segmentation','ミソサザイ','味噌サザイ','みそさざい','味噌(みそ)+サザイ는 같은 가나 열. 공인된 어명 표기를 확인하지 못했으므로 동일 단어 표기로 승인하지 않음.'),
    ('paddle_love','こいで','恋で','こいで','漕ぐ의 て형 こいで와 恋(こい)+で가 같은 가나 열. 다른 의미를 자동 승인하지 않음.'),
    ('paddle_come','こいで','来いで','こいで','来る의 명령형 来い(こい)+で는 こいで와 같은 가나 열. 문법적 의미는 다름.'),
    ('climb_four_oclock_plain','よじ登る','4時登る','よじのぼる','4時(よじ)+登る(のぼる)로 재분절된 전사. よじ登る의 동작 의미와 구별.'),
    ('climb_four_oclock_kanji_plain','よじ登る','四時登る','よじのぼる','四時(よじ)+登る(のぼる)로 재분절된 전사.'),
    ('climb_four_oclock_ascend','よじ登る','4時昇る','よじのぼる','4時(よじ)+昇る(のぼる)의 공통 분절음만 기록. 동작 및 표기 의미를 승인하지 않음.'),
    ('flounder_splendid','カレイ','華麗','かれい','가자미 어명과 화려함은 다른 명사. かれい라는 가나 읽기만 공유.'),
    ('vole_flag','ハタネズミ','旗ねずみ','はたねずみ','旗(はた)+ねずみ의 가나 열은 겹치지만 정상 어명 표기 畑鼠와 다름.'),
    ('fan_inner_circle','うちわ','内輪','うちわ','부채와 내부 사람들의 범위는 별개 단어. 가나 열 うちわ만 공유.'),
    ('fan_topic_segmentation','うちわ','うちは','うちわ','うち+조사 は(わ)로 읽으면 같은 분절음. 정확한 이 어형만 진단하며 は/わ를 일반 치환하지 않음.'),
    ('fan_home_topic','うちわ','家は','うちわ','家를 うち로 읽고 は를 조사로 읽는 경우만 공통 분절음. いえ라는 독음도 있어 조건부.'),
    ('marlin_time_period','マカジキ','マカ時期','まかじき','マカ+時期(じき)의 가나 열이 어명과 겹침. 어명의 정상 표기는 아님.'),
    ('ring_finger_topic','指輪','指は','ゆびわ','指(ゆび)+조사 は(わ)는 指輪(ゆびわ)와 같은 분절음. 의미·조사 구조는 다름.'),
    ('puffin_two_rooms','ニシツノメドリ','二室のめどり','にしつのめどり','二室는 수사 二(に)+室(しつ). 뒤 のめどり와 이어지면 어명과 같은 분절음이지만 뜻은 다름.'),
    ('puffin_numeric_rooms','ニシツノメドリ','2室のめどり','にしつのめどり','2室(にしつ)+のめどり의 재분절. 새 이름의 의미를 승인하지 않음.'),
    ('puffin_cargo_room','ニシツノメドリ','荷室のめどり','にしつのめどり','荷室(にしつ)+のめどり의 재분절. 짐칸과 새 이름은 다른 의미.'),
]

# A possible reading of a polyphonic spelling/title is useful evidence, but
# must not be counted as an established homophone for automatic triage routing.
CONDITIONAL_HOMOPHONES = {'tower_grade','humming_flower_title','bird_counter_numeric_topic',
    'castle_white','falcon_early','fan_home_topic'}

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
    ('apricot_proposal_drawing','あんず','案図','案図를 あんず로 읽을 가능성이 있으나 비표준 합성어 독음을 확정하지 않음.'),
    ('apricot_object_warehouse','あんずを','安蔵','安蔵의 독음 및 원문의 を가 흡수/누락되었는지 미확인. 별도 검증 전 동등 처리하지 않음.'),
    ('apricot_object_dark_warehouse','あんずを','暗蔵','暗蔵의 전체 읽기를 임의로 あんずを에 맞추지 않음. 원문의 목적격도 확인 필요.'),
    ('farm_brain_shape','農場','脳状','脳+状의 音을 조합하면 のうじょう일 수 있으나 비표준 합성어 전체의 독음은 미확인.'),
    ('scallop_supplement_vertical','ホタテ','補縦','補(ほ)+縦(たて) 가능성만으로 비표준 합성어 독음을 확정하지 않음.'),
    ('turtledove_wood_ground','キジバト','木地場と','木地(きじ)+場(ば)+と로 분절했을 가능성. 전체 표기의 통상 독음은 미확인.'),
    ('turtledove_abuse','キジバト','キジ罵と','罵를 ば로 읽으면 맞지만 비표준 혼합 어형의 실제 독음은 미확인.'),
    ('flashlight_gathering_tradition','懐中電灯','会中伝統','会中의 전체 읽기를 원문에 맞춰 선택하지 않음. 電灯/伝統의 동음만으로 전체를 승인하지 않음.'),
    ('bowl_bay','お椀','お湾','湾의 字音 わん을 선택할 가능성은 있으나 비표준 お湾의 실제 독음은 미확인.'),
    ('compass_law_intent','方位磁針','法意自身','法意의 독음을 직접 확정하지 않았으며, 自身/磁針의 동음만으로 전체를 승인하지 않음.'),
    ('compass_release_residence','方位磁針','放居自身','放居의 비표준 합성어 읽기가 불확실함. 自身/磁針의 동음만으로 전체를 승인하지 않음.'),
    ('compass_clothes_earthquake','方位磁針','保衣地震','保衣의 독음과 원문의 장모음을 임의로 맞추지 않음. 地震/磁針 부분만 동음 가능.'),
    ('quinoa_lexical_variant','キヌア','キノア','공식 자료에 같은 식물의 キヌア/キノア 표기가 병기되지만 ぬ/の라는 모음 차이가 있으므로 발음 동등은 승인하지 않음.'),
    ('seahorse_stand_word','タツノオトシゴ','立つの落とし語','立つ(たつ) 및 落とし+語(ご)의 재분절 가능성. 전체가 어명 표기라는 근거는 없어 조건부 검토.'),
    ('memo_eye_particle_suffix','メモ帳','目も丁','目(め)+も+丁(ちょう) 가능성만으로 비표준 분절의 읽기를 승인하지 않음.'),
    ('puffin_west_port','ニシツノメドリ','西津のめどり','西津는 지명/성명 읽기가 여러 가지일 수 있음. 원문에 맞춰 にしつ로 고정하지 않음.'),
    ('puffin_west_horn','ニシツノメドリ','西角めどり','西角를 にしつの로 읽으면 같은 어명일 가능성이 있으나 이번 검수에서 권위 있는 표기 근거가 확인되지 않아 승인 보류.'),
    ('beige_rice_beast','ベージュ','米獣','米獣의 전체 독음 미확인. 米를 べい, 獣를 じゅう로 골라도 원문의 어말 길이와 같다고 단정하지 않음.'),
    ('beige_rice_gun','ベージュ','米銃','米銃의 전체 독음 및 원문의 ベージュ와 장모음 대응이 미확인.'),
    ('guava_object_shape','グアバ','具場','具場의 비표준 합성어 읽기를 ぐあば에 맞춰 고르지 않음.'),
    ('guava_leaf_shape','グアバ','具葉葉','具葉葉의 비표준 합성어 읽기와 음절 수가 미확인.'),
    ('toucan_large_chopsticks','オオハシ','大箸','大箸를 おおはし로 읽을 수 있을 가능성은 있으나 전체 어형의 실제 독음·길이가 미확인.'),
    ('peacock_measure','クジャク','苦尺','苦尺의 전체 독음 미확인. 尺를 しゃく/じゃく 중 원문에 맞춰 고르지 않음.'),
    ('halibut_large_table','オヒョウ','大表','大表의 전체 독음 미확인. おおひょう라는 경우에도 원문의 おひょう와 길이 차이가 남을 수 있음.'),
    ('halibut_large_review','オヒョウ','大評','大評의 전체 독음 미확인. 글자별 音을 원문에 맞춰 선택하지 않음.'),
    ('wolf_large_deity','オオカミ','大神','大神는 おおかみ/おおがみ 등 이름·명사 읽기가 가능해 원문과 동음이라고 고정하지 않음.'),
    ('cherry_object_long_kana','さくらんぼを','さくらんぼう','장모음 표기/분절일 수 있으나 원문의 목적격 を가 별도 표기되지 않음. 조사 생략 여부를 승인하지 않음.'),
    ('cherry_object_long_mark','さくらんぼを','サクランボー','ぼを의 모음 연속을 장음으로 기록했을 가능성. 목적격과 명사의 경계를 자동 동등 처리하지 않음.'),
    ('raccoon_river_gap','アライグマ','洗い河間','洗い河間의 전체 독음과 유성이 미확인. 글자별 읽기를 あらいぐま에 맞춰 고르지 않음.'),
    ('squid_how_polyphonic','イカ','如何','如何에는 いかが/いかん/どう 등 여러 읽기가 있음. 이 문맥에서 イカ와 같은 발음이라고 단정하지 않음.'),
]

# Exact source-bound diagnostic long-vowel/filled-pause spellings. These never
# become safe aliases, and only explain an attempt if the whole sentence matches.
LENGTH_SPELLINGS = [
    ('blanket_long_spelling','毛布','モーフ','もうふ를 モーフ로 전사한 장모음 표기 가능성. 다른 단어 모ーフ 및 녹음의 길이를 문자열만으로 승인하지 않음.'),
    ('parrot_long_spelling','オウム','オーム','おうむ/おーむ의 장모음 표기가 겹칠 수 있으나 オーム는 다른 명사도 있음. 별도 검토.'),
    ('coyote_long_spelling','コヨーテ','こようて','よー/よう의 장모음 표기 가능성을 기록하되 실제 길이·억양 일치는 승인하지 않음.'),
    ('marmot_long_segmentation','マーモット','まあもっと','まー/まあ의 장모음 표기 및 단어 재분절 가능성. 동물명과 간투사·부사의 의미는 별개.'),
    ('wolf_hair_long_segmentation','オオカミ','おー髪','おお/おー의 장모음 표기와 髪(かみ)의 재분절 가능성. 정상 동물명 표기로 승인하지 않음.'),
    ('wolf_deity_long_segmentation','オオカミ','おー神','おお/おー의 장모음 표기와 神(かみ)의 재분절 가능성. 정상 동물명 표기로 승인하지 않음.'),
    ('there_added_initial_length','あそこに','ああそこに','원문의 あ에 추가 あ가 기록됨. 지시어 앞의 늘임/간투사 여부는 추가 검증 필요.'),
    ('that_tree_filler_length','あの背','あのー背','원문의 지시어 あの 뒤에 장음이 기록됨. 문맥을 없애는 일반 장음 삭제는 하지 않음.'),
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
    ('puffin_word','ニシツノメドリ',r'日出','にしつのめどり의 일부가 다른 단어로 전사됨. 日出의 읽기를 원문에 맞춰 고르지 않음.'),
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
    ('water_request_omission','少しください',r'すくざかさい','すこしください의 여러 음절이 다른 소리로 전사됨.'),
    ('robin_statement_ending','コマドリを見つけたよ',r'見つけたえよ|見つけた絵を','見つけたよ의 어말에 다른 모음/목적격이 기록됨. コマ撮り라는 명사 변화도 별도 보존.'),
    ('towel_missing_vowel','タオル。',r'^とる$|^撮る$','たおる의 첫 모음·음절이 줄어들어 とる로 전사됨.'),
    ('taste_meaning_word','味見',r'意味して|見してみてみて|出しみ|出し見|重みして|かさみして|馴染みして|なじみして','あじみ가 いみ/み/だしみ/かさみ/なじみ 등으로 바뀌거나 음절이 누락·반복됨.'),
    ('hop_plain_reading','片足で跳ぶ',r'片足で(とーぶ|頭部|勝負|しょぶ|そぶ)','跳ぶ(とぶ)와 다른 장모음·자음·동작 명사 전사.'),
    ('plum_word_and_particle','プラムを',r'ぷらもー|ぷらもを','ぷらむを가 ぷらも 계열로 전사되어 어말 모음 또는 목적격 경계가 달라짐.'),
    ('tower_short_or_extra','塔。',r'^と$|^とーく$','とう의 장모음이 빠지거나 다른 어말 く가 추가됨.'),
    ('bakery_omission','パン屋',r'ぱいやー','ぱんや의 ん 및 모음 길이가 다른 전사.'),
    ('shark_vowel','サメ',r'染め','さめ가 そめ라는 다른 단어로 전사됨.'),
    ('pear_geminate_word','梨。',r'なっしー|よし','なし에 촉음·장음이 추가되거나 다른 단어 よし로 전사됨.'),
    ('owl_long_vowel','フクロウ',r'袋','ふくろう가 ふくろ라는 다른 명사로 전사됨. 마지막 장모음은 없애지 않음.'),
    ('draw_different_verb','描いて',r'変えて|帰って|効いて|聞いて|切って|受け入れて','かいて/えがいて가 かえて/かえって/きいて/きって/うけいれて 등 다른 동사로 전사됨.'),
    ('marker_vowel','マーカー',r'まあこう|まーこー','まーかー의 마지막 모음이 こう 계열로 전사됨.'),
    ('bridge_geminate_length','橋。',r'はっしー','はし에 촉음·장음이 추가된 전사.'),
    ('ruler_definition_cake','定規',r'定義|けーき','じょうぎ가 ていぎ/けーき라는 다른 명사로 전사됨.'),
    ('goose_manager','ガチョウ',r'課長','がちょう가 かちょう로 전사됨. 첫 자음의 유성 차이를 보존.'),
    ('picturebook_phone','絵本',r'iPhone','えほん이 상품명 iPhone으로 바뀌어 전사됨.'),
    ('squirrel_initial','リス',r'椅子|いっす','りす의 첫 자음이 빠지거나 촉음이 추가됨.'),
    ('duck_added_length','カモ',r'かもー|かもう','かも에 없는 긴 모음이 기록됨. 羽/話의 동음과 별개.'),
    ('aquarium_word','水族館',r'再続感|催俗感','すいぞくかん과 다른 표기가 기록되고 あの도 다른 간투사로 대체됨.'),
    ('walrus_vowel_or_word','セイウチ',r'せうち|背内|聖位置|聖地','せいうち에서 い가 누락되거나 せいいち/せいち 등 다른 음절로 전사됨.'),
    ('deer_word','シカ。',r'しっこ|^45$','しか가 しっこ 또는 숫자열 4、5로 전사됨.'),
    ('eraser_knight_shore','消しゴム',r'騎士ごむ|岸ごむ','けしごむ가 きしごむ로 전사됨. け/き 모음 차이를 보존.'),
    ('squid_geminate','イカだよ',r'いっかだよ','いか에 없는 촉음이 기록됨.'),
    ('march_new_word_forms','行進',r'可信心|過疾心|いしんす|一寝室|一進|維新|おこいしん|おこぎしん','こうしん과 다른 음절 수·모음·어형의 전사가 관찰됨. 更新의 동음 사례와 다름.'),
    ('apricot_safety_stability','あんず',r'安全|安定','あんず가 あんぜん/あんてい 등 다른 명사로 전사됨.'),
    ('divide_missing_initial','分けて食べよう',r'あげて食べよう','わけて가 あげて로 전사되어 동작·자음이 달라짐.'),
    ('moose_voicing','ヘラジカ',r'減らじが|へらじが','へらじか의 か가 が로 전사됨.'),
    ('lake_demonstrative','あの湖',r'この水み|おぬみずうみ','あの가 この/おぬ로 달라짐. 첫 전사는 湖의 표기와 모음도 불확실함.'),
    ('crawl_plain_omission','はう',r'^はぁ$|^はあうーん$|私たちはああ|私たちはうこと|わたしたちはおこと','はう의 は/う가 빠지거나 다른 모음으로 전사됨. 私たちは는 주제 조사까지이므로 뒤 동사 누락을 허용하지 않음.'),
    ('crawl_waru','はって',r'割って','はって가 わって라는 다른 동사로 전사됨.'),
    ('toast_consonant_particle','トーストを',r'ぽーすと|通すと少し','とーすとを의 첫 자음이 달라지거나 목적격 を가 표기되지 않음.'),
    ('hawk_vowels','タカ。',r'とこう','たか와 다른 모음·길이 전사.'),
    ('brush_consonant','筆',r'^きって$|^知って$|青い日で','ふで가 きって/しって/ひで 계열로 전사됨.'),
    ('playground_consonant','遊び場',r'あそうぴーぱ|あそぴーば','あそびば의 모음·자음·길이가 다른 전사.'),
    ('blanket_added_honorific','毛布',r'私のお毛布','원문의 私の毛布에 없는 お가 추가됨.'),
    ('heron_vowel_word','サギ',r'そっき|そーきー|作業','さぎ와 다른 모음·촉음·어말 또는 さぎょう라는 다른 단어 전사.'),
    ('yard_vowels','庭。',r'にゅーうぉー|^2は$','にわ와 다른 모음·길이 또는 숫자+조사로 전사됨. 2를 に라 읽어도 は의 기능은 미확인.'),
    ('bivalve_unvoiced_kana','二枚貝',r'2枚かい','にまいがい의 がい가 かい로 전사됨.'),
    ('meal_particle_change','お昼ご飯を食べる',r'お昼ご飯も食べる','목적격 を가 첨가·대조 조사 も로 바뀜. 의미 차이가 있어 정규화하지 않음.'),
    ('market_ground_word','市場',r'地上','장소 문맥의 いちば가 ちじょう라는 다른 명사로 전사됨.'),
    ('gold_other_colors','金色',r'^白$|しーろー|黄色|ちょい色|ちゅーん色','きんいろ가 다른 색명·모음으로 전사됨.'),
    ('oyster_extended_speech','カキ。',r'^かっきー','かき에 촉음·장음이 추가되고 원문에 없는 긴 발화가 이어짐. ASR 환각 여부도 추가 검증 대상.'),
    ('crown_initial_consonant','王冠',r'ごうかん|悟空','おうかん과 다른 첫 자음·명사 전사.'),
    ('silver_yellow_kana','銀色',r'^きーろー$|^きいろ$','ぎんいろ가 きいろ 계열의 다른 색명으로 전사됨.'),
    ('chair_more_word','椅子',r'一層','いす가 いっそう라는 다른 단어로 전사됨.'),
    ('parrot_open_word','オウム',r'おーぷん','おうむ와 おーぷん은 자음·음절이 다름.'),
    ('postcard_geminate','はがき。',r'はがっき','はがき에 촉음이 추가된 전사.'),
    ('pigeon_long_vowel','ハト',r'はーと','はと에 없는 긴 모음이 기록됨.'),
    ('indigo_omitted_vowel','藍色',r'^あいいよ$|あいろー','あいいろ의 음절·모음이 누락되거나 길이가 달라짐.'),
    ('smile_vowels','ほほえんで',r'ほうほうえんで','ほほえんで의 앞부분에 う가 추가되어 다른 길이로 전사됨.'),
    ('bird_counter_rank','一羽',r'一位は|1位は|一番|一応|位置を|1を','いちわ와 다른 いちいわ/いちばん/いちおう/いちを 계열 전사. 羽/話의 동음과 구별.'),
    ('flashlight_middle','懐中電灯',r'最中電灯|体中電灯|対中電灯','かいちゅう가 さいちゅう/たいじゅう/たいちゅう 등의 다른 명사로 전사됨.'),
    ('laugh_vowels','笑う',r'うぉろー|わろー','わらう와 다른 첫/둘째 모음·길이 전사.'),
    ('wapiti_geminate','ワピチ',r'わっぴっち|にはぴっち|わっぴち','わぴち에 없는 촉음이 기록됨. に+は+ピチ의 단순 재분절과 구별.'),
    ('bowl_number','お椀を一つ',r'^1を1つ$','おわん이 숫자 1로 대체됨. 일본어 いち와 おわん은 같지 않음.'),
    ('bowl_repetition','お椀を描いてください',r'おわんねーおわんに|お椀ねお椀に','명사와 ね/に가 원문에 없는 형태로 반복·추가됨.'),
    ('flute_repeated_vowel','笛。',r'^ふ[ぅう]+$','ふえ의 え가 없고 う 모음이 길게 반복됨. ASR 환각 가능성도 함께 검증해야 함.'),
    ('bison_consonant','バイソン',r'だいそん','ばいそん의 첫 자음이 だ로 달라진 전사.'),
    ('navy_syllables','紺色',r'そーん色|そんいろー|そう色|損色','こんいろ의 첫 자음·모음 길이가 다른 전사.'),
    ('compass_other_words','方位磁針',r'後遺自信|防衛自身|放映自身','ほういじしん이 こうい/ぼうえい/ほうえい 등 다른 단어로 전사됨. 包囲自身의 동음과 구별.'),
    ('humming_particle_word','鼻歌を歌って',r'花歌と歌って|花歌堂を歌って','を가 と로 달라지거나 堂 등 다른 음절이 추가됨. 花歌의 조건부 동음만으로 전체를 승인하지 않음.'),
    ('strawberry_counter','いちごを一つ',r'1号を1つ','いちご가 いちごう로 길어진 다른 단어 전사.'),
    ('strawberry_initial_omission','いちごだよ',r'ちごだよ','いちご의 첫 い가 누락됨.'),
    ('fork_pork','フォーク',r'ぽーく','ふぉーく와 다른 첫 자음인 ぽーく라는 명사로 전사됨.'),
    ('quinoa_glide','キヌア',r'きぬわ','きぬあ의 あ가 わ로 전사됨. 같은 음식일 가능성과 원고의 음절 일치는 구분.'),
    ('hare_ending','ノウサギ',r'脳先','のうさぎ 대신 다른 글자 先가 기록됨. 통상 さき라면 유성 차이가 있으며 임의로 さぎ를 선택하지 않음.'),
    ('ray_syllables','アカエイ',r'^赤へ$|赤いを|赤い絵','あかえい의 えい 부분이 다른 모음·자음·단어로 전사됨.'),
    ('clock_geminate','時計',r'とっけー','とけい에 없는 촉음이 추가됨.'),
    ('fluorescent_syllables','蛍光ペン',r'けっこうぺん|げこーぺん','けいこうぺん의 모음·촉음·첫 자음이 달라짐.'),
    ('wren_more_vowels','ミソサザイ',r'味噌素材|味噌ささい|みささざい','みそさざい가 みそそざい/みそささい/みささざい로 전사됨. 味噌サザイ의 동음과 구별.'),
    ('manta_mount_word','マンタ',r'まうんと|まうんたー','まんた에 없는 모음·어말이 기록됨.'),
    ('skunk_vowel','スカンク',r'すこんく','すかんく의 か가 こ로 달라짐.'),
    ('spinach_object_omission','ほうれん草をもう少し',r'ほうれん草もう少し','목적격 を가 누락됨. 뜻을 이해할 수 있어도 원문 일치로 승인하지 않음.'),
    ('existence_ending_repetition','鉛筆削りがあるよ',r'あるやある|ありゃある','あるよ의 종결부가 바뀌거나 반복됨.'),
    ('vest_consonant','ベスト',r'^ですと$|^ぴすと$','べすとの 첫 자음·모음이 달라짐.'),
    ('paddle_noun_or_tool','パドルでこぐ',r'かーどる|ぱーどる|工具','ぱどる의 길이·자음이 달라지거나 こぐ가 こうぐ라는 다른 명사로 전사됨.'),
    ('cranberry_repeated_vowel','クランベリー',r'^く[ぅう]+$','くらんべりー의 대부분이 없고 모음이 길게 반복됨. ASR 환각 가능성도 추가 검증 대상.'),
    ('calculator_legend','電卓',r'伝説|天徳','でんたく가 でんせつ/てんとく라는 다른 명사로 전사됨.'),
    ('poncho_ending_omission','ポンチョ',r'ぽんちを','ぽんちょ의 요음 ょ가 누락되어 다른 어말로 전사됨.'),
    ('puffin_new_syllables','ニシツノメドリ',r'西津のめーどりー|二筆の目取り|にすつのめどり|日説の目撮り','にしつのめどり와 다른 자음·모음 길이·단어 전사. 二室/荷室のめどり의 동음 및 西津의 독음 불확실성과 별개.'),
    ('bandage_more_words','絆創膏',r'絆方向|絆子|絆王子|絆横行','ばんそうこう 대신 絆를 포함한 다른 어형이 전사됨. 한자별 독음을 원문에 맞춰 재조합하지 않음.'),
    ('cod_extra_object_vowel','タラを',r'たらおを','たらを가 たらおを로 기록되어 お 모음이 하나 더 있음.'),
    ('pomegranate_word','ざくろ',r'さあ黒|^さくろ$|桜','ざくろ의 유성·모음 또는 단어 자체가 달라짐.'),
    ('tall_tree_vowel','背の高い',r'さの高い|差の高い','せのたかい의 せ가 さ로 달라짐.'),
    ('opossum_extra_word','オポッサム',r'おぽす様','おぽっさむ의 촉음·어말이 달라짐.'),
    ('penguin_missing_end','ペンギン。',r'^ぺんぎ$|^天気$','ぺんぎん의 어말 ん이 빠지거나 てんき라는 다른 단어로 전사됨.'),
    ('herring_machine','ニシン',r'みしん','にしん의 첫 자음이 달라져 みしん으로 전사됨.'),
    ('stoat_different_word','オコジョ',r'お腹上|ご故障','おこじょ와 다른 단어·음절 수의 전사.'),
    ('paintbrush_omission_new','絵筆',r'絵園末|絵円末|私の青い絵$|私の青い家$','えふで의 ふで가 빠지거나 다른 어형이 이어짐.'),
    ('ivory_more_words','象牙色',r'しょーをあいろー|しょうあいろ|超外色|蝶が色|調和色|蝶色|長が色|上階色|錠花色|障害色|生姜色','ぞうげいろ의 자음·모음 또는 색명 어형이 달라짐.'),
    ('sardine_place','イワシ',r'岩所|居場所','いわし가 いばしょ 계열 다른 명사로 전사되고 목적격도 일부 달라짐.'),
    ('guava_glide_or_vowel','グアバ',r'ぐわば|ぐわゔぁ|ぐわぼわ','ぐあば의 모음·반모음·음절이 다른 전사. 같은 과일을 가리킬 가능성과 원고 음절 일치는 구분.'),
    ('toucan_short_vowel','オオハシ',r'お箸','おおはし의 첫 장모음이 줄어든 다른 명사 おはし로 전사됨.'),
    ('waterfall_time','滝',r'時に行','たき가 とき라는 다른 명사로 전사됨.'),
    ('anchovy_missing_vowel','カタクチイワシ',r'かたくちぃわし|かたくちわし|肩口癒し|片口癒し','かたくちいわし의 い가 축약되거나 わし가 다른 소리/단어로 전사됨. 작은 ぃ를 일반적으로 지우지 않음.'),
    ('magnet_resignation','磁石',r'辞職|辞色','じしゃく가 じしょく 계열의 다른 단어로 전사됨.'),
    ('just_now_geminate_omission','たった今',r'^たた今','たった의 촉음이 빠진 전사. 문장부호 삭제로 복원하지 않음.'),
    ('bronze_more_words','青銅色',r'はいおどん色|灰うどん色|うぉーどん色|はうど色|羽織色','せいどうしょく과 다른 모음·자음·음절의 색명 전사.'),
    ('choose_ending','選ぶよ',r'選びよ|選びよう','えらぶよ의 ぶ가 び로 바뀌거나 어말 모음이 추가됨.'),
    ('bracelet_vowels','ブレスレット',r'ぶるすれっと|ぶるすれっど','ぶれすれっと의 모음 또는 마지막 유성이 달라짐.'),
    ('flounder_other_words','カレイ',r'軽い|彼を','かれい가 かるい/かれ라는 다른 단어로 전사됨.'),
    ('tangerine_end_particle','タンジェリン',r'たんじぇりーも','たんじぇりんを의 ん 및 목적격 を가 달라짐.'),
    ('skirt_vowel','スカート',r'すこーと','すかーとの か가 こ로 바뀐 전사.'),
    ('map_cheese','地図',r'ちーず','ちず의 ち가 장모음으로 기록되어 치즈를 뜻하는 다른 명사가 됨.'),
    ('turkey_missing_syllables','七面鳥',r'地面長|市面鳥|紙面鳥居','しちめんちょう의 ち가 빠지거나 어말 음절이 더해진 전사.'),
    ('basil_consonant_or_verb','バジル',r'たじる|まじ量|味見せても','ばじる의 첫 자음·어말 또는 あじみして가 あじみせて로 달라짐.'),
    ('chart_syllables','図表',r'ずっぴょ|絶表','ずひょう의 촉음·자음·어형이 달라짐.'),
    ('square_place_vowels','広場',r'きーろーばー','ひろば와 다른 첫 자음 및 모음 길이 전사.'),
    ('go_omission','広場に行ってもいい',r'広場にってもいい|ひろばにてぃもい','に行ってもいい의 い 또는 동사 구절 일부가 누락·변형됨.'),
    ('swordfish_geminate','メカジキ',r'めっかじき','めかじき에 없는 촉음이 추가됨.'),
    ('swordfish_added_initial','メカジキ',r'おめかじき|梅花敷','めかじき 앞에 お가 추가되거나 다른 한자 어형이 기록됨.'),
    ('ginger_vowels','ショウガ',r'しゅーがー','しょうが가 しゅーがー로 전사되어 모음·길이가 달라짐.'),
    ('meal_honorific_omission','自分のお昼ご飯',r'自分の昼ご飯','원문의 お昼ご飯에서 お가 누락됨. 뜻의 근접성과 원문 음절 일치는 별개.'),
    ('crimson_more_syllables','深紅',r'きかべー|ひかべに|ふかぱゆ|ふくべじ|ふかべり|深目|深部|ふかぺれ|深ぶり','しんく와 다른 모음·음절 수·어형의 전사.'),
    ('fan_extra_speech','うちわ。',r'^うちはへ','명사 뒤에 원문에 없는 여러 음절이 이어짐. ASR 환각 가능성도 검증 대상.'),
    ('fan_inner_talk_or_vessel','うちわ',r'内話|器を','内話의 사전 독음은 ないわ, 器는 うつわ. 원문의 うちわ에 맞춰 다른 독음을 고르지 않음.'),
    ('ring_object_particle','指輪。',r'^指を$','ゆびわ가 ゆびを로 전사됨. 마지막 わ/を 음절이 다름.'),
    ('garlic_syllable_omission','ニンニク',r'にんく','にんにく의 두 번째 に가 누락됨.'),
    ('kingfisher_more_vowels','カワセミ',r'こーすみー?|こーすみ','かわせみ의 앞 두 음절과 모음·길이가 달라짐.'),
    ('wharf_more_syllables','船着き場',r'船ちきば|ぷねいちきば|ふねくす基売','ふなつきば와 다른 자음·모음·어형의 전사.'),
    ('vermilion_more_syllables','朱色',r'朱色いらん|しゅいろーいらん|ちゅいろ|しーる','しゅいろ 또는 をえらんで의 음절이 빠지거나 다른 자음·명사로 전사됨.'),
    ('jogging_consonant','ジョギング',r'ちょきんぐ','じょぎんぐ의 유성 자음이 ちょきんぐ로 달라짐.'),
    ('big_picture_place_name','この大きな絵',r'この沖縄','このおおきなえ가 지명 このおきなわ로 전사되어 음절·의미가 달라짐.'),
    ('toucan_added_final_length','オオハシ',r'おーはしー','앞의 おお/おー는 장음 표기 가능성이지만 마지막 しー에는 원문에 없는 길이가 기록됨.'),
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
    dict(rules=['raccoon_partial_kana'],
        url='https://www.kanjipedia.jp/kotoba/0001053500',publisher='日本漢字能力検定協会 漢字ペディア',
        note='The アライグマ entry explicitly permits 洗い熊. 洗いグマ retains the same latter reading in kana.'),
    dict(rules=['barracuda_partial_kana'],
        url='https://kotobank.jp/word/%E9%AC%BC%E9%AD%B3-453681',publisher='小学館 デジタル大辞泉',
        note='鬼魳 is おにかます. 鬼かます preserves the same word with kana for 魳.'),
    dict(rules=['wharf_partial_kana'],
        url='https://kotobank.jp/word/%E8%88%B9%E7%9D%80%E3%81%8D%E5%A0%B4-619947',publisher='小学館 デジタル大辞泉',
        note='船着き場 is ふなつきば. The reviewed partial spelling replaces 着き with つき only.'),
    dict(rules=['tiptoe_kanji'],
        url='https://kotobank.jp/word/%E7%88%AA%E5%85%88-572404',publisher='小学館 デジタル大辞泉',
        note='爪先 is つまさき and denotes the tips of the toes.'),
    dict(rules=['paddle_plain_kanji'],
        url='https://www2.ninjal.ac.jp/dictionaries/IPALBV/pdf_dir/%E3%81%93%E3%81%90.pdf',publisher='国立国語研究所 IPAL 基本動詞',
        note='The verb こぐ is written 漕ぐ for the paddling/rowing action.'),
    dict(rules=['puffin_cargo_room'],
        url='https://nikkoku-tomonokai.japanknowledge.jp/detail.php?id=138915',publisher='小学館 日本国語大辞典 日国友の会',
        note='The entry explicitly gives 荷室 as にしつ. This supports the diagnostic homophone segmentation 荷室+のめどり, not bird-name meaning.'),
    dict(rules=['quinoa_lexical_variant'],
        url='https://www.maff.go.jp/j/syouan/kijun/codex/pdf/67th_shiryou.pdf',publisher='農林水産省',
        note='キヌア（キノア） are listed for the same food. The ぬ/の phonetic difference remains review-only.'),
    dict(rules=['fan_inner_talk_or_vessel'],
        url='https://kotobank.jp/word/%E5%86%85%E8%A9%B1-668796',publisher='小学館 デジタル大辞泉',
        note='内話 is ないわ. The code does not assign it うちわ to match the source.'),
    dict(rules=['honey_kanji_after_today'],
        url='https://kotobank.jp/word/%E8%9C%82%E8%9C%9C-114840',publisher='小学館 デジタル大辞泉',
        note='蜂蜜 is はちみつ. The alias preserves the same lexical word and every particle.'),
    dict(rules=['navy_partial_kana'],
        url='https://kotobank.jp/word/%E7%B4%BA-505765',publisher='小学館 デジタル大辞泉',
        note='紺 is こん, and 紺色 is こんいろ; the partial spelling こん色 changes only kanji to its kana reading.'),
    dict(rules=['squid_how_polyphonic'],
        url='https://kotobank.jp/word/%E5%A6%82%E4%BD%95-430876',publisher='小学館 デジタル大辞泉／精選版 日本国語大辞典',
        note='如何 has multiple lexical readings. It is kept uncertain rather than assigned a convenient イカ homophone.'),
]

def apply_rules(source, text, rules):
    result=safe.normalized(text); applied=[]
    for rule in rules:
        code, expected, observed, *detail=rule
        if expected in source and safe.normalized(observed) in result:
            result=result.replace(safe.normalized(observed),safe.normalized(expected))
            applied.append(dict(rule=code,source_fragment=expected,observed_fragment=observed,
                source_preferred_reading=safe.reading(expected),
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
    length_text,length_rules=apply_rules(source,uncertain_text,LENGTH_SPELLINGS)
    after_length=safe.classify(source,length_text)
    uncertain_extensions=[suffix for suffix in ('ー','ぁ','あ','ぉ','お','う')
        if (uncertain or conditional) and uncertain_text.endswith(suffix)
        and safe.verifyequivalent(source,uncertain_text[:-1])]
    issues=[dict(rule=code,source_fragment=fragment,source_preferred_reading=safe.reading(fragment),basis_ko=note)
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
        if length_rules and after_length['equivalent']:
            length_candidates.append(dict(kind='declared_long_vowel_spelling_or_pause',evidence=length_rules,
                includes_uncertain_reading=bool(uncertain or conditional)))
        if uncertain_extensions:
            length_candidates.append(dict(kind='final_extension_after_uncertain_spelling',observed_suffixes=uncertain_extensions))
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
        uncertain_spelling_with_final_lengthening=bool(uncertain or conditional) and (after_uncertain['kind']=='review_final_lengthening' or bool(uncertain_extensions)),
        uncertain_spelling_with_long_vowel_variant=bool(uncertain or conditional) and bool(length_rules) and after_length['equivalent'],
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
        or a['homophone_conditional_reading_match'] or a['uncertain_spelling_with_final_lengthening']
        or a['uncertain_spelling_with_long_vowel_variant']]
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
    return dict(category=category,source_preferred_reading=safe.reading(source),
        source_reading_alternatives=[dict(source_fragment=word,readings=list(readings))
            for word,readings in safe.READINGS.items() if len(readings)>1 and word in source],
        reading_note='Declared course reading only; not evidence of what was spoken. Kana particles retain their written form.',
        safe_written_equivalence=bool(safe_indices),safe_attempt_indices=safe_indices,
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

def write_candidates(report,output_path):
    """Export exact bound candidates for generation/comparison, never approval."""
    selected=[r for r in report['results'] if r['triage']['suggested_regeneration_candidate']]
    value=dict(schema='chagok-ja-asr-candidate-cohort/v1',version=VERSION,
        input_sha256=report['input_sha256'],triage_report_sha256=c.sha(c.encoded(report)),
        manuscript_sha256=report['manuscript_sha256'],rows=len(selected),
        selection='category == regeneration_candidate_pending_audio',
        ids=[r['id'] for r in selected],audio_listened=False,
        pronunciation_defects_confirmed=0,automatic_approval=False,publication_allowed=False,
        purpose='Candidate generation and comparison with additional evidence. No automatic replacement or mandatory listening prerequisite.',
        results=selected)
    c.write_json(output_path,value)
    return value

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--homophones-output',required=True);p.add_argument('--manuscript')
    p.add_argument('--baseline',help='Optional previous subset/report for an evidence-preserving before/after report')
    p.add_argument('--followup-output')
    p.add_argument('--candidates-output',help='Optional exact candidate cohort for further generation/comparison, not approval')
    a=p.parse_args()
    p.error('--baseline and --followup-output must be supplied together') if bool(a.baseline)!=bool(a.followup_output) else None
    report=triage(a.input,a.output,a.homophones_output,a.manuscript)
    if a.baseline:followup(a.baseline,a.followup_output)
    if a.candidates_output:write_candidates(report,a.candidates_output)

if __name__=='__main__':main()
