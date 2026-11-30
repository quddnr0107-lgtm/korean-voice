// Exercises the actual integrated page script, with only browser/media/network APIs mocked.
// This is not a second implementation of the player or its UI controller.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash,webcrypto} from 'node:crypto';
import vm from 'node:vm';
import test from 'node:test';
import {setTimeout as delay} from 'node:timers/promises';
const page=await readFile(new URL('./reviewed-page.html',import.meta.url),'utf8');
const script=page.match(/<script>([\s\S]*?)<\/script>/)?.[1];
assert.ok(script,'execute the exact script embedded in the delivered page');
const pageIds=new Set([...page.matchAll(/\bid="([^"]+)"/g)].map(match=>match[1]));
const reviewedRaw=await readFile(new URL('./reviewed-sentences.json',import.meta.url));
const rows=JSON.parse(reviewedRaw);
assert.equal(rows.length,4380,'review the complete 365-day manuscript');
assert.ok(rows.every(row=>typeof row.ko_en==='string'&&typeof row.ko_ja==='string'&&!('ko' in row)),
  'every reviewed row has separate English-course and Japanese-course Korean');
const plan=JSON.parse(await readFile(new URL('./bake-data/bake-plan.json',import.meta.url),'utf8'));
const version=plan.version,sentencesSHA=plan.sentences_sha256,corpusSHA=plan.corpus_sha256;
assert.match(version,/^chagok-bora-365-48k-v2-/);
assert.match(sentencesSHA,/^[a-f0-9]{64}$/);
assert.match(corpusSHA,/^[a-f0-9]{64}$/);
const audioBytes=new Uint8Array(768).map((_,i)=>i%253);
const sha=value=>createHash('sha256').update(value).digest('hex');
assert.equal(sha(reviewedRaw),plan.reviewed_input_sha256,'the bake plan is pinned to this exact reviewed manuscript');
async function until(predicate){
  for(let i=0;i<250;i++){if(predicate())return;await delay(2);}
  assert.fail('asynchronous player transition did not finish');
}

function metadataFixture(lang,day=1){
  let cursor=0;
  const segments=[];
  for(let level=1;level<=12;level++)for(const [position,slot] of [lang,'ko_'+lang,lang].entries()){
    const spoken=position===1?'ko':lang;
    const row=rows[(day-1)*12+level-1];
    segments.push({day,level,language:spoken,source_slot:slot,position_in_level:position,text:row[slot],
      start_sample:cursor,end_sample:cursor+2400});
    cursor+=2400+15600;
  }
  return {schema:'chagok-bora-site-day/v2',version,sentences_sha256:sentencesSHA,corpus_sha256:corpusSHA,
    profile:lang,language:lang,translation_for:lang,gap_ms:650,audio_url:`/audio/bora/${version}/${lang}/day-${String(day).padStart(3,'0')}.mp3`,
    track:{day,profile:lang,language:lang,translation_for:lang,sample_rate:24000,channels:1,bitrate_kbps:48,
      samples:cursor,bytes:audioBytes.length,sha256:sha(audioBytes),segments}};
}

function browserFixture({lang='en',day:requestedDay=1,autoPlaying=true,waitMetadata,waitDecode,unavailable=false,mutateMetadata}={}){
  const nodes=new Map(),timers=new Map(),blobs=new Map(),log=[],fetches=[];
  const local=new Map(),windowListeners=new Map(),documentListeners=new Map();
  let nextTimer=0,nextBlob=0,audio,activeElement;
  const now=Date.parse('2026-11-30T03:00:00Z');
  local.set('chagok-ladder-start-v1',String(Math.floor((now+9*3600000)/86400000)-(requestedDay-1)));
  class FixedDate extends Date{static now(){return now;}}
  class Node {
    constructor(tag='div'){this.tagName=tag.toUpperCase();this.children=[];this.dataset={};this.attributes={};this.listeners=new Map();this.textContent='';this.hidden=false;this.value='';this.checked=false;this.open=false;}
    append(...children){this.children.push(...children);}
    appendChild(child){this.children.push(child);return child;}
    replaceChildren(...children){this.children=[...children];}
    setAttribute(name,value){this.attributes[name]=String(value);}
    getAttribute(name){return this.attributes[name]??null;}
    removeAttribute(name){delete this.attributes[name];}
    addEventListener(name,callback){if(!this.listeners.has(name))this.listeners.set(name,[]);this.listeners.get(name).push(callback);}
    emit(name){for(const callback of this.listeners.get(name)||[])callback({target:this,preventDefault(){}});}
    showModal(){this.open=true;}
    close(){this.open=false;this.emit('close');}
    focus(){activeElement=this;}
  }
  const node=id=>{
    assert.ok(pageIds.has(id),`The real page must contain #${id}`);
    if(!nodes.has(id)){const n=new Node();n.id=id;nodes.set(id,n);}
    return nodes.get(id);
  };
  node('bilingual').checked=true;node('speed').value='.9';node('speechHelp').hidden=true;
  const body=new Node('body');
  const metadata=metadataFixture(lang,requestedDay);
  if(mutateMetadata)mutateMetadata(metadata);
  const decoded={sampleRate:24000,numberOfChannels:1,length:metadata.track.samples,
    getChannelData(){return new Float32Array(this.length);}};
  class Audio extends Node{
    constructor(){super('audio');audio=this;this.plays=[];this.paused=true;}
    play(){
      this.paused=false;
      this.plays.push({src:this.src,loop:this.loop,rate:this.playbackRate,preservesPitch:this.preservesPitch});
      log.push(this.loop?'unlock-play':'speech-play');
      if(autoPlaying&&!this.loop){const playing=this.onplaying;queueMicrotask(()=>playing?.());}
      return Promise.resolve();
    }
    pause(){this.paused=true;this.emit('pause');}
    playing(){this.paused=false;this.onplaying?.();this.emit('playing');}
    ended(){this.paused=true;this.onended?.();this.emit('ended');}
  }
  class Context{
    state='running';sampleRate=48000;destination={};
    resume(){log.push('context-resume');return Promise.resolve();}
    createBuffer(){return {};}
    createBufferSource(){return {connect(){},start(){}};}
  }
  class Offline{
    constructor(channels,frames,rate){assert.equal(rate,24000);}
    async decodeAudioData(){log.push('decode');if(waitDecode)await waitDecode;return decoded;}
  }
  const context=vm.createContext({Audio,Blob,DOMException,TextDecoder,TextEncoder,AbortController,
    crypto:webcrypto,Date:FixedDate,queueMicrotask,location:{pathname:lang==='ja'?'/ja':'/',href:''},
    localStorage:{getItem:key=>local.get(key)??null,setItem:(key,value)=>local.set(key,String(value))},
    URL:{createObjectURL(blob){const id='blob:radio-fixture-'+(++nextBlob);blobs.set(id,blob);return id;},revokeObjectURL:id=>blobs.delete(id)},
    document:{body,hidden:false,title:'',getElementById:node,createElement:tag=>new Node(tag),
      addEventListener:(name,callback)=>documentListeners.set(name,callback)},
    window:{AudioContext:Context,OfflineAudioContext:Offline,crypto:webcrypto,
      addEventListener:(name,callback)=>windowListeners.set(name,callback)},
    setTimeout(fn,ms){const id=++nextTimer;timers.set(id,{fn,ms});return id;},
    clearTimeout:id=>timers.delete(id),setInterval(){},
    async fetch(url,options){
      fetches.push({url,options});log.push('fetch');
      assert.match(url,new RegExp(`^/audio/bora/${version}/${lang}/day-${String(requestedDay).padStart(3,'0')}\\.(json|mp3)$`));
      if(url.endsWith('.json')){
        if(waitMetadata)await waitMetadata;
        if(unavailable)return new Response(JSON.stringify({message:'김보라 음원을 불러오지 못했습니다.'}),{status:503});
        return new Response(JSON.stringify(metadata));
      }
      return new Response(audioBytes);
    }
  });
  // No source replacement: globals, real show(), real event handlers and real adapter all execute.
  vm.runInContext(script,context,{filename:'reviewed-page.html:inline-script'});
  return {context,node,audio,body,timers,blobs,log,fetches,metadata,windowListeners,documentListeners,
    get activeElement(){return activeElement;},
    get speechPlays(){return audio.plays.filter(play=>!play.loop);},
    state(){return vm.runInContext('({day,step,round,phase,running,token,radioAudioPlaying})',context);},
    call(code){return vm.runInContext(code,context);},
    async advance(){
      const before=this.speechPlays.length;
      audio.ended();
      assert.equal(body.dataset.playing,'false','motion stops immediately at the real ended event');
      const gap=[...timers].find(([,timer])=>timer.ms===650);
      assert.ok(gap,'the completed utterance schedules the existing 650 ms gap');
      timers.delete(gap[0]);gap[1].fn();
      await until(()=>this.speechPlays.length===before+1);
    }
  };
}

for(const lang of ['en','ja'])test(`${lang}: actual page unlocks synchronously and plays target → Korean → target → next step`,async()=>{
  const f=browserFixture({lang});
  assert.equal(f.body.dataset.language,lang);
  assert.equal(f.node('list').children.length,12);
  f.node('play').onclick();
  assert.deepEqual(f.log.slice(0,3),['context-resume','unlock-play','fetch']);
  await until(()=>f.speechPlays.length===1&&f.body.dataset.playing==='true');
  assert.equal(f.fetches.length,2);
  assert.equal(f.speechPlays[0].rate,.9);
  assert.equal(f.speechPlays[0].preservesPitch,true);
  assert.equal(f.body.dataset.phase,lang);
  assert.equal(f.node('play').getAttribute('aria-pressed'),'true');
  await f.advance();assert.equal(f.state().phase,1);assert.equal(f.body.dataset.phase,'ko');
  await f.advance();assert.equal(f.state().phase,2);assert.equal(f.body.dataset.phase,lang);
  assert.equal(f.speechPlays[0].src,f.speechPlays[2].src,'target repeat reuses the decoded target clip');
  await f.advance();assert.equal(f.state().step,1);assert.equal(f.state().phase,0);
  assert.equal(f.node('stepLabel').textContent,'2 / 12 단계');
  assert.equal(f.node('list').children[1].getAttribute('aria-current'),'step');
  assert.equal(f.node('list').children[0].getAttribute('aria-current'),null);
  assert.equal(f.fetches.length,2,'one day loaded once across the complete cycle');
});

test('actual radio motion starts only at playing and stops on ended, buffering, native pause and user pause',async()=>{
  const f=browserFixture({autoPlaying:false});
  assert.equal(f.body.dataset.playing,'false');
  f.node('play').onclick();
  assert.equal(f.body.dataset.playing,'false','gesture unlock is silent and does not start decorative motion');
  await until(()=>f.speechPlays.length===1);
  assert.equal(f.body.dataset.playing,'false','a resolved play promise is not a real playing event');
  f.audio.playing();assert.equal(f.body.dataset.playing,'true');
  f.audio.emit('waiting');assert.equal(f.body.dataset.playing,'false');
  f.audio.playing();assert.equal(f.body.dataset.playing,'true');
  f.audio.pause();assert.equal(f.body.dataset.playing,'false');
  f.audio.playing();assert.equal(f.body.dataset.playing,'true');
  f.audio.ended();assert.equal(f.body.dataset.playing,'false');
  f.node('play').onclick();
  assert.equal(f.state().running,false);assert.equal(f.body.dataset.playing,'false');
  assert.equal(f.node('play').getAttribute('aria-pressed'),'false');
  assert.equal([...f.timers.values()].some(t=>t.ms===650),false,'pause cancels the pending phase transition');
});

test('actual pause/resume preserves the current Korean phase and restart returns to step one',async()=>{
  const f=browserFixture();f.node('play').onclick();await until(()=>f.speechPlays.length===1);
  await f.advance();const koreanURL=f.speechPlays.at(-1).src;
  f.node('play').onclick();assert.equal(f.state().running,false);assert.equal(f.state().phase,1);
  f.node('play').onclick();await until(()=>f.speechPlays.length===3);
  assert.equal(f.state().phase,1);assert.equal(f.speechPlays.at(-1).src,koreanURL);
  await f.advance();await f.advance();assert.equal(f.state().step,1);
  f.node('restart').onclick();await until(()=>f.speechPlays.length===6);
  assert.equal(f.state().step,0);assert.equal(f.state().phase,0);assert.equal(f.state().round,1);
  assert.equal(f.node('stepLabel').textContent,'1 / 12 단계');
});

test('actual bilingual toggle skips Korean and twelve single-language steps advance the round',async()=>{
  const f=browserFixture({lang:'ja'});f.node('bilingual').checked=false;
  f.node('play').onclick();await until(()=>f.speechPlays.length===1);
  for(let level=1;level<=12;level++){
    assert.equal(f.state().phase,0);assert.equal(f.state().step,level-1);
    await f.advance();
  }
  assert.equal(f.state().round,2);assert.equal(f.state().step,0);
  assert.equal(f.node('roundLabel').textContent,'2번째 반복');
  assert.equal(f.fetches.length,2);
});

test('switching bilingual off during Korean immediately starts the target repeat',async()=>{
  const f=browserFixture();f.node('play').onclick();await until(()=>f.speechPlays.length===1);await f.advance();
  f.node('bilingual').checked=false;f.node('bilingual').onchange();
  await until(()=>f.speechPlays.length===3);
  assert.equal(f.state().phase,2);assert.equal(f.body.dataset.phase,'en');
  assert.equal(f.speechPlays.at(-1).src,f.speechPlays[0].src);
  await f.advance();assert.equal(f.state().step,1);assert.equal(f.state().phase,0);
});

test('actual settings update playback speed immediately without restarting or fetching',async()=>{
  const f=browserFixture();f.node('play').onclick();await until(()=>f.speechPlays.length===1);
  const src=f.audio.src,plays=f.audio.plays.length;
  f.node('settingsOpen').onclick();assert.equal(f.node('settingsDialog').open,true);
  f.node('speed').value='1.1';f.node('speed').onchange();
  assert.equal(f.audio.playbackRate,1.1);assert.equal(f.audio.src,src);assert.equal(f.audio.plays.length,plays);
  f.node('speed').value='9';f.node('speed').onchange();assert.equal(f.audio.playbackRate,1.1,'unsupported rate does not apply');
  f.node('speed').value='.75';f.node('speed').onchange();assert.equal(f.audio.playbackRate,.75);
  await f.advance();assert.equal(f.speechPlays.at(-1).rate,.75);
  f.node('settingsClose').onclick({preventDefault(){}});
  assert.equal(f.node('settingsDialog').open,false);assert.equal(f.activeElement,f.node('settingsOpen'));
});

for(const playing of [false,true])test(`actual list selection jumps to step 12 while ${playing?'playing':'paused'}`,async()=>{
  const f=browserFixture({lang:'ja'});
  if(playing){f.node('play').onclick();await until(()=>f.speechPlays.length===1);}
  f.node('stepsOpen').onclick();assert.equal(f.node('stepsDialog').open,true);
  const count=f.speechPlays.length;
  f.node('list').children[11].children[0].onclick();
  if(playing)await until(()=>f.speechPlays.length===count+1);
  assert.equal(f.state().step,11);assert.equal(f.state().phase,0);assert.equal(f.state().running,playing);
  assert.equal(f.node('stepsDialog').open,false);assert.equal(f.activeElement,f.node('stepsOpen'));
  assert.equal(f.node('line').dataset.long,'true');
  assert.equal(f.node('line').children.map(unit=>unit.children[0].textContent).join(''),rows[11].ja);
  assert.ok(f.node('line').children.every(unit=>unit.children[1].textContent),'selected sentence retains all direct-reading glosses');
  assert.equal(f.node('list').children[11].getAttribute('aria-current'),'step');
  if(!playing)assert.equal(f.speechPlays.length,0,'selection alone does not start audio');
});

test('cancelled metadata and late decode cannot resume playback or animation',async t=>{
  for(const stage of ['metadata','decode'])await t.test(stage,async()=>{
    let release;const gate=new Promise(resolve=>{release=resolve;});
    const f=browserFixture(stage==='metadata'?{waitMetadata:gate}:{waitDecode:gate});
    f.node('play').onclick();
    if(stage==='decode')await until(()=>f.log.includes('decode'));
    f.node('play').onclick();release();await delay(25);
    assert.equal(f.state().running,false);assert.equal(f.speechPlays.length,0);assert.equal(f.body.dataset.playing,'false');
  });
});

test('actual load errors stop motion and expose the existing playback recovery help',async()=>{
  const f=browserFixture({unavailable:true});f.node('play').onclick();await until(()=>!f.state().running);
  assert.match(f.node('status').textContent,/불러오지 못했습니다/);
  assert.equal(f.node('speechHelp').hidden,false);assert.equal(f.body.dataset.playing,'false');
  assert.equal(f.speechPlays.length,0);
});

test('pagehide stops the real player and leaves the control in paused state',async()=>{
  const f=browserFixture();f.node('play').onclick();await until(()=>f.speechPlays.length===1);
  f.windowListeners.get('pagehide')();
  assert.equal(f.state().running,false);assert.equal(f.body.dataset.playing,'false');
  assert.equal(f.node('play').getAttribute('aria-pressed'),'false');
});

test('day 4, level 4 uses each course\'s reviewed Korean in the sentence, list, reading aids and audio cue',async()=>{
  const meanings={};
  const row=rows[(4-1)*12+3];
  assert.notEqual(row.ko_en,row.ko_ja,'the fixture must expose the historical shared-Korean mismatch');
  for(const lang of ['en','ja']){
    const f=browserFixture({lang,day:4});
    assert.equal(f.state().day,4);
    f.node('list').children[3].children[0].onclick();
    const rendered=f.node('line').children.map(unit=>unit.children.map(child=>child.textContent));
    assert.deepEqual(rendered,row.reading[lang],`${lang}: every shown phrase/gloss matches the reviewed row`);
    assert.equal(f.node('meaning').textContent,row['ko_'+lang]);
    assert.equal(f.node('list').children[3].children[0].children[1].textContent,row['ko_'+lang]);
    meanings[lang]=f.node('meaning').textContent;
    if(lang==='ja')assert.ok(rendered.some(([source,gloss])=>source==='あそこに'&&gloss==='저기에'),
      'the Japanese sentence must retain its explicit location');
    f.node('play').onclick();await until(()=>f.speechPlays.length===1);
    await f.advance();assert.equal(f.state().phase,1);
    const cue=f.metadata.track.segments[3*3+1];
    assert.equal(cue.source_slot,'ko_'+lang);
    assert.equal(cue.text,row['ko_'+lang]);
    assert.equal(f.body.dataset.phase,'ko');
    f.node('play').onclick();
  }
  assert.notEqual(meanings.en,meanings.ja,'switching courses must not reuse one common Korean translation');
});

for(const lang of ['en','ja'])test(`${lang}: the actual screen and step list agree with all 4,380 reviewed sentences`,()=>{
  const f=browserFixture({lang});
  const displayed=f.call(`(() => {
    const result=[];
    for(let d=1;d<=365;d++) {
      day=d;set=lesson(day);phase=0;round=1;running=false;
      for(let index=0;index<12;index++) {
        step=index;show();
        result.push({day:d,level:index+1,meaning:el('meaning').textContent,
          listMeaning:el('list').children[index].children[0].children[1].textContent,
          chunks:Array.from(el('line').children,unit=>Array.from(unit.children,child=>child.textContent))});
      }
    }
    return result;
  })()`);
  assert.equal(displayed.length,4380);
  for(let index=0;index<rows.length;index++){
    const actual=displayed[index],expected=rows[index],label=`${lang} ${expected.id}`;
    assert.equal(actual.day,expected.day,label);
    assert.equal(actual.level,expected.level,label);
    assert.equal(actual.meaning,expected['ko_'+lang],`${label}: screen Korean`);
    assert.equal(actual.listMeaning,expected['ko_'+lang],`${label}: list Korean`);
    assert.equal(JSON.stringify(actual.chunks),JSON.stringify(expected.reading[lang]),`${label}: phrase readings`);
    assert.equal(actual.chunks.map(unit=>unit[0]).join(lang==='en'?' ':''),expected[lang],`${label}: original source`);
  }
  assert.equal(f.fetches.length,0,'showing and selecting text does not request audio');
});

for(const lang of ['en','ja'])test(`${lang}: reviewed metadata rejects stale or cross-course provenance before any audio download`,async t=>{
  const other=lang==='en'?'ja':'en';
  const bad=[
    ['legacy schema',m=>m.schema='chagok-bora-site-day/v1'],
    ['old version',m=>m.version='chagok-bora-365-48k-v1-20261129'],
    ['old sentence hash',m=>m.sentences_sha256='385462b82b404579341dae968486f288ec87ca29b29461eafb1cb8348a065325'],
    ['old corpus hash',m=>m.corpus_sha256='d4855efb687feb2209244c295c1af535a40c7f26164037fd9ba80031b9f2bcd0'],
    ['metadata profile',m=>m.profile=other],
    ['metadata translation_for',m=>m.translation_for=other],
    ['track profile',m=>m.track.profile=other],
    ['track translation_for',m=>m.track.translation_for=other],
    ['Korean cue from other course',m=>m.track.segments[1].source_slot='ko_'+other],
    ['legacy undifferentiated Korean cue',m=>m.track.segments[1].source_slot='ko'],
    ['target cue from other course',m=>m.track.segments[0].source_slot=other]
  ];
  for(const [name,mutateMetadata] of bad)await t.test(name,async()=>{
    const f=browserFixture({lang,mutateMetadata});
    f.node('play').onclick();await until(()=>!f.state().running);
    assert.equal(f.fetches.length,1,'reject invalid cue provenance before downloading the MP3');
    assert.equal(f.speechPlays.length,0);
    assert.equal(f.log.includes('decode'),false);
    assert.equal(f.body.dataset.playing,'false');
    assert.equal(f.node('speechHelp').hidden,false);
  });
});
