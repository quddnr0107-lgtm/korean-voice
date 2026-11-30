
const specials=[
['물 부탁하기',['Water.','Some water.','Some water, please.','Cold water, please.','Some cold water, please.','Can I have water?','Can I have some water?','Can I have some cold water?','Can I have some cold water, please?','Mom, can I have some cold water, please?','Mom, can I have some cold water before we leave?','Mom, can I have some cold water, please, before we leave for soccer practice?']],
['길 찾기',['Help.','Help, please.','I need help.','I need some help.','I need help finding something.','I need help finding my way.','I need help finding my way back.','I need help finding my way back there.','I need help finding my way back to the hotel.','I need help finding my way back to our hotel, please.','I need help finding my way back to the hotel where we stayed.','I need help finding my way back to the hotel where my family is staying.']]
];
const groups=[
['간식 나누기','apple peach plum pear banana mango orange apricot nectarine kiwi melon papaya fig lemon lime cherry date grape strawberry blueberry blackberry raspberry cranberry pineapple pomegranate coconut persimmon guava grapefruit tangerine clementine mandarin avocado','a|Look, A|I see A|I have A|I have A here|I brought A today|I brought A to share|I brought A to share today|I brought A to share with you|I brought A to share with you today|I brought A to share with you after lunch|I brought A to share with you after we finish eating our lunch'],
['동물 관찰','fox bear wolf owl rabbit squirrel deer moose raccoon otter beaver badger hedgehog mole bat mouse elk bison lynx hare weasel skunk porcupine chipmunk opossum marmot stoat wolverine coyote bobcat cougar vole shrew','a|Look, A|There is A|I can see A|I can see A outside|I can see A over there|I can see A near the trees|I can see A near those tall trees|I can see A moving near those tall trees|I can see A moving quietly near those tall trees|I can see A moving quietly near those tall trees outside|From here, I can see A moving quietly near those tall trees outside'],
['그림 그리기','boat castle tower house bridge train bus truck plane rocket balloon kite crown chair table cup bowl spoon fork plate clock lamp shoe sock hat scarf coat dress shirt skirt boot glove ring','a|Draw A|Please draw A|Can you draw A|Can you draw A here|Can you draw A for me|Can you draw A on paper|Can you draw A on this paper|Can you draw A on this paper first|Can you draw A on this paper with me|Can you draw A on this paper with my pencil|Can you draw A on this paper with my pencil while I watch'],
['음식 맛보기','rice soup pasta bread cheese yogurt oatmeal cereal toast butter honey jam popcorn pudding chocolate salsa hummus couscous quinoa porridge tofu spinach broccoli cabbage lettuce celery corn squash kale parsley basil ginger garlic','Some x|Try some x|Please try some x|May I try some x|May I try a little x|May I try a little x today|May I try a little more x today|May I try a little more x with lunch|May I try a little more x with my lunch|May I try a little more x with my lunch today|May I try a little more x with my lunch at school|May I try a little more x with my lunch at school tomorrow'],
['도구 찾기','pencil pen crayon marker ruler notebook eraser binder folder brush stamp stencil sticker envelope postcard bookmark clipboard calendar journal notepad highlighter sharpener calculator stapler easel sketchbook paintbrush compass magnet map chart label poster','My x|My blue x|Here is my x|Here is my blue x|I found my blue x|I found my blue x today|I found my blue x at school|I found my blue x at school today|I found my blue x at school this morning|I found my blue x at school before class today|I found my blue x at school before our class started|I finally found my blue x at school just before our first class started'],
['새 찾아보기','robin sparrow finch swan goose duck gull eagle hawk falcon heron crane stork parrot pigeon dove crow raven thrush warbler wren swallow swift puffin penguin pelican flamingo toucan peacock turkey quail pheasant kingfisher','a|Spot A|I spotted A|I just spotted A|I just spotted A here|I just spotted A nearby today|I just spotted A in the picture|I just spotted A in this big picture|I just spotted A in this big picture book|I just spotted A in this big picture book today|I just spotted A in this big picture book about birds|I just spotted A in this big picture book about birds from around the world'],
['함께 가기','park library bakery museum zoo aquarium beach lake pool playground garden market farm station harbor airport theater stadium school gym rink mall bookstore cafe restaurant hotel campsite waterfall pond pier plaza playgrounds docks','The x|Visit the x|Please visit the x|Let us visit the x|Can we visit the x|Can we go to the x|Can we go to the x today|Can we go to the x together today|Can we go to the x after breakfast today|Can we go to the x together after breakfast today|Can we go to the x together after we finish breakfast|Can we go to the x together after we finish eating breakfast this morning'],
['색 고르기','red blue green yellow purple orange pink brown gray white black gold silver violet indigo teal turquoise navy coral peach lilac lavender mint burgundy maroon beige ivory cream bronze copper magenta crimson scarlet','Choose x|Choose x today|I choose x|I like x best|I like x the best|I like x for this picture|I like x for this picture today|I like x for the sky in pictures|I might use x for the sky in this picture|I might use x for the sky in my next picture|I might use x for the sky in my next picture too|I think I might use x for the sky in my next picture of home'],
['가방 챙기기','towel bottle swimsuit comb toothbrush jacket sweater raincoat umbrella blanket pillow wallet phone charger camera flashlight whistle compass rope scarf cap vest poncho bandage ticket passport key watch bracelet necklace mask fan pouch','My x|My own x|Pack my x|Please pack my x|Please pack my x today|Please pack my x for me|Please pack my x in my bag|Please pack my x in my bag today|Please pack my x in my little bag today|Please pack my x in my little bag before lunch|Please pack my x in my little bag before we leave|Please pack my x in my little bag before we leave the house this morning'],
['바닷속 탐험','whale dolphin shark turtle seal walrus squid octopus crab lobster clam oyster mussel scallop shrimp prawn jellyfish starfish seahorse stingray manta eel tuna cod salmon herring sardine anchovy flounder halibut swordfish marlin barracuda','a|Look, A|That is A|I can identify A|I can identify A now|I can identify A by sight|I can identify A in a book|I can identify A in my new book|I can identify A in my new picture book|I can identify A in my new book about the sea|I can already identify A in my new book about the sea|I can already identify A in my new picture book about life in the sea'],
['몸 움직이기','jump hop skip run walk dance march crawl spin stretch wave clap nod blink smile laugh sing hum swim skate ski paddle climb swing slide roll kick throw catch bow turn tiptoe jog','We x|We can x|Can we x|Can we x together|Can we x together today|Can we x together again today|Can we x together one more time|Can we x together just one more time|Can we x together just one more time today|Can we x together just one more time before dinner|Can we x together just one more time before we go|Can we x together just one more time before we go back home for dinner']
];
function setFor(day){
if(day<=2)return {topic:specials[day-1][0],lines:specials[day-1][1]};
const [topic,words,templates]=groups[(day-3)%groups.length],word=words.split(' ')[Math.floor((day-3)/groups.length)];
const cap=s=>s[0].toUpperCase()+s.slice(1),article=(/^[aeiou]/.test(word)?'an ':'a ')+word;
const expanded=templates.split('|').map(t=>{let s=t==='a'?article:t.replace(/\bA\b/g,article).replace(/\bx\b/g,word);return cap(s)+(/^(can|may) /i.test(s)?'?':'.')});
return {topic,lines:[cap(word)+'.',...expanded.slice(0,10),expanded[11]]}}

const koSpecial=[
'물.|물 조금.|물 좀 주세요.|찬물 주세요.|찬물 조금 주세요.|물 마셔도 돼요?|물 좀 마셔도 돼요?|찬물 좀 마셔도 돼요?|찬물 좀 주시겠어요?|엄마, 찬물 좀 주시겠어요?|엄마, 우리 출발하기 전에 찬물 좀 마셔도 돼요?|엄마, 축구 연습하러 가기 전에 찬물 좀 주시겠어요?',
'도움.|도와주세요.|도움이 필요해요.|도움이 좀 필요해요.|뭘 찾고 있는데 좀 도와주세요.|길을 찾고 있는데 좀 도와주세요.|돌아가는 길을 찾도록 도와주세요.|그곳으로 돌아가는 길을 찾도록 도와주세요.|호텔로 돌아가는 길을 찾도록 도와주세요.|저희 호텔로 돌아가는 길을 좀 알려 주시겠어요?|우리가 묵었던 호텔로 돌아가는 길을 찾도록 도와주세요.|우리 가족이 묵고 있는 호텔로 돌아가는 길을 찾도록 도와주세요.'];
const vocab=[
'사과 복숭아 자두 배 바나나 망고 오렌지 살구 천도복숭아 키위 멜론 파파야 무화과 레몬 라임 체리 대추야자 포도 딸기 블루베리 블랙베리 라즈베리 크랜베리 파인애플 석류 코코넛 감 구아바 자몽 탄제린 클레멘타인 만다린 아보카도',
'여우 곰 늑대 올빼미 토끼 다람쥐 사슴 말코손바닥사슴 라쿤 수달 비버 오소리 고슴도치 두더지 박쥐 생쥐 와피티사슴 들소 스라소니 산토끼 족제비 스컹크 호저 줄무늬다람쥐 주머니쥐 마멋 북방족제비 울버린 코요테 붉은스라소니 퓨마 들쥐 땃쥐',
'배 성 탑 집 다리 기차 버스 트럭 비행기 로켓 풍선 연 왕관 의자 탁자 컵 그릇 숟가락 포크 접시 시계 램프 신발 양말 모자 목도리 외투 원피스 셔츠 치마 부츠 장갑 반지',
'밥 수프 파스타 빵 치즈 요구르트 오트밀 시리얼 토스트 버터 꿀 잼 팝콘 푸딩 초콜릿 살사소스 후무스 쿠스쿠스 퀴노아 죽 두부 시금치 브로콜리 양배추 양상추 셀러리 옥수수 호박 케일 파슬리 바질 생강 마늘',
'연필 펜 크레용 마커 자 공책 지우개 바인더 서류철 붓 도장 스텐실 스티커 봉투 엽서 책갈피 클립보드 달력 일기장 메모장 형광펜 연필깎이 계산기 스테이플러 이젤 스케치북 붓 나침반 자석 지도 도표 라벨 포스터',
'울새 참새 되새 백조 거위 오리 갈매기 독수리 매 송골매 왜가리 두루미 황새 앵무새 집비둘기 산비둘기 까마귀 큰까마귀 지빠귀 솔새 굴뚝새 제비 칼새 퍼핀 펭귄 펠리컨 홍학 큰부리새 공작 칠면조 메추라기 꿩 물총새',
'공원 도서관 빵집 박물관 동물원 수족관 해변 호수 수영장 놀이터 정원 시장 농장 역 항구 공항 극장 경기장 학교 체육관 스케이트장 쇼핑몰 서점 카페 식당 호텔 야영장 폭포 연못 부두 광장 놀이터들 선착장들',
'빨간색 파란색 초록색 노란색 보라색 주황색 분홍색 갈색 회색 흰색 검은색 금색 은색 제비꽃색 남색 청록색 옥색 감색 산호색 복숭아색 라일락색 연보라색 민트색 버건디색 적갈색 베이지색 상아색 크림색 청동색 구리색 자홍색 진홍색 다홍색',
'수건 물병 수영복 빗 칫솔 재킷 스웨터 비옷 우산 담요 베개 지갑 휴대폰 충전기 카메라 손전등 호루라기 나침반 밧줄 목도리 모자 조끼 판초 반창고 표 여권 열쇠 손목시계 팔찌 목걸이 마스크 부채 주머니',
'고래 돌고래 상어 거북이 물범 바다코끼리 오징어 문어 게 바닷가재 조개 굴 홍합 가리비 새우 왕새우 해파리 불가사리 해마 가오리 쥐가오리 뱀장어 참치 대구 연어 청어 정어리 멸치 가자미 넙치 황새치 청새치 꼬치고기',
'점프하기 한발뛰기 깡충뛰기 달리기 걷기 춤추기 행진하기 기어가기 빙글돌기 기지개켜기 손흔들기 손뼉치기 고개끄덕이기 눈깜빡이기 미소짓기 웃기 노래하기 흥얼거리기 수영하기 스케이트타기 스키타기 노젓기 오르기 그네타기 미끄러지기 구르기 발로차기 던지기 받기 인사하기 몸돌리기 발끝으로걷기 조깅하기'];
const frames=[
'x 하나.|봐, x 하나야.|x 하나가 보여.|나한테 x 하나 있어.|여기 x 하나 있어.|오늘 x 하나 가져왔어.|나눠 먹으려고 x 하나 가져왔어.|오늘 나눠 먹으려고 x 하나 가져왔어.|너랑 나눠 먹으려고 x 하나 가져왔어.|오늘 너랑 나눠 먹으려고 x 하나 가져왔어.|우리 점심 다 먹고 너랑 나눠 먹으려고 x 하나 가져왔어.',
'x 한 마리.|봐, x 한 마리야.|x 한 마리가 있어.|x 한 마리가 보여.|밖에 x 한 마리가 보여.|저쪽에 x 한 마리가 보여.|나무 근처에 x 한 마리가 보여.|저 키 큰 나무들 근처에 x 한 마리가 보여.|저 키 큰 나무들 근처에서 x 한 마리가 움직이는 게 보여.|저 키 큰 나무들 근처에서 x 한 마리가 조용히 움직이는 게 보여.|여기서 보니까 밖에 있는 저 키 큰 나무들 근처에서 x 한 마리가 조용히 움직이고 있어.',
'x 하나.|X 그려 봐.|X 그려 주세요.|X 그려 줄래?|여기에 X 그려 줄래?|나를 위해 X 그려 줄래?|종이에 X 그려 줄래?|이 종이에 X 그려 줄래?|이 종이에 먼저 X 그려 줄래?|나랑 같이 이 종이에 X 그려 볼래?|내가 보는 동안 내 연필로 이 종이에 X 그려 줄래?',
'x 조금.|x 좀 먹어 봐.|x 좀 드셔 보세요.|x 좀 맛봐도 돼요?|x 조금만 맛봐도 돼요?|오늘 x 조금만 맛봐도 돼요?|오늘 x 조금 더 먹어 봐도 돼요?|점심 먹을 때 x 조금 더 먹어 봐도 돼요?|제가 점심 먹을 때 x 조금 더 먹어 봐도 돼요?|오늘 제가 점심 먹을 때 x 조금 더 먹어 봐도 돼요?|내일 학교에서 점심 먹을 때 x 조금 더 먹어 봐도 돼요?',
'내 x.|내 파란색 x.|여기 내 x 있어.|여기 내 파란색 x 있어.|내 파란색 X 찾았어.|오늘 내 파란색 X 찾았어.|학교에서 내 파란색 X 찾았어.|오늘 학교에서 내 파란색 X 찾았어.|오늘 아침 학교에서 내 파란색 X 찾았어.|오늘 수업 전에 학교에서 내 파란색 X 찾았어.|첫 수업이 시작되기 직전에 학교에서 드디어 내 파란색 X 찾았어.',
'x 한 마리.|X 찾아봐.|X 발견했어.|방금 X 발견했어.|방금 여기서 X 발견했어.|오늘 바로 이 근처에서 X 발견했어.|방금 그림에서 X 발견했어.|방금 이 커다란 그림에서 X 발견했어.|방금 이 커다란 그림책에서 X 발견했어.|오늘 이 커다란 그림책에서 방금 X 발견했어.|세계 곳곳의 새를 소개하는 이 커다란 그림책에서 방금 X 발견했어.',
'그 x.|x에 가 봐.|x에 한번 가 보세요.|우리 x에 가 보자.|우리 x에 가 봐도 돼요?|우리 x에 가도 돼요?|오늘 우리 x에 가도 돼요?|오늘 우리 함께 x에 가도 돼요?|오늘 아침 먹고 우리 x에 가도 돼요?|오늘 아침 먹고 우리 함께 x에 가도 돼요?|오늘 아침밥을 다 먹고 우리 함께 x에 가도 돼요?',
'X 골라 봐.|오늘은 X 골라 봐.|나는 X 고를래.|나는 Y 제일 좋아.|나는 Y 가장 마음에 들어.|이 그림에는 Y 마음에 들어.|오늘 이 그림에는 Y 마음에 들어.|그림 속 하늘에는 Y 마음에 들어.|이 그림의 하늘은 x으로 칠할까 해.|다음 그림의 하늘은 x으로 칠할까 해.|다음에 우리 집을 그릴 때는 하늘을 x으로 칠해 볼까 해.',
'내 x.|나만의 x.|내 X 챙겨 줘.|내 X 챙겨 주세요.|오늘 내 X 챙겨 주세요.|나 대신 내 X 챙겨 주세요.|내 가방에 내 X 넣어 주세요.|오늘 내 가방에 내 X 넣어 주세요.|오늘 내 작은 가방에 내 X 넣어 주세요.|점심 전에 내 작은 가방에 내 X 넣어 주세요.|오늘 아침 집을 나서기 전에 내 작은 가방에 내 X 넣어 주세요.',
'x 한 마리.|봐, x 한 마리야.|저건 x 한 마리야.|나는 X 알아볼 수 있어.|이제 나는 X 알아볼 수 있어.|나는 보기만 해도 X 알아볼 수 있어.|나는 책에서 X 알아볼 수 있어.|나는 내 새 책에서 X 알아볼 수 있어.|나는 내 새 그림책에서 X 알아볼 수 있어.|나는 바다에 관한 내 새 책에서 X 알아볼 수 있어.|나는 바닷속 생물을 소개하는 내 새 그림책에서 벌써 X 알아볼 수 있어.'];
const verbs='점프해|한 발로 뛰어|깡충깡충 뛰어|달려|걸어|춤춰|행진해|기어가|빙글 돌아|기지개를 켜|손을 흔들어|손뼉을 쳐|고개를 끄덕여|눈을 깜빡여|미소 지어|웃어|노래해|흥얼거려|수영해|스케이트를 타|스키를 타|노를 저어|올라가|그네를 타|미끄러져|굴러|발로 차|던져|받아|고개 숙여 인사해|몸을 돌려|발끝으로 걸어|조깅해'.split('|');
const abilities='점프할|한 발로 뛸|깡충깡충 뛸|달릴|걸을|춤출|행진할|기어갈|빙글 돌|기지개를 켤|손을 흔들|손뼉을 칠|고개를 끄덕일|눈을 깜빡일|미소 지을|웃을|노래할|흥얼거릴|수영할|스케이트를 탈|스키를 탈|노를 저을|올라갈|그네를 탈|미끄러질|구를|발로 찰|던질|받을|고개 숙여 인사할|몸을 돌릴|발끝으로 걸을|조깅할'.split('|');
function meanings(d){if(d<=2)return koSpecial[d-1].split('|');const g=(d-3)%11,i=Math.floor((d-3)/11),word=vocab[g].split(' ')[i],final=(word.charCodeAt(word.length-1)-44032)%28;
if(g===10){const v=verbs[i],a=abilities[i];return [word,'우리는 '+v+'.','우리는 '+a+' 수 있어.',...['우리','우리 같이','오늘 우리 같이','오늘 우리 다시 같이','우리 같이 한 번 더','우리 같이 딱 한 번만 더','오늘 우리 같이 딱 한 번만 더','저녁 먹기 전에 우리 같이 딱 한 번만 더','저녁 먹으러 집에 돌아가기 전에 우리 같이 딱 한 번만 더'].map(p=>p+' '+v+'도 돼요?')]}
return [word,...frames[g].split('|').map(s=>s.replace(/x으로/g,word+(final&&final!==8?'으로':'로')).replace(/X/g,word+(final?'을':'를')).replace(/Y/g,word+(final?'이':'가')).replace(/x/g,word))]}

const jaFirst=[
'水。|お水を少し。|お水を少しください。|冷たいお水をください。|冷たいお水を少しください。|お水を飲んでもいい？|お水を少し飲んでもいい？|冷たいお水を少し飲んでもいい？|冷たいお水を少しもらえますか？|お母さん、冷たいお水を少しもらえる？|お母さん、出かける前に冷たいお水を少し飲んでもいい？|お母さん、サッカーの練習に出かける前に、冷たいお水を少しもらえる？',
'助け。|助けてください。|助けが必要です。|少し手を貸してください。|探しているものがあるので、手を貸してください。|道が分からないので、教えてください。|帰り道を教えてください。|そこへ戻る道を教えてください。|ホテルへ戻る道を教えてください。|私たちのホテルへ戻る道を教えてもらえますか？|私たちが泊まったホテルへ戻る道を教えてください。|家族が泊まっているホテルへ戻る道を教えてください。'];
const jaWords=[
'りんご 桃 プラム 梨 バナナ マンゴー オレンジ あんず ネクタリン キウイ メロン パパイヤ いちじく レモン ライム さくらんぼ デーツ ぶどう いちご ブルーベリー ブラックベリー ラズベリー クランベリー パイナップル ざくろ ココナッツ 柿 グアバ グレープフルーツ タンジェリン クレメンティン マンダリン アボカド',
'キツネ クマ オオカミ フクロウ ウサギ リス シカ ヘラジカ アライグマ カワウソ ビーバー アナグマ ハリネズミ モグラ コウモリ ネズミ ワピチ バイソン オオヤマネコ ノウサギ イタチ スカンク ヤマアラシ シマリス オポッサム マーモット オコジョ クズリ コヨーテ ボブキャット ピューマ ハタネズミ トガリネズミ',
'船 お城 塔 家 橋 電車 バス トラック 飛行機 ロケット 風船 たこ 王冠 椅子 テーブル カップ お椀 スプーン フォーク お皿 時計 ランプ 靴 靴下 帽子 マフラー コート ワンピース シャツ スカート ブーツ 手袋 指輪',
'ご飯 スープ パスタ パン チーズ ヨーグルト オートミール シリアル トースト バター はちみつ ジャム ポップコーン プリン チョコレート サルサソース フムス クスクス キヌア おかゆ 豆腐 ほうれん草 ブロッコリー キャベツ レタス セロリ とうもろこし カボチャ ケール パセリ バジル ショウガ ニンニク',
'鉛筆 ペン クレヨン マーカー 定規 ノート 消しゴム バインダー ファイル 筆 スタンプ ステンシル シール 封筒 はがき しおり クリップボード カレンダー 日記帳 メモ帳 蛍光ペン 鉛筆削り 電卓 ホチキス イーゼル スケッチブック 絵筆 コンパス 磁石 地図 図表 ラベル ポスター',
'コマドリ スズメ フィンチ ハクチョウ ガチョウ カモ カモメ ワシ タカ ハヤブサ サギ ツル コウノトリ オウム ハト キジバト カラス ワタリガラス ツグミ ムシクイ ミソサザイ ツバメ アマツバメ ニシツノメドリ ペンギン ペリカン フラミンゴ オオハシ クジャク 七面鳥 ウズラ キジ カワセミ',
'公園 図書館 パン屋 博物館 動物園 水族館 海辺 湖 プール 遊び場 庭 市場 農場 駅 港 空港 劇場 スタジアム 学校 体育館 スケート場 ショッピングモール 本屋 カフェ レストラン ホテル キャンプ場 滝 池 桟橋 広場 いくつかの遊び場 船着き場',
'赤 青 緑 黄色 紫 オレンジ色 ピンク 茶色 灰色 白 黒 金色 銀色 すみれ色 藍色 青緑色 ターコイズブルー 紺色 サンゴ色 桃色 ライラック色 ラベンダー色 ミント色 ワイン色 赤茶色 ベージュ 象牙色 クリーム色 青銅色 銅色 マゼンタ 深紅 朱色',
'タオル 水筒 水着 くし 歯ブラシ ジャケット セーター レインコート 傘 毛布 枕 財布 携帯電話 充電器 カメラ 懐中電灯 笛 方位磁針 ロープ マフラー 帽子 ベスト ポンチョ 絆創膏 チケット パスポート 鍵 腕時計 ブレスレット ネックレス マスク うちわ ポーチ',
'クジラ イルカ サメ カメ アザラシ セイウチ イカ タコ カニ ロブスター 二枚貝 カキ ムール貝 ホタテ エビ クルマエビ クラゲ ヒトデ タツノオトシゴ アカエイ マンタ ウナギ マグロ タラ サケ ニシン イワシ カタクチイワシ カレイ オヒョウ メカジキ マカジキ オニカマス'];
const jaFrames=[
'xを一つ|見て、xだよ|xが一つ見えるよ|xを一つ持っているよ|ここにxが一つあるよ|今日はxを一つ持ってきたよ|分けて食べようと思って、xを一つ持ってきたよ|今日は分けて食べようと思って、xを一つ持ってきたよ|君と分けて食べようと思って、xを一つ持ってきたよ|今日は君と分けて食べようと思って、xを一つ持ってきたよ|お昼ご飯を食べ終わったら君と分けて食べようと思って、xを一つ持ってきたよ',
'xがいる|見て、xだよ|あそこにxがいるよ|xが見えるよ|外にxが見えるよ|向こうにxが見えるよ|木のそばにxが見えるよ|あの背の高い木のそばにxが見えるよ|あの背の高い木のそばでxが動いているのが見えるよ|あの背の高い木のそばでxが静かに動いているのが見えるよ|ここから、外のあの背の高い木のそばでxが静かに動いているのが見えるよ',
'xを一つ|xを描いて|xを描いてください|xを描いてくれる？|ここにxを描いてくれる？|私のためにxを描いてくれる？|紙にxを描いてくれる？|この紙にxを描いてくれる？|まずこの紙にxを描いてくれる？|一緒にこの紙にxを描いてくれる？|私が見ている間に、私の鉛筆でこの紙にxを描いてくれる？',
'xを少し|xを少し味見してみて|xを少し味見してみてください|xを味見してもいい？|xをちょっとだけ味見してもいい？|今日、xをちょっとだけ味見してもいい？|今日、xをもう少し食べてもいい？|お昼にxをもう少し食べてもいい？|自分のお昼ご飯と一緒にxをもう少し食べてもいい？|今日のお昼ご飯と一緒にxをもう少し食べてもいい？|明日、学校でお昼ご飯を食べるときに、xをもう少し食べてもいい？',
'私のx|私の青いx|ここに私のxがあるよ|ここに私の青いxがあるよ|私の青いxが見つかったよ|今日、私の青いxが見つかったよ|学校で私の青いxが見つかったよ|今日、学校で私の青いxが見つかったよ|今朝、学校で私の青いxが見つかったよ|今日、授業の前に学校で私の青いxが見つかったよ|最初の授業が始まる直前に、学校でやっと私の青いxが見つかったよ',
'xが一羽|xを見つけてみて|xを見つけたよ|たった今、xを見つけたよ|たった今、ここでxを見つけたよ|今日、すぐ近くでxを見つけたよ|たった今、絵の中にxを見つけたよ|たった今、この大きな絵の中にxを見つけたよ|たった今、この大きな絵本の中にxを見つけたよ|今日、この大きな絵本の中に、たった今xを見つけたよ|世界中の鳥を紹介するこの大きな絵本の中に、たった今xを見つけたよ',
'あのx|xに行ってみて|xに行ってみてください|xに行ってみよう|xに行ってみてもいい？|xに行ってもいい？|今日、xに行ってもいい？|今日、一緒にxに行ってもいい？|今日、朝ご飯のあとでxに行ってもいい？|今日、朝ご飯のあとで一緒にxに行ってもいい？|今朝、朝ご飯を食べ終わったら、一緒にxに行ってもいい？',
'xを選んで|今日はxを選んで|私はxを選ぶよ|私はxが一番好き|私が一番気に入っているのはxだよ|この絵にはxがいいな|今日のこの絵にはxがいいな|絵の中の空にはxがいいな|この絵の空はxで塗ろうかな|次の絵の空はxで塗ろうかな|次にうちの絵を描くときは、空をxで塗ってみようかな',
'私のx|私専用のx|私のxを用意して|私のxを用意してください|今日、私のxを用意してください|私の代わりにxを用意してください|私のかばんにxを入れてください|今日、私のかばんにxを入れてください|今日、私の小さなかばんにxを入れてください|お昼の前に、私の小さなかばんにxを入れてください|今朝、家を出る前に、私の小さなかばんにxを入れてください',
'xがいる|見て、xだよ|あれはxだよ|私はxを見分けられるよ|もうxを見分けられるよ|見るだけでxだと分かるよ|本の中のxを見分けられるよ|私の新しい本の中のxを見分けられるよ|私の新しい絵本の中のxを見分けられるよ|海についての私の新しい本の中で、xを見分けられるよ|海の生き物を紹介する私の新しい絵本の中で、もうxを見分けられるよ'];
const actions='ジャンプする 片足で跳ぶ スキップする 走る 歩く 踊る 行進する はう くるりと回る 伸びをする 手を振る 手をたたく うなずく まばたきする ほほえむ 笑う 歌う 鼻歌を歌う 泳ぐ スケートをする スキーをする パドルでこぐ よじ登る ブランコに乗る 滑る 転がる 蹴る 投げる 受け取る おじぎする 振り向く つま先で歩く ジョギングする'.split(' ');
const te='ジャンプして 片足で跳んで スキップして 走って 歩いて 踊って 行進して はって くるりと回って 伸びをして 手を振って 手をたたいて うなずいて まばたきして ほほえんで 笑って 歌って 鼻歌を歌って 泳いで スケートをして スキーをして パドルでこいで よじ登って ブランコに乗って 滑って 転がって 蹴って 投げて 受け取って おじぎして 振り向いて つま先で歩いて ジョギングして'.split(' ');
function japanese(d){
 if(d<=2)return jaFirst[d-1].split('|');
 const g=(d-3)%11,i=Math.floor((d-3)/11);
 if(g===10)return [actions[i]+'。','私たちは'+actions[i]+'。','私たちは'+actions[i]+'ことができるよ。',...['','一緒に','今日、一緒に','今日また一緒に','もう一回一緒に','あと一回だけ一緒に','今日、あと一回だけ一緒に','夕ご飯の前に、あと一回だけ一緒に','夕ご飯を食べに家に帰る前に、あと一回だけ一緒に'].map(p=>p+te[i]+'もいい？')];
 const word=jaWords[g].split(' ')[i];
 return [word+'。',...jaFrames[g].split('|').map(s=>s.replaceAll('x',word)+(s.endsWith('？')?'':'。'))]
}

