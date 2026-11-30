# Final preparation and publication

This is an internal coordinating review, using the user's existing authorization
to correct and deploy the course. It does not request another user confirmation.
No request file is created automatically, and preparing an artifact cannot
publish a release.

Commit these new files and install `bake-final-workflow.yml` as
`.github/workflows/chagok-final-release.yml`:

- `bake-final-io.py`
- `bake-final-release.py`
- `bake-final-test.py`
- `bake-final-README.md`

The workflow also uses the existing, committed bake/repair helpers,
`build-reviewed-index.py`, and its `reviewed-index-test.py` fixture. It installs
only FFmpeg and uses Python's standard library. No TTS or ASR model is executed.
The original renderer remains SHA256-pinned by `bake-common.verify_plan`.

## Outputs and reuse

The preparation artifact is named `chagok-v2-final-reviewed-<run_id>` and contains:

```text
release/                        Exactly nine public release assets
  chagok-bora-{en,ja,ko_en,ko_ja}-365days-48k.zip
  chagok-bora-{en,ja,ko_en,ko_ja}-cues.json
  chagok-bora-release-summary.json
site-index.json                 Compact verified Worker index; not a release asset
final-prepared.json             Exact final asset/index/evidence hashes
evidence/
  prepare-request.json
  base-summary.json
  base-inventory.json
  clip-inventory.json
  spoken-qa.json
  approved-overlay/             Present only when explicitly approved repairs exist
```

The workflow validates the base summary, all four full cue documents, source
mapping, 365-day coverage, 650 ms gaps, every stored ZIP member/hash/range and
internal/external cue equality before using any base MP3. It then extracts only
the 1,460 canonical day filenames. Without an overlay, every day MP3 remains
byte-identical. With an overlay, it restores original and delta sentence
checkpoints once, applies only the approved replacements, and rebuilds only
affected day/profile pairs from the original sentence MP3s. Unaffected day MP3s
remain byte-identical. No existing assembled MP3 is decoded for rebuilding.

Every final profile is checked again, including FFprobe's 48 kbps mono 24 kHz
format. The ZIP containers are rebuilt deterministically to include current
final assembly provenance, while unchanged audio payloads are preserved. The
separate publication stage never repackages any file.

A second, small artifact named `chagok-v2-final-review-small-<run_id>` contains
the index, summary, final preparation manifest/request, gzipped selected
inventory and QA, and `final-review-transfer.json`. It contains no MP3 or ZIP
bundle. The transfer receipt records the full artifact's actual ID and digest
returned by the successful upload step, plus its run/commit/workflow pins.
Download this small artifact for coordinating review; publication still fetches
and verifies the exact original full artifact, including every audio byte.

## Input artifacts

Every Actions artifact reference has all of these fields:

```json
{
  "artifact_id": 123,
  "run_id": 456,
  "head_sha": "EXACT_40_HEX_WORKFLOW_COMMIT",
  "name": "EXACT_ARTIFACT_NAME",
  "sha256": "EXACT_64_HEX_ARTIFACT_ZIP_DIGEST",
  "workflow_path": ".github/workflows/EXACT_WORKFLOW_FILENAME.yml"
}
```

The downloader checks repository, completed successful run, commit, workflow
path, artifact ID/name/run, expiration, actual ZIP bytes/digest, and the API's
digest when present. The archive must contain bounded regular files; traversal,
duplicate names, encryption and symlinks are rejected. Artifact contents are
never executed. Public outputs copy only explicitly named audio/JSON evidence;
no private Worker source is read or included.

JSON inputs (QA or an explicit repair request/review) support either:

```json
{"kind":"repository","path":"chagok-audit/spoken-qa.json.gz","sha256":"DECOMPRESSED_JSON_SHA256"}
```

or:

```json
{"kind":"artifact","artifact":{"...":"all artifact pins above"},"member":"exact/path/spoken-qa.json.gz","sha256":"DECOMPRESSED_JSON_SHA256"}
```

JSON input SHA256 always covers the exact decompressed JSON bytes. Artifact
SHA256 covers the downloaded artifact ZIP itself. Repository paths are resolved
inside the checked-out commit.

## Select the final inventory before building complete QA

The existing base prepared artifact contains `bake-restored.json`. To compute
the exact selected inventory without first restoring every sentence MP3:

```bash
python chagok-audit/bake-final-release.py select-inventory \
  --data-dir chagok-audit/bake-data \
  --base-inventory /path/to/base/bake-restored.json \
  --output /path/to/selected-inventory.json
```

For repairs, additionally provide `--overlay-dir /path/to/approved-overlay` and
`--overlay-sha256 <exact manifest hash>`. The overlay is fully validated, including
its two independent recognition results. The derived inventory must subsequently
match the actual restored/merged inventory byte-for-byte. A focused real-codec
test checks this equivalence.

Give that inventory to `build-spoken-qa.py`. The final QA document must use the
existing `chagok-bora-spoken-qa/v1` schema, have `complete:true` and
`publication_allowed:true`, include the current sentence/corpus hashes and
`clip_inventory_sha256`, and cover every selected ID with its actual selected
MP3 SHA256. Missing evidence, stale pre-repair MP3 hashes, unresolved statuses,
or missing written reasons for reviewed equivalence/uncertainty all block
preparation. `reviewed_uncertain` remains separately counted; it is never an ASR
pass.

## Stage 1: prepare request

Create `chagok-audit/bake-final-request.json` only when the selected overlay and
complete QA are ready. Common fixed fields for both stages:

```json
{
  "schema": "chagok-bora-final-request/v1",
  "version": "chagok-bora-365-48k-v2-20261130",
  "repository": "quddnr0107-lgtm/korean-voice",
  "plan_sha256": "6a65688014545d56ae831451a5e2ec25bf123c305f1d4566f812918729a4a0db",
  "reviewed_input_sha256": "bf2b23f8b5daa1fe0b31837d379af46ff9c40de606b713f5a97e83d37a132b5c",
  "renderer_sha256": "d432352c17fc38bd97c45cb1a9ab8ca185ef0696344d2815c840af20649e4eb3",
  "asset_anchor": "5c18cc49d0c1d646059cee9882dad42064f1e600"
}
```

Add these preparation fields:

```json
{
  "mode": "prepare",
  "publication_approved": false,
  "staging_tag": "chagok-bora-365-48k-v2-staging-20261130",
  "base": {
    "artifact": {"...": "pins of chagok-bora-v2-prepared-<run_id>"},
    "summary_source_commit": "EXACT_40_HEX_SOURCE_COMMIT_RECORDED_IN_BASE_SUMMARY",
    "summary_sha256": "EXACT_BASE_SUMMARY_SHA256",
    "inventory_sha256": "EXACT_BASE_BAKE_RESTORED_JSON_SHA256"
  },
  "qa": {"kind":"repository","path":"chagok-audit/spoken-qa.json.gz","sha256":"EXACT_QA_SHA256"},
  "overlay": null
}
```

For an existing approved overlay artifact, replace `overlay:null` with:

```json
{"kind":"approved","artifact":{"...":"approved overlay artifact pins"},"sha256":"EXACT_REPAIR_OVERLAY_JSON_SHA256"}
```

The archive may have enclosing directories but must contain exactly one
`repair-overlay.json` basename. Its neighboring files must satisfy the existing
`repair-common.load_overlay` checks.

If the candidate artifact already exists but the approved overlay has only been
prepared locally, the same overlay can be recreated without a separate upload:

```json
{
  "kind": "candidates",
  "artifact": {"...":"candidate artifact pins"},
  "request": {"kind":"repository","path":"chagok-audit/selected-repair-request.json","sha256":"EXACT_REQUEST_SHA256"},
  "review": {"kind":"repository","path":"chagok-audit/selected-repair-review.json","sha256":"EXACT_REVIEW_SHA256"},
  "sha256": "EXACT_PRECOMPUTED_APPROVED_OVERLAY_SHA256"
}
```

The tokenless preparation step calls the unchanged `repair-overlay.approve`
with those explicit decisions and requires its resulting manifest to match the
already selected overlay SHA. This does not choose repairs or approve candidates
automatically.

## Stage 2: publish request

Review the completed final artifact, its `final-prepared.json`, `site-index.json`,
QA counts and all nine assets. Then replace the request's mode-specific fields:

```json
{
  "mode": "publish",
  "publication_approved": true,
  "approval": {"decision":"publish","reviewer":"assistant","reason":"Concrete coordinating review of this exact final output."},
  "final": {
    "artifact": {"...":"pins of chagok-v2-final-reviewed-<run_id>"},
    "manifest_sha256": "SHA256_OF_FINAL_PREPARED_JSON",
    "final_assembly_commit": "EXACT_PREPARE_WORKFLOW_COMMIT",
    "summary_sha256": "COPY_FROM_FINAL_PREPARED_JSON",
    "index_sha256": "COPY_FROM_FINAL_PREPARED_JSON",
    "qa_sha256": "COPY_FROM_FINAL_PREPARED_JSON",
    "inventory_sha256": "COPY_FROM_FINAL_PREPARED_JSON",
    "repair_overlay_sha256": null,
    "assets": ["COPY_THE_EXACT_NINE_ASSET_OBJECTS_FROM_FINAL_PREPARED_JSON"]
  }
}
```

Copy the real overlay SHA instead of `null` when repairs were used. All nine
asset objects include their exact filename, bytes, SHA256 and download URL.
The workflow validates the original preparation request/evidence again, all
selected audio QA and overlay hashes, the compact index and ZIP ranges, and all
nine final file hashes before constructing a publication API client.

Existing remote assets are immutable: a conflicting digest stops the operation.
An interrupted upload can be retried with the same request. The release becomes
public only after all nine remote assets match. No upload uses a candidate or
unapproved QA result. The index remains a separate reviewed artifact for the
root-owned Worker deployment.

## Source commit meaning

`source_commit` and `final_assembly_commit` identify the actual preparation
workflow commit that revalidated the base, assembled approved repairs, and
packaged the final assets. `base_preparation_commit` separately identifies the
actual workflow commit that produced the base prepared artifact.
`base_summary_source_commit` preserves the source commit recorded in that base
summary. These can differ after a retry because the original bake planner
retains the initial production-origin commit. Both are separately pinned, so
the initial synthesis origin is not mistaken for a later assembly execution.
The approved repair manifest retains its own
request/model/recipe/recognition provenance. `asset_anchor` identifies only the
existing commit used to anchor the release tag.

The publication request is usually a later commit. It is recorded separately
as `publication_commit` in the publication receipt and release body, and never
rewrites the prepared summary, ZIP README, index or MP3s.

## Local verification

```bash
python -m py_compile chagok-audit/bake-final-io.py chagok-audit/bake-final-release.py
python chagok-audit/bake-final-test.py -v
```

Local CLI commands mirror workflow steps: `validate-request`, `fetch`, `restore`
(repair path only), `prepare`, `verify`, `publish`. Inspect `--help` for exact
arguments. `fetch` and `restore` are read-only external operations; only `publish`
can mutate a release, and it rejects a preparation request or a missing explicit
final approval.
