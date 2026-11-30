// Produces the single reviewed manuscript used by both UI and audio assembly.
// English-course Korean and Japanese-course Korean are distinct, explicit slots.
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import crypto from 'node:crypto';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import {gunzipSync} from 'node:zlib';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.dirname(here);
const files = ['chagok-radio/templates.js', 'chagok-radio/english-gloss.js',
  'chagok-audit/english-reviewed.js', 'chagok-audit/japanese-reviewed.js'];
const hash = text => crypto.createHash('sha256').update(text).digest('hex');
const ctx = vm.createContext({});
for (const file of files) vm.runInContext(fs.readFileSync(path.join(root, file), 'utf8'), ctx, {filename:file});
const call = (fn, ...args) => JSON.parse(vm.runInContext(`JSON.stringify(${fn}(${args.join(',')}))`, ctx));
const oldPath = path.join(root, 'chagok-radio/sentences.json');
const oldRaw = fs.existsSync(oldPath) ? fs.readFileSync(oldPath) :
  gunzipSync(fs.readFileSync(path.join(root, 'chagok-bora-full/sentences.json.gz')));
assert.equal(hash(oldRaw), '385462b82b404579341dae968486f288ec87ca29b29461eafb1cb8348a065325');
const old = JSON.parse(oldRaw);
assert.equal(old.length, 4380);
const changes = {en:[], ja:[], ko_en:[], ko_ja:[]};
const rows = [];
const chunkCounts = {en:0, ja:0};
for (let day = 1; day <= 365; day++) {
  const source = {en:call('reviewedEnglish', day), ja:call('reviewedJapanese', day),
    ko_en:call('reviewedEnglishMeanings', day), ko_ja:call('reviewedJapaneseMeanings', day)};
  for (const slot of Object.keys(source)) assert.equal(source[slot].length, 12, `${slot} day ${day}`);
  for (let level = 1; level <= 12; level++) {
    const before = old[(day - 1) * 12 + level - 1];
    assert.equal(before.id, `day-${String(day).padStart(3,'0')}-level-${String(level).padStart(2,'0')}`);
    const row = {id:before.id, day, level, topic:before.topic};
    for (const slot of Object.keys(source)) {
      const text = source[slot][level - 1];
      assert.equal(typeof text, 'string');
      assert.equal(text, text.trim());
      assert.ok(text.length > 0 && text.length < 2000, `${row.id} ${slot} text size`);
      assert.ok(!/[{}~|]|undefined|null|\b[XYx]\b|\ufffd/.test(text), `${row.id} ${slot} placeholder`);
      row[slot] = text;
      const prior = before[slot.startsWith('ko_') ? 'ko_spoken_text' : slot];
      if (prior !== text) changes[slot].push({id:row.id, before:prior, after:text});
    }
    row.reading = {};
    for (const lang of ['en','ja']) {
      const chunks = call(lang === 'en' ? 'reviewedEnglishChunks' : 'reviewedJapaneseChunks', day, level - 1);
      assert.ok(chunks.length > 0 && chunks.length <= 20, `${row.id} ${lang} chunk count`);
      for (const chunk of chunks) {
        assert.equal(chunk.length, 2);
        for (const text of chunk) {
          assert.equal(typeof text, 'string');
          assert.ok(text.length && text === text.trim() && !/[{}~|]|undefined|\ufffd/.test(text), `${row.id} ${lang} chunk`);
        }
        assert.ok(/[가-힣]/.test(chunk[1]), `${row.id} Korean reading aid`);
      }
      assert.equal(chunks.map(c => c[0]).join(lang === 'en' ? ' ' : ''), row[lang], `${row.id} ${lang} exact reconstruction`);
      row.reading[lang] = chunks;
      chunkCounts[lang] += chunks.length;
    }
    row.synthesis_key = Object.fromEntries(['en','ja','ko_en','ko_ja'].map(slot =>
      [slot, hash((slot.startsWith('ko_') ? 'ko' : slot) + '\0' + row[slot])]));
    rows.push(row);
  }
}

// Independently specified regressions for the user's mismatch and distinct Japanese meanings.
const at = (day, level) => rows[(day - 1) * 12 + level - 1];
assert.equal(at(4,4).ja, 'あそこにキツネがいるよ。');
assert.equal(at(4,4).ko_ja, '저기에 여우가 있어.');
assert.equal(at(4,4).en, 'There is a fox.');
assert.equal(at(4,4).ko_en, '여우 한 마리가 있어.');
assert.notEqual(at(4,4).synthesis_key.ko_en, at(4,4).synthesis_key.ko_ja);
assert.equal(at(1,6).en, 'Can I have water?');
assert.equal(at(1,6).ja, 'お水を飲んでもいい？');
assert.ok(!at(1,6).ko_en.includes('마셔'));
assert.ok(at(1,6).ko_ja.includes('마셔'));
assert.equal(at(3,3).ko_ja, '봐, 사과야.');
assert.equal(at(3,3).ko_en, '봐, 사과 하나야.');
assert.equal(at(4,2).ko_ja, '여우가 있어.');
assert.equal(at(4,2).ko_en, '여우 한 마리.');
const vocab = new Map(rows.filter(r => r.level === 1).map(r => [r.ja, r.ko_ja]));
for (const [ja, ko] of [['スケッチブック。','스케치북'], ['絵筆。','그림용 붓'],
  ['コンパス。','컴퍼스'], ['カレイ。','가자미'], ['オヒョウ。','마설가자미'],
  ['コマドリ。','붉은가슴울새'], ['クルマエビ。','보리새우'], ['アカエイ。','노랑가오리']]) {
  assert.equal(vocab.get(ja), ko, `Japanese noun identity ${ja}`);
}
assert.equal(changes.en.length, 0, 'Do not silently alter previously recorded English sources');
assert.equal(changes.ja.length, 0, 'Do not silently alter previously recorded Japanese sources');
const raw = JSON.stringify(rows, null, 2) + '\n';
fs.writeFileSync(path.join(here, 'reviewed-sentences.json'), raw);
const report = {schema:'chagok-semantic-review-build/v1', version:'chagok-bora-365-48k-v2-20261130',
  days:365, levels_per_day:12, reviewed_rows:rows.length, course_source_sentences:rows.length*2,
  reviewed_input_sha256:hash(raw), sources:Object.fromEntries(files.map(file => [file,hash(fs.readFileSync(path.join(root,file)))])),
  korean_slots:['ko_en','ko_ja'], shared_korean_alias:false, chunk_reconstruction:'all_exact',
  chunk_counts:chunkCounts, change_counts:Object.fromEntries(Object.entries(changes).map(([k,v])=>[k,v.length])),
  distinct_korean_pairs:rows.filter(r=>r.ko_en!==r.ko_ja).length,
  regression_examples:[at(4,4),at(1,6)], changes};
fs.writeFileSync(path.join(here,'semantic-review-build.json'), JSON.stringify(report,null,2)+'\n');
console.log(JSON.stringify({...report,changes:undefined,regression_examples:undefined},null,2));
