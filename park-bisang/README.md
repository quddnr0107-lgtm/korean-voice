# Park Sojeong audio for the bisang course (270 lessons)

Same pipeline as `production/park-all-20261210`, with the frozen producer at
`9729621e16e72a0f2b5d294901427c090fad5168`. Lesson ids: BP (비상대비법, 44),
CD (민방위기본법, 44), DS (재난안전법, 146), KH (헌법, 36). `lessons.json` maps each
id to its script name. `bisang_ids.py` widens only the frozen lesson-id check.

Start: add one file `park-bisang/go/NNN` per push. Each run's `next` job starts
batch NNN+4 by workflow_dispatch, so four chains run until all 43 batches are done.
Releases: `park-bisang-<lesson>-20261219` (MP3 and sentence timing JSON). No site deployment.

Retry: a lesson whose parts failed (for example a 60-minute render timeout) is
re-rendered through a retry batch numbered 101 and up in `batches.json`; those
batches never start another batch, and a re-run attempt never starts one either.
