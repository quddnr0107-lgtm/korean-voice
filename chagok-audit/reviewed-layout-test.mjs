import assert from 'node:assert/strict';
import {readFile, mkdir, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {resolve, dirname} from 'node:path';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

// Layout-only: serve the exact production HTML; never request or synthesize audio.
const here = dirname(fileURLToPath(import.meta.url));
const html = await readFile(resolve(here, 'reviewed-page.html'));
const rows = JSON.parse(await readFile(resolve(here, 'reviewed-sentences.json'), 'utf8'));
const output = resolve(here, 'reviewed-layout-results');
await mkdir(output, {recursive:true});
const server = createServer((request, response) => {
  const path = new URL(request.url, 'http://localhost').pathname;
  if (path === '/' || path === '/ja') {
    response.writeHead(200, {'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'});
    response.end(html);
  } else {
    response.writeHead(path === '/favicon.ico' ? 204 : 404);
    response.end();
  }
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
const browser = await chromium.launch({headless:true});
const report = {schema:'chagok-reviewed-radio-layout/v2', tested_at:new Date().toISOString(), cases:[], errors:[], audio_requests:[]};

try {
  for (const width of [320, 375, 1366]) {
    const context = await browser.newContext({viewport:{width,height:width === 320 ? 740 : width === 375 ? 812 : 900},deviceScaleFactor:1,isMobile:width < 700,hasTouch:width < 700});
    for (const lang of ['en','ja']) {
      const page = await context.newPage();
      page.on('pageerror', error => report.errors.push({width,lang,message:error.message}));
      page.on('request', request => { if (request.url().includes('/audio/')) report.audio_requests.push(request.url()); });
      await page.goto(origin + (lang === 'ja' ? '/ja' : '/'), {waitUntil:'domcontentloaded'});
      await page.locator('.radio-unit').first().waitFor();
      await page.evaluate(() => document.fonts.ready);

      // At 320px cover every distinct wide unit in each typography state.
      // Wider screens only repeat the two longest units and the long day-one sentence.
      const selection = await page.evaluate(({full}) => {
        const cases = new Map(), seen = new Set();
        let longest = {length:0}, longestGloss = {length:0}, mostChunks = {length:0};
        const add = (d, s, reason) => {
          const key = d + ':' + s;
          if (!cases.has(key)) cases.set(key,{day:d,step:s,reasons:[]});
          cases.get(key).reasons.push(reason);
        };
        add(1,0,'first-step'); add(1,11,'day-one-long-sentence'); add(4,3,'course-specific-korean');
        for (let d = 1; d <= 365; d++) for (let s = 0; s < 12; s++) {
          const chunks = isJa ? reviewedJapaneseChunks(d,s) : reviewedEnglishChunks(d,s);
          const text = lesson(d).lines[s];
          const long = chunks.length > 4 || text.length > (isJa ? 30 : 65);
          if (chunks.length > mostChunks.length) mostChunks = {day:d,step:s,length:chunks.length};
          for (const [source,gloss] of chunks) {
            if (gloss.length > longestGloss.length) longestGloss = {day:d,step:s,length:gloss.length,text:gloss};
            const glossKey = 'gloss:' + gloss + ':' + long;
            if (full && gloss.length >= 16 && !seen.has(glossKey)) { seen.add(glossKey); add(d,s,'wide-gloss:' + gloss); }
            if (source.length > longest.length) longest = {day:d,step:s,length:source.length,text:source};
            const key = source + ':' + long;
            if (full && source.length >= (isJa ? 10 : 21) && !seen.has(key)) {
              seen.add(key); add(d,s,'wide-unit:' + source);
            }
          }
        }
        add(longest.day,longest.step,'longest-unit:' + longest.text);
        add(mostChunks.day,mostChunks.step,'most-chunks');
        add(longestGloss.day,longestGloss.step,'longest-gloss:' + longestGloss.text);
        return {cases:[...cases.values()],longest,longestGloss,wideTypographyCases:seen.size};
      }, {full:width === 320});

      for (const selected of selection.cases) {
        const result = await page.evaluate(({d,s}) => {
          day = d; set = lesson(day); step = s; round = 1; phase = 0; running = false;
          radioRenderedKey = ''; show();
          const rect = node => {
            const r = node.getBoundingClientRect();
            return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};
          };
          const main = el('radioMain'), dock = document.querySelector('.radio-dock');
          const units = [...el('line').children].map(unit => {
            const source = unit.querySelector('.radio-source'), gloss = unit.querySelector('.radio-gloss');
            const range = document.createRange(); range.selectNodeContents(source);
            const lines = [...range.getClientRects()].map(r => Math.round(r.top * 10) / 10);
            return {source:source.textContent,gloss:gloss.textContent,childCount:unit.children.length,unit:rect(unit),sourceRect:rect(source),glossRect:rect(gloss),sourceLines:new Set(lines).size};
          });
          return {viewport:{width:innerWidth,height:innerHeight},documentWidth:document.documentElement.scrollWidth,main:rect(main),mainClientWidth:main.clientWidth,mainScrollWidth:main.scrollWidth,dock:rect(dock),play:rect(el('play')),units,meaningHidden:getComputedStyle(el('meaning')).display === 'none',fullMeaning:el('meaning').textContent,listMeaning:el('list').children[s].querySelector('.radio-list-gloss').textContent};
        }, {d:selected.day,s:selected.step});
        const label = `${width}px ${lang} day ${selected.day} step ${selected.step + 1}`;
        try {
          assert(result.documentWidth <= width + 1, `${label}: document horizontal overflow`);
          assert(result.mainScrollWidth <= result.mainClientWidth + 1, `${label}: reader horizontal overflow`);
          assert(result.main.bottom <= result.dock.top + 1, `${label}: dock covers reader`);
          assert(result.dock.top >= 0 && result.dock.bottom <= result.viewport.height + 1, `${label}: dock outside viewport`);
          assert(result.play.top >= 0 && result.play.bottom <= result.viewport.height + 1, `${label}: play outside viewport`);
          assert(result.meaningHidden, `${label}: duplicate full translation visible`);
          const expected=rows[(selected.day-1)*12+selected.step];
          assert.equal(result.fullMeaning,expected['ko_'+lang],`${label}: full Korean belongs to the current course`);
          assert.equal(result.listMeaning,expected['ko_'+lang],`${label}: list Korean belongs to the current course`);
          assert.deepEqual(result.units.map(unit=>[unit.source,unit.gloss]),expected.reading[lang],`${label}: displayed phrases match the reviewed manuscript`);
          for (const unit of result.units) {
            assert.equal(unit.childCount,2,`${label}: source/gloss pair structure`);
            assert(unit.gloss.trim(),`${label}: empty gloss`);
            assert.equal(unit.sourceLines,1,`${label}: source wraps inside a unit: ${unit.source}`);
            assert(unit.sourceRect.left >= result.main.left - 1 && unit.sourceRect.right <= result.main.right + 1, `${label}: source outside reader: ${unit.source}`);
            assert(unit.glossRect.left >= result.main.left - 1 && unit.glossRect.right <= result.main.right + 1,`${label}: gloss outside reader: ${unit.gloss}`);
            assert(unit.glossRect.top >= unit.sourceRect.bottom - 1,`${label}: gloss overlaps source`);
            const sourceCenter = (unit.sourceRect.left + unit.sourceRect.right) / 2;
            const glossCenter = (unit.glossRect.left + unit.glossRect.right) / 2;
            assert(Math.abs(sourceCenter - glossCenter) <= 1,`${label}: source/gloss misaligned`);
          }
          report.cases.push({width,lang,day:selected.day,step:selected.step + 1,units:result.units.length,reasons:selected.reasons,result:'passed'});
        } catch (error) {
          await page.screenshot({path:resolve(output,`FAIL-${width}-${lang}-${selected.day}-${selected.step + 1}.png`),fullPage:true});
          await writeFile(resolve(output,'failure-geometry.json'),JSON.stringify({label,result},null,2));
          throw error;
        }
      }

      // Screenshots show actual day-one level 12 at mobile widths, plus the longest unit.
      if (width < 700) {
        for (const shot of [{day:1,step:11,name:'day-one-long'}, {...selection.longest,name:'longest-unit'}, {...selection.longestGloss,name:'longest-gloss'}]) {
          await page.evaluate(({d,s}) => {day=d;set=lesson(day);step=s;radioRenderedKey='';show();}, {d:shot.day,s:shot.step});
          await page.screenshot({path:resolve(output,`${width}-${lang}-${shot.name}.png`),fullPage:true});
        }
      }

      // Native dialogs: keyboard dismissal, focus return, and a real step selection.
      if (width === 320) {
        await page.evaluate(() => {day=1;set=lesson(day);step=0;radioRenderedKey='';show();});
        await page.locator('#settingsOpen').click();
        assert(await page.locator('#settingsDialog').evaluate(node => node.open),'settings opens');
        await page.keyboard.press('Tab');
        assert(await page.locator('#settingsDialog').evaluate(node => node.contains(document.activeElement)),'dialog keeps keyboard focus');
        await page.keyboard.press('Escape');
        assert.equal(await page.locator('#settingsDialog').evaluate(node => node.open),false,'Escape closes settings');
        assert.equal(await page.evaluate(() => document.activeElement.id),'settingsOpen','focus returns to settings trigger');
        await page.locator('#stepsOpen').click();
        await page.locator('#list button[data-step="1"]').click();
        assert.equal(await page.locator('#stepsDialog').evaluate(node => node.open),false,'step selection closes sheet');
        assert.match(await page.locator('#stepLabel').textContent(),/^2 \/ 12/,'step selector updates real state');
        await page.emulateMedia({reducedMotion:'reduce',colorScheme:'dark'});
        const reduced = await page.evaluate(() => {
          running=true;radioSetPlayback(true);show();
          return {animation:getComputedStyle(document.querySelector('.radio-wave i')).animationName,background:getComputedStyle(document.body).backgroundColor};
        });
        assert.equal(reduced.animation,'none','reduced motion disables the waveform');
        assert.equal(reduced.background,'rgb(27, 41, 61)','dark palette active');
        await page.evaluate(() => {running=false;radioSetPlayback(false);show();});
        report.cases.push({width,lang,dialogs:'passed',reducedMotion:'passed',darkMode:'passed'});
      }
      await page.close();
    }
    await context.close();
  }
  assert.deepEqual(report.errors,[],'browser script errors');
  assert.deepEqual(report.audio_requests,[],'layout check unexpectedly requested audio');
  report.result='passed';
  console.log(JSON.stringify({result:report.result,checks:report.cases.length,widths:[320,375,1366],audioRequests:report.audio_requests.length}));
} catch (error) {
  report.result='failed'; report.failure=error.stack;
  throw error;
} finally {
  await writeFile(resolve(output,'report.json'),JSON.stringify(report,null,2));
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
