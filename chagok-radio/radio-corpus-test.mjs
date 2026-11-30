import assert from 'node:assert/strict';
import {readFile, writeFile} from 'node:fs/promises';
import {gunzipSync} from 'node:zlib';
import {createHash} from 'node:crypto';
import vm from 'node:vm';

const here = new URL('./', import.meta.url);
const corpusPath = process.argv[2] || new URL('../chagok-bora-full/sentences.json.gz', here);
let raw = await readFile(corpusPath);
if (raw[0] === 31 && raw[1] === 139) raw = gunzipSync(raw);
assert.equal(createHash('sha256').update(raw).digest('hex'), '385462b82b404579341dae968486f288ec87ca29b29461eafb1cb8348a065325');
const rows = JSON.parse(raw);
const html = await readFile(new URL('radio-page.html', here), 'utf8');
const script = html.split('<script>')[1].split('</script>')[0];
const context = vm.createContext({});
vm.runInContext(script.slice(0, script.indexOf('const isJa')) + '\n' +
  await readFile(new URL('english-gloss.js', here), 'utf8') + '\n' +
  await readFile(new URL('japanese-gloss.js', here), 'utf8') + '\nthis.readers={en:radioEnglishChunks,ja:radioJapaneseChunks};', context);
assert.equal(rows.length, 4380);
const report = {sentences_per_language: rows.length, languages: {}};
for (const lang of ['en', 'ja']) {
  let units = 0, maximum = 0;
  for (const row of rows) {
    const chunks = context.readers[lang](row.day, row.level - 1);
    assert.equal(chunks.map(([source]) => source).join(lang === 'en' ? ' ' : ''), row[lang], `${lang}:${row.id}`);
    for (const [source, gloss] of chunks) {
      assert.ok(source && gloss && /[가-힣]/.test(gloss), `${lang}:${row.id}: missing gloss`);
      assert.ok(!/[{}~|]/.test(gloss), `${lang}:${row.id}: unresolved template`);
      units++; maximum = Math.max(maximum, [...source].length);
    }
  }
  report.languages[lang] = {units, maximum_source_characters: maximum, originals_preserved: true, untranslated: 0};
}
await writeFile(new URL('radio-corpus-verification.json', here), JSON.stringify(report, null, 2) + '\n');
console.log(JSON.stringify(report, null, 2));
