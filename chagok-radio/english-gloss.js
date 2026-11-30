// Phrase-aligned Korean reading aids. The original manuscript remains the source of truth.
// A pair is [original English phrase, Korean meaning in English reading order].
const radioEnSpecial = [
  [
    'Water.~물.',
    'Some water.~물 조금.',
    'Some water,~물 조금을|please.~부탁해요.',
    'Cold water,~차가운 물을|please.~부탁해요.',
    'Some cold water,~차가운 물 조금을|please.~부탁해요.',
    'Can I have~제가 받아도 될까요?|water?~물을?',
    'Can I have~제가 받아도 될까요?|some water?~물 조금을?',
    'Can I have~제가 받아도 될까요?|some cold water?~차가운 물 조금을?',
    'Can I have~제가 받을 수 있을까요?|some cold water,~차가운 물 조금을|please?~부탁드려요?',
    'Mom,~엄마,|can I have~제가 받을 수 있을까요?|some cold water,~차가운 물 조금을|please?~부탁드려요?',
    'Mom,~엄마,|can I have~제가 받아도 될까요?|some cold water~차가운 물 조금을|before we leave?~우리가 출발하기 전에?',
    'Mom,~엄마,|can I have~제가 받을 수 있을까요?|some cold water,~차가운 물 조금을|please,~부탁드려요,|before we leave~우리가 출발하기 전에|for soccer practice?~축구 연습을 하러?'
  ],
  [
    'Help.~도움.',
    'Help,~도와주세요,|please.~부탁해요.',
    'I need help.~저는 도움이 필요해요.',
    'I need some help.~저는 도움이 좀 필요해요.',
    'I need help~저는 도움이 필요해요|finding something.~무언가를 찾는 데.',
    'I need help~저는 도움이 필요해요|finding my way.~제 길을 찾는 데.',
    'I need help~저는 도움이 필요해요|finding my way back.~돌아가는 길을 찾는 데.',
    'I need help~저는 도움이 필요해요|finding my way back~돌아가는 길을 찾는 데|there.~그곳으로.',
    'I need help~저는 도움이 필요해요|finding my way back~돌아가는 길을 찾는 데|to the hotel.~그 호텔로.',
    'I need help~저는 도움이 필요해요|finding my way back~돌아가는 길을 찾는 데|to our hotel,~저희 호텔로|please.~부탁해요.',
    'I need help~저는 도움이 필요해요|finding my way back~돌아가는 길을 찾는 데|to the hotel~그 호텔로|where we stayed.~우리가 묵었던.',
    'I need help~저는 도움이 필요해요|finding my way back~돌아가는 길을 찾는 데|to the hotel~그 호텔로|where my family~제 가족이 그곳에서|is staying.~묵고 있는.'
  ]
];

// Entries follow the twelve existing English frames, including the unused frame 11.
// Placeholders stay within noun phrases so articles and nouns wrap together.
const radioEnFrames = [
  [
    'A~{n}',
    'Look,~봐,|A~{n}',
    'I see~내 눈에 보여|A~{s}',
    'I have~나는 가지고 있어|A~{o}',
    'I have~나는 가지고 있어|A~{o}|here~여기에',
    'I brought~나는 가져왔어|A~{o}|today~오늘',
    'I brought~나는 가져왔어|A~{o}|to share~나눠 먹으려고',
    'I brought~나는 가져왔어|A~{o}|to share~나눠 먹으려고|today~오늘',
    'I brought~나는 가져왔어|A~{o}|to share~나눠 먹으려고|with you~너와',
    'I brought~나는 가져왔어|A~{o}|to share~나눠 먹으려고|with you~너와|today~오늘',
    'I brought~나는 가져왔어|A~{o}|to share~나눠 먹으려고|with you~너와|after lunch~점심 식사 후에',
    'I brought~나는 가져왔어|A~{o}|to share~나눠 먹으려고|with you~너와|after we finish eating~우리가 다 먹은 뒤에|our lunch~우리 점심을'
  ],
  [
    'A~{n}',
    'Look,~봐,|A~{n}',
    'There is~있어|A~{s}',
    'I can see~나는 볼 수 있어|A~{o}',
    'I can see~나는 볼 수 있어|A~{o}|outside~밖에',
    'I can see~나는 볼 수 있어|A~{o}|over there~저쪽에',
    'I can see~나는 볼 수 있어|A~{o}|near the trees~나무들 근처에',
    'I can see~나는 볼 수 있어|A~{o}|near those tall trees~저 키 큰 나무들 근처에',
    'I can see~나는 볼 수 있어|A~{s}|moving~움직이는 것을|near those tall trees~저 키 큰 나무들 근처에서',
    'I can see~나는 볼 수 있어|A~{s}|moving quietly~조용히 움직이는 것을|near those tall trees~저 키 큰 나무들 근처에서',
    'I can see~나는 볼 수 있어|A~{s}|moving quietly~조용히 움직이는 것을|near those tall trees~저 키 큰 나무들 근처에서|outside~밖에',
    'From here,~여기에서,|I can see~나는 볼 수 있어|A~{s}|moving quietly~조용히 움직이는 것을|near those tall trees~저 키 큰 나무들 근처에서|outside~밖에'
  ],
  [
    'A~{n}',
    'Draw~그려 봐|A~{o}',
    'Please draw~그려 주세요|A~{o}',
    'Can you draw~그려 줄래?|A~{o}',
    'Can you draw~그려 줄래?|A~{o}|here~여기에',
    'Can you draw~그려 줄래?|A~{o}|for me~나를 위해',
    'Can you draw~그려 줄래?|A~{o}|on paper~종이에',
    'Can you draw~그려 줄래?|A~{o}|on this paper~이 종이에',
    'Can you draw~그려 줄래?|A~{o}|on this paper~이 종이에|first~먼저',
    'Can you draw~그려 줄래?|A~{o}|on this paper~이 종이에|with me~나와 함께',
    'Can you draw~그려 줄래?|A~{o}|on this paper~이 종이에|with my pencil~내 연필로',
    'Can you draw~그려 줄래?|A~{o}|on this paper~이 종이에|with my pencil~내 연필로|while I watch~내가 보는 동안'
  ],
  [
    'Some x~{n} 조금',
    'Try~맛봐|some x~{o} 조금',
    'Please try~맛봐 주세요|some x~{o} 조금',
    'May I try~제가 맛봐도 될까요?|some x~{o} 조금',
    'May I try~제가 맛봐도 될까요?|a little x~{o} 조금만',
    'May I try~제가 맛봐도 될까요?|a little x~{o} 조금만|today~오늘',
    'May I try~제가 맛봐도 될까요?|a little more x~{o} 조금 더|today~오늘',
    'May I try~제가 맛봐도 될까요?|a little more x~{o} 조금 더|with lunch~점심 식사와 함께',
    'May I try~제가 맛봐도 될까요?|a little more x~{o} 조금 더|with my lunch~제 점심 식사와 함께',
    'May I try~제가 맛봐도 될까요?|a little more x~{o} 조금 더|with my lunch~제 점심 식사와 함께|today~오늘',
    'May I try~제가 맛봐도 될까요?|a little more x~{o} 조금 더|with my lunch~제 점심 식사와 함께|at school~학교에서',
    'May I try~제가 맛봐도 될까요?|a little more x~{o} 조금 더|with my lunch~제 점심 식사와 함께|at school~학교에서|tomorrow~내일'
  ],
  [
    'My x~내 {n}',
    'My blue x~내 파란색 {n}',
    'Here is~여기 있어|my x~내 {s}',
    'Here is~여기 있어|my blue x~내 파란색 {s}',
    'I found~나는 찾았어|my blue x~내 파란색 {o}',
    'I found~나는 찾았어|my blue x~내 파란색 {o}|today~오늘',
    'I found~나는 찾았어|my blue x~내 파란색 {o}|at school~학교에서',
    'I found~나는 찾았어|my blue x~내 파란색 {o}|at school~학교에서|today~오늘',
    'I found~나는 찾았어|my blue x~내 파란색 {o}|at school~학교에서|this morning~오늘 아침에',
    'I found~나는 찾았어|my blue x~내 파란색 {o}|at school~학교에서|before class~수업 전에|today~오늘',
    'I found~나는 찾았어|my blue x~내 파란색 {o}|at school~학교에서|before our class started~우리 수업이 시작되기 전에',
    'I finally found~나는 드디어 찾았어|my blue x~내 파란색 {o}|at school~학교에서|just before~바로 직전에|our first class started~우리 첫 수업이 시작되기'
  ],
  [
    'A~{n}',
    'Spot~찾아봐|A~{o}',
    'I spotted~나는 발견했어|A~{o}',
    'I just spotted~나는 방금 발견했어|A~{o}',
    'I just spotted~나는 방금 발견했어|A~{o}|here~여기서',
    'I just spotted~나는 방금 발견했어|A~{o}|nearby~근처에서|today~오늘',
    'I just spotted~나는 방금 발견했어|A~{o}|in the picture~그 그림에서',
    'I just spotted~나는 방금 발견했어|A~{o}|in this big picture~이 큰 그림에서',
    'I just spotted~나는 방금 발견했어|A~{o}|in this big picture book~이 큰 그림책에서',
    'I just spotted~나는 방금 발견했어|A~{o}|in this big picture book~이 큰 그림책에서|today~오늘',
    'I just spotted~나는 방금 발견했어|A~{o}|in this big picture book~이 큰 그림책에서|about birds~새에 관한',
    'I just spotted~나는 방금 발견했어|A~{o}|in this big picture book~이 큰 그림책에서|about birds~새에 관한|from around the world~세계 곳곳에서 온'
  ],
  [
    'The x~그 {n}',
    'Visit~가 봐|the x~그 {n}에',
    'Please visit~가 보세요|the x~그 {n}에',
    'Let us visit~우리 가 보자|the x~그 {n}에',
    'Can we visit~우리 가 봐도 될까요?|the x~그 {n}에',
    'Can we go~우리 가도 될까요?|to the x~그 {n}에',
    'Can we go~우리 가도 될까요?|to the x~그 {n}에|today~오늘',
    'Can we go~우리 가도 될까요?|to the x~그 {n}에|together~함께|today~오늘',
    'Can we go~우리 가도 될까요?|to the x~그 {n}에|after breakfast~아침 식사 후에|today~오늘',
    'Can we go~우리 가도 될까요?|to the x~그 {n}에|together~함께|after breakfast~아침 식사 후에|today~오늘',
    'Can we go~우리 가도 될까요?|to the x~그 {n}에|together~함께|after we finish breakfast~우리가 아침 식사를 마친 뒤에',
    'Can we go~우리 가도 될까요?|to the x~그 {n}에|together~함께|after we finish eating~우리가 다 먹은 뒤에|breakfast~아침밥을|this morning~오늘 아침에'
  ],
  [
    'Choose~골라 봐|x~{o}',
    'Choose~골라 봐|x~{o}|today~오늘',
    'I choose~나는 고를래|x~{o}',
    'I like~나는 좋아해|x~{o}|best~제일',
    'I like~나는 좋아해|x~{o}|the best~가장',
    'I like~나는 좋아해|x~{o}|for this picture~이 그림에 쓸 색으로',
    'I like~나는 좋아해|x~{o}|for this picture~이 그림에 쓸 색으로|today~오늘',
    'I like~나는 좋아해|x~{o}|for the sky~하늘을 칠할 색으로|in pictures~그림 속의',
    'I might use~나는 써 볼까 해|x~{o}|for the sky~하늘을 칠하는 데|in this picture~이 그림 속의',
    'I might use~나는 써 볼까 해|x~{o}|for the sky~하늘을 칠하는 데|in my next picture~내 다음 그림 속의',
    'I might use~나는 써 볼까 해|x~{o}|for the sky~하늘을 칠하는 데|in my next picture~내 다음 그림 속의|too~또',
    'I think~내 생각에는|I might use~나는 써 볼까 해|x~{o}|for the sky~하늘을 칠하는 데|in my next picture~내 다음 그림 속의|of home~우리 집을 그린'
  ],
  [
    'My x~내 {n}',
    'My own x~나만의 {n}',
    'Pack~챙겨 줘|my x~내 {o}',
    'Please pack~챙겨 주세요|my x~내 {o}',
    'Please pack~챙겨 주세요|my x~내 {o}|today~오늘',
    'Please pack~챙겨 주세요|my x~내 {o}|for me~나를 위해',
    'Please pack~넣어 주세요|my x~내 {o}|in my bag~내 가방에',
    'Please pack~넣어 주세요|my x~내 {o}|in my bag~내 가방에|today~오늘',
    'Please pack~넣어 주세요|my x~내 {o}|in my little bag~내 작은 가방에|today~오늘',
    'Please pack~넣어 주세요|my x~내 {o}|in my little bag~내 작은 가방에|before lunch~점심 식사 전에',
    'Please pack~넣어 주세요|my x~내 {o}|in my little bag~내 작은 가방에|before we leave~우리가 출발하기 전에',
    'Please pack~넣어 주세요|my x~내 {o}|in my little bag~내 작은 가방에|before we leave~우리가 떠나기 전에|the house~집을|this morning~오늘 아침에'
  ],
  [
    'A~{n}',
    'Look,~봐,|A~{n}',
    'That is~저것은|A~{c}',
    'I can identify~나는 알아볼 수 있어|A~{o}',
    'I can identify~나는 알아볼 수 있어|A~{o}|now~이제',
    'I can identify~나는 알아볼 수 있어|A~{o}|by sight~보는 것만으로',
    'I can identify~나는 알아볼 수 있어|A~{o}|in a book~책에서',
    'I can identify~나는 알아볼 수 있어|A~{o}|in my new book~내 새 책에서',
    'I can identify~나는 알아볼 수 있어|A~{o}|in my new picture book~내 새 그림책에서',
    'I can identify~나는 알아볼 수 있어|A~{o}|in my new book~내 새 책에서|about the sea~바다에 관한',
    'I can already identify~나는 이미 알아볼 수 있어|A~{o}|in my new book~내 새 책에서|about the sea~바다에 관한',
    'I can already identify~나는 이미 알아볼 수 있어|A~{o}|in my new picture book~내 새 그림책에서|about life in the sea~바닷속 생물에 관한'
  ],
  [
    'We x~우리는 {v}',
    'We can x~우리는 {a} 수 있어',
    'Can we x~우리 {v}도 될까요?',
    'Can we x~우리 {v}도 될까요?|together~함께',
    'Can we x~우리 {v}도 될까요?|together~함께|today~오늘',
    'Can we x~우리 {v}도 될까요?|together~함께|again~다시|today~오늘',
    'Can we x~우리 {v}도 될까요?|together~함께|one more time~한 번 더',
    'Can we x~우리 {v}도 될까요?|together~함께|just one more time~딱 한 번만 더',
    'Can we x~우리 {v}도 될까요?|together~함께|just one more time~딱 한 번만 더|today~오늘',
    'Can we x~우리 {v}도 될까요?|together~함께|just one more time~딱 한 번만 더|before dinner~저녁 식사 전에',
    'Can we x~우리 {v}도 될까요?|together~함께|just one more time~딱 한 번만 더|before we go~우리가 가기 전에',
    'Can we x~우리 {v}도 될까요?|together~함께|just one more time~딱 한 번만 더|before we go back home~우리가 집에 돌아가기 전에|for dinner~저녁 식사를 하러'
  ]
];

function radioEnglishChunks(d, level) {
  if (!Number.isInteger(d) || d < 1 || d > 365 || !Number.isInteger(level) || level < 0 || level > 11) {
    throw new RangeError('Invalid day or step for English reading aids');
  }
  if (d <= 2) return radioEnSpecial[d - 1][level].split('|').map(unit => unit.split('~'));
  const g = (d - 3) % 11, i = Math.floor((d - 3) / 11);
  const word = groups[g][1].split(' ')[i], ko = vocab[g].split(' ')[i];
  const final = (ko.charCodeAt(ko.length - 1) - 44032) % 28;
  const forms = {n:ko, o:ko+(final?'을':'를'), s:ko+(final?'이':'가'), c:ko+(final?'이야':'야'), v:verbs[i], a:abilities[i]};
  if (level === 0) return [[setFor(d).lines[0], ko]];
  const article = (/^[aeiou]/.test(word) ? 'an ' : 'a ') + word;
  const frame = radioEnFrames[g][level === 11 ? 11 : level - 1];
  const chunks = frame.split('|').map(unit => {
    const [source, gloss] = unit.split('~');
    return [source.replace(/\bA\b/g,article).replace(/\bx\b/g,word), gloss.replace(/\{([noscva])\}/g,(_,key)=>forms[key])];
  });
  chunks[0][0] = chunks[0][0][0].toUpperCase() + chunks[0][0].slice(1);
  const punctuation = /^(can|may) /i.test(chunks[0][0]) ? '?' : '.';
  chunks[chunks.length - 1][0] += punctuation;
  return chunks;
}
