# 차곡차곡 365 · 한 손 라디오

The daily English and Japanese pages use the selected one-handed radio design: a large bottom play control, source phrases paired with small Korean literal readings, and quiet playback motion driven by real media events.

## Scope

- 365 days × 12 levels in both languages; all 8,760 original target-language sentences remain byte-for-byte reconstructible.
- Existing 김보라 48 kbps mono audio and target → Korean → target progression remain in use.
- A native language picker, settings dialog, and 12-step selection dialog keep the main screen simple.
- Source/gloss pairs wrap together. Long individual Japanese phrases are sized separately from the full sentence.
- The main reading region scrolls within the viewport; the bottom player occupies its own row and never overlays the reading region.
- Dark appearance and reduced-motion preferences are supported.
- Full-course pages, audio routing, workbook routes and order storage are outside this UI patch.

## Files

- `radio-shell.html`: semantic markup and responsive styles.
- `radio-ui.js`: phrase rendering, dialogs, step selection and real playback state.
- `english-gloss.js`, `japanese-gloss.js`: explicit phrase mappings over existing manuscript templates.
- `radio-page.html`: assembled public daily page used for deployment.
- `build_radio.py`: guarded patch builder for a privately downloaded Worker module.
- `radio-corpus-test.mjs`: integrity checks against the fixed audio corpus in `../chagok-bora-full/sentences.json.gz`.
- `radio-playback-test.mjs`: playback behavior checks against the assembled page script.
- `radio-route-test.mjs`: comparison of the private original/candidate Worker routes; requires those local files and never submits a purchase inquiry.
- `radio-*-verification.json`, `radio-build.json`: verification evidence.

## Rebuild

To reproduce this release, use the privately retained pre-change Worker as `source-worker.mjs` (SHA-256 `f8dcaeb9c34eefbf4f1a8f2856375048246b3d9b93a18c67b94dc1c0bad19e0e`), then run:

```sh
python build_radio.py source-worker.mjs
node --check radio-page.js
node --check candidate-worker.mjs
node radio-corpus-test.mjs
node --test radio-playback-test.mjs
node radio-route-test.mjs
```

The builder accepts only that recorded baseline. A download taken after this release has the new UI already; inspect and deliberately adapt the patch before applying it to a newer source. Keep the complete Worker and its settings out of this public repository. Upload only after confirming the live baseline and preserve all current bindings/settings; verify the downloaded source hash again after upload.

This change does not start another audio-generation run or enable monitoring.
