# Park Sojeong candidate recovery in the existing private delivery workflow

This mode extends `.github/workflows/bora-private-yebijun.yml`; it does not add a
workflow, secret, environment, permission, recipient or service. The old export
job body, pinned reader checkout, FP32 conditions and original audio paths are
preserved. Its existing repository guard also excludes the explicit Park
delivery message domain. The existing global concurrency group is retained;
`queue: max` allows up to 100 pending runs and `cancel-in-progress: false`
preserves the running delivery. This changes pending retention, not the number
of running deliveries or the parent ownership/lease requirements.

**Preparation validation:** implementation tests use synthetic fixtures and do
not dispatch a producer or private-delivery job. The earlier adapter's CI run
`46360741445` passed at preparation base commit
`4113960f67410538dc98aad5881861c98f234755`; that run does not establish real
source-bank equality, protected credentials, production capacity or delivery.
Preparation commits use the exact first line:

```text
Park Sojeong private delivery preparation without dispatch
```

That message admits neither publisher. The existing keyless synthetic CI covers
the changed private workflow and Park source/test modules. Do not change a live
production request or delivery request as part of a preparation commit.

## Independent identities

The immutable delivery request binds all of these independently of the encrypted
candidate's own assertions:

- Current delivery parent: W06/W07, current private owner-context hash, and a new
  request ID. The private grant itself remains in the existing parent journal.
- Original producer: actual Actions run ID, attempt, original request commit,
  canonical request SHA, original worker and owner-context hash. The child checks
  that exact provider run is completed successfully in `bora-fp32-production.yml`
  and reads the actual original request Git blob at that commit.
- Original producer request, including exact script SHA and optional reviewed
  normalization flags. No new review, rewritten source or automatic waiver is
  fabricated in delivery.
- Exact candidate draft release tag/ID, asset ID/name/bytes/SHA. Candidate names
  bind the original producer run/attempt, not the later delivery run.
- Expected actual WAV SHA, MP3 SHA and four-hash `source_revision_id`, with the
  fixed profile, normalizer, renderer and execution-recipe pins.

`park-sojeong-delivery-request.example.json` is an intentionally invalid template
with null placeholders. Fill values from actual independently recorded provider
and production evidence. Never infer missing asset/run IDs or output hashes.
The complete field schema is enforced by `validate_request` in
`park_sojeong_delivery.py`.

Candidate bundle and final-envelope schemas are explicitly v2. The encrypted
metadata is `{schema, plan, generation, producer}`; the original source text is
inside this media-key envelope only. The frozen `validate_plan` reconstructs and
validates the source byte hash, normalization, chunks and every offset. The
embedded plan is not trusted merely because it decrypts. Public and encrypted
producer identities, the independently pinned request, source SHA, optional
review, actual decrypted WAV/MP3 bytes, and source revision must agree.

The old v1 candidate format had no actual remote output. It is refused here;
there is no claimed backward compatibility or relabelling path. Existing v1
chunk checkpoints and old FP32 envelopes keep their original identities.

## Parent launch, registration and acknowledgement

1. Under the existing private lifecycle protocol, the parent reads back a valid
   current lease/grant that explicitly covers this candidate delivery stage and
   lesson/source. It verifies the original producer is terminal and there is no
   other nonterminal external job for this worker. An existing producer grant
   is not silently converted to a delivery grant.
2. Record a pending launch mapping in the current private journal before push:
   unique delivery request ID, exact canonical request SHA, workflow/ref and
   original candidate identity. If interrupted, retain the mapping. Never
   relaunch because an Actions ID has not yet been found.
3. Only with actual launch authorization, commit the exact request at
   `bora-production/park-sojeong-delivery-request.json` using a message beginning
   `Park Sojeong private delivery request:`. The one existing private workflow
   routes this explicit message to `park_delivery`; the old exporter is skipped.
   Do not change `bora-production/request.json`, campaign, secrets or source bank.
4. Observe the real Actions ID, attempt, request commit and workflow. Register
   that real external job in the current worker journal using its existing CAS,
   then read it back. Only then write the same-Bora-repository acknowledgement:

   `bora-production/park-delivery-acks/{request_id}-r{delivery_run_id}-a{attempt}.json`

   Required fields are:

   ```text
   schema = park-sojeong-delivery-launch-ack/v1
   request_sha256 = canonical delivery request hash
   run_id, run_attempt, request_commit = actual delivery Actions identity
   worker_key, owner_binding_sha256 = current private delivery parent
   status = job_registered
   authority_mode = parent_verified_grant_child_bound_request
   child_live_grant_verification = false
   registered_at = actual timezone-qualified registration timestamp
   registration_journal_sha256 = exact registered private journal hash
   ```

   These acknowledgement commits do not match the workflow's push paths.
5. The child waits at most 300 seconds for this exact mapping before keys,
   candidate access or destination credentials. A missing/incorrect mapping
   fails closed. Every rerun attempt needs a new observed job registration and
   acknowledgement. The local gate expires after one hour.
6. The parent keeps its actual canonical owner/grant/source checks at least every
   ten minutes, while queued as well as running, and before any submission.
   On revocation, ownership loss, changed source or failed live check, cancel
   this exact Actions run and record its observed terminal result. Do not run a
   second child for that worker until the first is terminal. The acknowledgement
   is not a live cancellation channel. The child never claims private live-grant
   verification and has no private-state token for that purpose.
7. Read the real successful terminal run and metadata receipt, then recheck the
   current private grant. Verify the destination repo/branch, exact commit and
   immutable path, all returned byte hashes, original producer, request SHA and
   actual source revision. Retrieve the private MP3/WAV using the worker's
   existing approved private-repository access and hash the actual downloaded
   bytes before using them. Record the actual receipt and byte evidence through
   the existing journal/submission path. A path or outer report alone is not an
   audio artifact or proof of pronunciation.

An automation unable to maintain those checks and cancel its exact run must not
dispatch this mode. Parent interruption alone is never terminal evidence.

## Protected child steps and credential separation

| Step | Existing credential scope | Operation |
|---|---|---|
| Gate | Same-repository job token | Read the exact parent acknowledgement |
| Download | Same-repository job token | Verify original successful run/request; fetch pinned draft ZIP |
| Recover | Existing media key only | Unprivileged offline namespace; authenticate plan, producer and actual audio |
| Private write | Existing `YEBIJUN_AUDIO_WRITE_TOKEN` only | Append to the fixed existing private repo/branch; read back bytes |
| Receipt | Existing Actions artifact storage | Store metadata-only receipt |

No source key is needed for recovery: the native plan is authenticated inside
the existing media-key metadata envelope. The offline step does not receive
source/destination/GitHub tokens. Network steps reject source or media key
environment names, even empty values. Neither key values nor raw source are
printed. The workflow does not install models, synthesize, run ASR, modify pitch
or speed, or re-encode audio. The private writer receives only already verified
bytes; it independently rechecks requested audio hashes and immutable metadata.

The existing private destination is fixed:

```text
quddnr0107-lgtm/yebijun-muhanhoidok234
branch: audio/import-bora-originals-v4
private-assets/park-sojeong-audio/
  exam80-park-sojeong-48k-20261130-v1/
  LESSON/ACTUAL_SOURCE_REVISION_HEX/CANDIDATE_ZIP_SHA256/
    audio.wav
    audio.mp3
    manifest.json
    provenance.json
```

No branch is created. The branch and repository must already exist, be private,
and permit push with the already configured token. Existing files must match
exactly; only additions under this candidate directory may be staged. A normal
fast-forward push rejects concurrent branch advancement; there is no force,
automatic rebase, deletion or overwrite. A retry may reuse identical files but
still performs readback. Large files use target-directory LFS attributes only.
Readback verifies the actual remote commit, pointer hash/size and audio bytes;
LFS objects are fetched using a fresh empty LFS store instead of the upload
cache. Any mismatch prevents a completed receipt, even if a push already stored
the immutable files.

`manifest.json` is the unwrapped frozen generation manifest. `provenance.json`
binds the original producer, exact encrypted candidate and actual audio hashes.
The encrypted native plan is not exported. A delivery attempt's receipt is
separate from these immutable files, allowing an identical retry without changing
stored provenance. Only that receipt is uploaded by the workflow; no plaintext
audio, raw source, temporary directory or private metadata archive is uploaded
as a public Actions artifact.

The receipt and candidate keep quality, activation and promotion false. Storage
success does not replace ASR, listening, lexical, timing, editorial, final-render
or production-input review. Old audio is not retagged or overwritten.

## Entrypoints and tests

The existing workflow supplies paths and protected credentials:

```text
park_sojeong_delivery.py gate --output GATE
park_sojeong_delivery.py download --gate-report GATE --output CIPHER_INPUT
park_sojeong_delivery.py recover --gate-report GATE --input CIPHER_INPUT --output VERIFIED_PRIVATE
park_sojeong_delivery.py publish --gate-report GATE --input VERIFIED_PRIVATE --checkout NEW_CHECKOUT --output RECEIPT
```

The default request path is the explicit delivery request above. Tests use real
AES with synthetic keys/tiny PCM, an opaque MP3 byte fixture, fake provider
responses, and actual local Git index/commit operations. Remote API/push/fetch
and LFS download use explicit fake boundaries. They verify binding, absence of
plaintext before keyed success, owner/run acknowledgement, unchanged old paths,
credential separation, immutable collisions, non-fast-forward failure and exact
remote-byte mismatch handling. They do not claim real voice quality, media-key
availability, hosted capacity or successful real private delivery.
