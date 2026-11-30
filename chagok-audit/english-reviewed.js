// Audited English course. Requires the unchanged lesson globals from templates.js
// and the reviewed phrase frame definitions in english-gloss.js.
// English manuscript: preserved byte-for-byte. Korean meanings are course-specific.

const reviewedEnVocabOverrides = {
  finch: '되새류',
  falcon: '매',
  pigeon: '비둘기',
  dove: '비둘기',
  turquoise: '밝은 청록색',
  prawn: '새우',
  skip: '발을 번갈아 깡충뛰기'
};
const reviewedEnVerbOverrides = {skip: ['발을 번갈아 깡충깡충 뛰어', '발을 번갈아 깡충깡충 뛸']};
const reviewedEnKoSpecial = koSpecial.map(text => text.split('|'));
reviewedEnKoSpecial[0][5] = '물을 받을 수 있을까요?';
reviewedEnKoSpecial[0][6] = '물 좀 받을 수 있을까요?';
reviewedEnKoSpecial[0][7] = '찬물 좀 받을 수 있을까요?';
reviewedEnKoSpecial[0][10] = '엄마, 우리 출발하기 전에 찬물 좀 받을 수 있을까요?';
reviewedEnKoSpecial[1].splice(4, 8,
  '무언가를 찾는 데 도움이 필요해요.',
  '길을 찾는 데 도움이 필요해요.',
  '돌아가는 길을 찾는 데 도움이 필요해요.',
  '그곳으로 돌아가는 길을 찾는 데 도움이 필요해요.',
  '그 호텔로 돌아가는 길을 찾는 데 도움이 필요해요.',
  '저희 호텔로 돌아가는 길을 찾는 데 도움이 필요해요. 부탁드려요.',
  '우리가 묵었던 호텔로 돌아가는 길을 찾는 데 도움이 필요해요.',
  '우리 가족이 묵고 있는 호텔로 돌아가는 길을 찾는 데 도움이 필요해요.'
);

const reviewedEnKoFramePatches = {
  // Zero-based final lesson levels; these restore actual meaning rather than style.
  '0:5': '여기 x 하나 가지고 있어.',
  '5:6': '오늘 근처에서 방금 X 발견했어.',
  '8:6': '나를 위해 내 X 챙겨 주세요.'
};

function reviewedEnDay(d) {
  if (!Number.isInteger(d) || d < 1 || d > 365) throw new RangeError('Invalid English lesson day');
}
function reviewedEnInfo(d) {
  const g = (d - 3) % 11, i = Math.floor((d - 3) / 11);
  const word = groups[g][1].split(' ')[i];
  const ko = reviewedEnVocabOverrides[word] || vocab[g].split(' ')[i];
  const final = (ko.charCodeAt(ko.length - 1) - 44032) % 28;
  const action = reviewedEnVerbOverrides[word] || [verbs[i], abilities[i]];
  return {g, i, word, ko, final, action};
}
function reviewedEnExpandKo(frame, info) {
  const {ko, final} = info;
  return frame.replace(/x으로/g, ko + (final && final !== 8 ? '으로' : '로'))
    .replace(/X/g, ko + (final ? '을' : '를'))
    .replace(/Y/g, ko + (final ? '이' : '가')).replace(/x/g, ko);
}

function reviewedEnglish(d) {
  reviewedEnDay(d);
  return setFor(d).lines.slice();
}

function reviewedEnglishMeanings(d) {
  reviewedEnDay(d);
  if (d <= 2) return reviewedEnKoSpecial[d - 1].slice();
  const info = reviewedEnInfo(d), {g, ko, action} = info;
  if (g === 10) {
    const [v, a] = action;
    return [ko, '우리는 ' + v + '.', '우리는 ' + a + ' 수 있어.',
      ...['우리', '우리 같이', '오늘 우리 같이', '오늘 우리 다시 같이',
        '우리 같이 한 번 더', '우리 같이 딱 한 번만 더', '오늘 우리 같이 딱 한 번만 더',
        '저녁 먹기 전에 우리 같이 딱 한 번만 더', '저녁 먹으러 집에 돌아가기 전에 우리 같이 딱 한 번만 더']
        .map(prefix => prefix + ' ' + v + '도 돼요?')];
  }
  const result = [ko, ...frames[g].split('|').map(frame => reviewedEnExpandKo(frame, info))];
  for (let level = 0; level < 12; level++) {
    const patch = reviewedEnKoFramePatches[g + ':' + level];
    if (patch) result[level] = reviewedEnExpandKo(patch, info);
  }
  return result;
}

const reviewedEnSpecialChunks = [
  [
    'Water.~물.',
    'Some water.~물 조금.',
    'Some water,~물 조금을|please.~부탁해요.',
    'Cold water,~차가운 물을|please.~부탁해요.',
    'Some cold water,~차가운 물 조금을|please.~부탁해요.',
    'Can I have~제가 받을 수 있을까요?|water?~물을',
    'Can I have~제가 받을 수 있을까요?|some water?~물 조금을',
    'Can I have~제가 받을 수 있을까요?|some cold water?~차가운 물 조금을',
    'Can I have~제가 받을 수 있을까요?|some cold water,~차가운 물 조금을|please?~부탁드려요.',
    'Mom,~엄마,|can I have~제가 받을 수 있을까요?|some cold water,~차가운 물 조금을|please?~부탁드려요.',
    'Mom,~엄마,|can I have~제가 받을 수 있을까요?|some cold water~차가운 물 조금을|before we leave?~우리가 출발하기 전에',
    'Mom,~엄마,|can I have~제가 받을 수 있을까요?|some cold water,~차가운 물 조금을|please,~부탁드려요,|before we leave~우리가 출발하기 전에|for soccer practice?~축구 연습을 하러'
  ],
  [
    'Help.~도움.',
    'Help,~도와주세요,|please.~부탁해요.',
    'I need help.~저는 도움이 필요해요.',
    'I need some help.~저는 도움이 좀 필요해요.',
    'I need help~저는 도움이 필요해요|finding something.~무언가를 찾는 데.',
    'I need help~저는 도움이 필요해요|finding my way.~제가 갈 길을 찾는 데.',
    'I need help~저는 도움이 필요해요|finding my way back.~돌아가는 길을 찾는 데.',
    'I need help~저는 도움이 필요해요|finding my way back~돌아가는 길을 찾는 데|there.~그곳으로.',
    'I need help~저는 도움이 필요해요|finding my way back~돌아가는 길을 찾는 데|to the hotel.~그 호텔로.',
    'I need help~저는 도움이 필요해요|finding my way back~돌아가는 길을 찾는 데|to our hotel,~저희 호텔로|please.~부탁해요.',
    'I need help~저는 도움이 필요해요|finding my way back~돌아가는 길을 찾는 데|to the hotel~그 호텔로|where we stayed.~우리가 묵었던.',
    'I need help~저는 도움이 필요해요|finding my way back~돌아가는 길을 찾는 데|to the hotel~그 호텔로|where my family~우리 가족이 그곳에서|is staying.~묵고 있는.'
  ]
];

function reviewedEnglishChunks(d, level) {
  reviewedEnDay(d);
  if (!Number.isInteger(level) || level < 0 || level > 11) throw new RangeError('Invalid English lesson step');
  if (d <= 2) return reviewedEnSpecialChunks[d - 1][level].split('|').map(pair => pair.split('~'));
  const {g, word, ko, final, action} = reviewedEnInfo(d);
  if (level === 0) return [[reviewedEnglish(d)[0], ko]];
  const one = ko + ([1, 5, 9].includes(g) ? ' 한 마리' : ' 하나');
  const forms = {n:ko, o:ko + (final ? '을' : '를'), s:ko + (final ? '이' : '가'),
    c:ko + (final ? '이야' : '야'), v:action[0], a:action[1],
    an:one, ao:one + '를', as:one + '가', ac:one + '야'};
  const article = (/^[aeiou]/.test(word) ? 'an ' : 'a ') + word;
  const frame = radioEnFrames[g][level === 11 ? 11 : level - 1];
  const chunks = frame.split('|').map(unit => {
    let [source, gloss] = unit.split('~');
    // The article belongs to the same visible chunk as its noun; its singular quantity remains visible.
    if (source === 'A') gloss = gloss.replace(/\{([nosc])\}/g, (_, kind) => '{a' + kind + '}');
    return [source.replace(/\bA\b/g, article).replace(/\bx\b/g, word),
      gloss.replace(/\{([a-z]+)\}/g, (_, key) => forms[key])];
  });
  chunks[0][0] = chunks[0][0][0].toUpperCase() + chunks[0][0].slice(1);
  chunks[chunks.length - 1][0] += /^(can|may) /i.test(chunks[0][0]) ? '?' : '.';
  return chunks;
}
