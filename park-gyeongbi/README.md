# Park Sojeong audio for the 경비지도사 course (95 lessons) — protected

Same voice and frozen producer as `production/park-bisang-20261219`
(`9729621e16e72a0f2b5d294901427c090fad5168`), with one difference: **nothing readable is published.**

- No lecture text is in this repository. Each render job asks the private 경비지도사 Worker
  (`/gyeongbi/voice-api/source`) with a GitHub OIDC token (audience `yebijun-gyeongbi-voice`).
  The Worker accepts only this branch's `park-gyeongbi-20261223.yml`. The text lives in a temp
  folder for one step, is checked against `manifest.json`, and is deleted.
- Parts travel between jobs in a **draft** release (`gyeongbi-parts-<run>`), which only people with
  push access can see. No Actions artifacts (those are downloadable by anyone on a public repository).
- Finished MP3 + sentence-timing JSON go to the private R2 bucket (`gyeongbi-audio-v1/`) through
  `/gyeongbi/voice-api/audio/<id>.(mp3|json)`, never overwriting. The draft is then deleted.
- `speech.py` changes how a few foreign tokens are read aloud (MI6, GSG-9 …). Screen text is unchanged.

Lesson ids: SE (경비업법, 40), CG (청원경찰법, 20), GH (경호학, 35). 20 batches, 29,582 sentences.

Start: add one file `park-gyeongbi/go/NNN` per push (001–004 start four chains; each run starts NNN+4).
Retry: add a batch numbered 101+ to `batches.json` with the incomplete lessons; it never chains.
Needs the 경비지도사 Worker (`yebijun-gyeongbi-study`) deployed with its `/gyeongbi/voice-api*` route
and the `GYEONGBI_VOICE_OUT` R2 binding. Until then every job stops at the fetch step with HTTP 404/401.
