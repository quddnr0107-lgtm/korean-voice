import assert from 'node:assert/strict';
import {writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import before from './source-worker.mjs';
import after from './candidate-worker.mjs';

const hash = value => createHash('sha256').update(value).digest('hex');
const base = 'https://fixture.invalid';
const audio = '/audio/bora/chagok-bora-365-48k-v1-20261129/';
const paths = ['/', '/ja', '/ja/', '/?full=1', '/ja?full=1', '/talk', '/workbook', '/workbook/sample.pdf', audio + 'en/day-001.json', audio + 'ja/day-365.json'];
const report = [];
for (const path of paths) {
  const request = new Request(base + path);
  const a = await before.fetch(request, {}, {}), b = await after.fetch(request, {}, {});
  let aBytes = new Uint8Array(await a.arrayBuffer()), bBytes = new Uint8Array(await b.arrayBuffer());
  const bytes = bBytes.length;
  if (path === '/workbook') {
    // Each response intentionally creates a fresh inquiry form key. No inquiry is submitted.
    const normalize = value => new TextEncoder().encode(new TextDecoder().decode(value).replace(/name="key" value="[a-f0-9-]{36}"/g, 'name="key" value="DYNAMIC-UUID"'));
    aBytes = normalize(aBytes); bBytes = normalize(bBytes);
  }
  const daily = ['/', '/ja', '/ja/'].includes(path);
  assert.equal(b.status, a.status, path);
  assert.equal(hash(aBytes) !== hash(bBytes), daily, path);
  assert.deepEqual(Object.fromEntries(b.headers), Object.fromEntries(a.headers), path);
  if (daily) {
    const html = new TextDecoder().decode(bBytes);
    assert.ok(html.includes('radio-app') && html.includes('radioJapaneseChunks'));
  }
  report.push({path, status: b.status, daily_page_changed: daily, bytes});
}
await writeFile(new URL('./radio-route-verification.json', import.meta.url), JSON.stringify(report, null, 2) + '\n');
console.log(JSON.stringify({routes: report.length, daily_pages: 3, unchanged_routes: report.length - 3, passed: true}));
