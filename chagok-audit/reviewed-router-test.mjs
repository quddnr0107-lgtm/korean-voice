import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import {createHash, webcrypto} from 'node:crypto';

globalThis.crypto ??= webcrypto;
const plan = JSON.parse(fs.readFileSync(new URL('./bake-data/bake-plan.json', import.meta.url)));
const source = fs.readFileSync(new URL('./bora-v2-router.mjs',import.meta.url),'utf8')
  .replace('__CORPUS_SHA__',plan.corpus_sha256).replace('__SENTENCES_SHA__',plan.sentences_sha256);
const {createBoraV2AudioRouter} = await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));
const bytes = new Uint8Array(768).map((_,i)=>i%251);
const hash = createHash('sha256').update(bytes).digest('hex');
const profiles = {};
for(const profile of ['en','ja','ko_en','ko_ja']) {
  const count = profile.startsWith('ko_') ? 12 : 36;
  const ends = Array.from({length:count},(_,i)=>i*(2400+15600)+2400);
  profiles[profile] = {bytes:1024,days:Array.from({length:365},()=>[bytes.length,hash,ends.at(-1)+15600,100,ends])};
}
const index = {schema:'chagok-bora-site-index/v2',version:plan.version,corpus_sha256:plan.corpus_sha256,
  sentences_sha256:plan.sentences_sha256,profiles,total_day_tracks:1460};
const route = createBoraV2AudioRouter({index,fetcher:async(url,options)=>{
  assert.equal(options.headers.Range,'bytes=100-867');
  return new Response(bytes,{status:206,headers:{'Content-Range':'bytes 100-867/1024','Content-Length':'768'}});
}});
const origin='https://course.example/audio/bora/'+plan.version+'/';
for(const [profile,translation,slots] of [
  ['en','en',['en','ko_en','en']],['ja','ja',['ja','ko_ja','ja']],
  ['ko_en','en',['ko_en']],['ko_ja','ja',['ko_ja']]]) {
  test(`${profile}: course-specific Korean is explicit in every metadata cue`,async()=>{
    const response=await route(new Request(origin+profile+'/day-004.json'));
    assert.equal(response.status,200);
    const meta=await response.json();
    assert.equal(meta.translation_for,translation);
    assert.equal(meta.track.translation_for,translation);
    assert.equal(meta.profile,profile);
    assert.equal(meta.track.profile,profile);
    assert.equal(meta.corpus_sha256,plan.corpus_sha256);
    assert.equal(meta.track.segments.length,12*slots.length);
    for(const [i,cue] of meta.track.segments.entries()) {
      assert.equal(cue.source_slot,slots[i%slots.length]);
      assert.equal(cue.language,cue.source_slot.startsWith('ko_')?'ko':cue.source_slot);
      assert.equal(cue.day,4);
      assert.equal(cue.level,Math.floor(i/slots.length)+1);
    }
    const audio=await route(new Request(origin+profile+'/day-004.mp3',{headers:{Range:'bytes=20-44'}}));
    assert.equal(audio.status,206);
    assert.deepEqual(new Uint8Array(await audio.arrayBuffer()),bytes.slice(20,45));
  });
}
test('ambiguous shared Korean profile cannot enter the v2 router',async()=>{
  assert.equal((await route(new Request(origin+'ko/day-004.json'))).status,404);
});
test('an index from another manuscript fails before audio retrieval',async()=>{
  const wrong=createBoraV2AudioRouter({index:{...index,sentences_sha256:'0'.repeat(64)},fetcher:()=>assert.fail('no download')});
  assert.equal((await wrong(new Request(origin+'ja/day-004.mp3'))).status,503);
});
