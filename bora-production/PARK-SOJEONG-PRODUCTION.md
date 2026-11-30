# Park Sojeong mode in the existing Bora workflow

This is an isolated code candidate for `quddnr0107-lgtm/korean-voice`, based on
production branch `integrated-lectures-premium-20261028` at
`3c669eb41987b3515a7c197540bb06343429f19e`. It has synthetic local validation;
it has not been dispatched, run on an Actions runner, or remotely validated.
No secret, permission, protected environment, source bank, or FP32 namespace is
added or changed. The existing five FP32 jobs are preserved, apart from selecting
the eager branch before its preflight.

## Scope and fixed voice

The new explicit `park_sojeong` request selects one protected job for one lesson.
The existing trigger remains a push changing `bora-production/request.json`.
The existing concurrency, `admin-law-premium-production` environment, and
offline namespace/key checks remain in force. The existing workflow's global
concurrency can queue different workers; this candidate does not increase it.

The frozen producer/profile/normalizer/supervisor in `park_sojeong_voice/` are
copied byte for byte. The producer uses the documented Park Sojeong recipe:
Qwen3 CustomVoice pinned model revision, Korean/Sohee, CPU BF16 SDPA, seed 5192,
fixed generation settings, 24 kHz mono WAV and 48 kbps MP3. It splits only at
sentence/clause boundaries, preserves every source offset, and checks natural
EOS and raw sample counts. It does not alter rate or pitch. The runtime checks
every frozen file digest before processing a request, and the producer checks
every model digest and package version before inference.

The actual final `source_revision_id` is the frozen producer's canonical hash of
script SHA, voice recipe SHA, actual WAV SHA, and actual MP3 SHA. A pre-synthesis
source hash remains `source_script_revision_id`. Quality, human listening,
lexical completeness, and production promotion remain false until separately
reviewed. This workflow stores a draft candidate; it never activates audio or
publishes the old whole-course production index.

## Parent authority and the launch-registration race

W06/W07 are the actual worker parents. They use their existing connector to read
the private `yebijun-muhanhoidok234` canonical grant, state, and journal. The
remote child has no cross-repository credential and **does not claim to have
read or independently verified that grant**. The lifecycle protocol's existing
caller CAS/live-check obligations remain with the parent.

1. The parent obtains and reads back its actual lease/grant using the existing
   lifecycle functions. It verifies that this lesson, current source SHA, and
   voice migration are authorized. It must have no other nonterminal producer
   job for the same worker. Record a pending launch mapping with a unique
   request ID, exact proposed request SHA, and target workflow/ref before push.
2. Construct the exact request shown in `park-sojeong-request.example.json`,
   replacing every example value. `owner_binding_sha256` is a canonical hash of
   the actual private owner/run/lease/grant/dispatch/read-commit context. Keep
   the underlying tokens only in the existing private parent journal; do not
   put them in the request or acknowledgement. This hash binds the parent
   context, and is not a claim of child-side grant verification.
3. After the authorized request push, resolve the **actual** Actions run ID,
   attempt, workflow, request commit, and status. Do not infer an ID from a
   timestamp, pending mapping, or request name. Record that real external job in
   the existing owner journal using its CAS and read back the result.
4. Only after that readback, write this same-Bora-repository acknowledgement:
   `bora-production/park-launch-acks/{request_id}-r{run_id}-a{attempt}.json`.
   Required fields are defined by `validate_acknowledgement` in
   `park_sojeong_contract.py`. They bind request SHA, actual run/attempt/request
   commit, worker, owner-context SHA, registration time, and the actual private
   registration journal SHA. `status` is `job_registered`,
   `authority_mode` is `parent_verified_grant_child_bound_request`, and
   `child_live_grant_verification` is false. Ack file commits do not match the
   request-only push trigger.
5. The child waits at most 300 seconds for that exact acknowledgement before any
   source/media-key, model setup, or synthesis step. A missing mapping or ack
   stops the child without synthesis. A mismatched actual run, attempt, source
   request, owner hash, or request commit is rejected. Rerun attempts require a
   new observed registration and new acknowledgement; they cannot reuse the
   prior attempt's acknowledgement.
6. While the job is queued/running, the parent continues its existing canonical
   checks, at least every ten minutes and before submission, and renews only its
   own valid lease. On revocation, loss of ownership, changed source, or failed
   live verification, cancel this exact Actions run and record the observed
   provider terminal result. Do not launch another job until the previous one
   is independently confirmed terminal. Parent interruption is not evidence of
   child completion; preserve its pending mapping and registered job.
7. Before the lifecycle `finish`/submission, reconcile the actual Actions
   terminal status and the immutable uploaded checkpoint/candidate hashes. The
   parent rechecks the canonical grant and source, then privately authenticates
   the returned candidate. Local status text alone does not unlock another
   owner or establish completion. This adapter never mutates worker state.

The acknowledgement proves the parent's registration was bound to this child.
It is not a live cancellation channel or replacement for the parent's repeated
canonical checks. If an automation cannot maintain those checks and cancel the
real run, it must not dispatch this mode.

## Source admission and normalization

The adapter decrypts only the existing campaign's pinned input for the requested
lesson using the existing protected source key. It verifies the campaign row,
ciphertext SHA, original input authentication, payload recipe, every contiguous
chunk offset/hash, and reconstructed UTF-8 source SHA. That byte SHA must equal
the current parent request's `expected_script_sha256`.

There is no whitespace repair, newline normalization, old pronunciation overlay,
alternate source, or automatic fallback. Corrected scripts absent from the
existing encrypted bank stop with `current_granted_script_not_in_source_bank`.
An approved source delivery/update must be supplied separately before that
lesson can use this route. Other authorized lessons can continue independently.
This candidate does not claim all 303 current corrected scripts are already in
the bank, and it does not import a local or Library checkpoint automatically.

The frozen normalizer is the exact pinned `tts_normalize.py`. Its actual
outstanding flags stop planning before model setup. The optional request
`normalization_review` carries only the frozen review schema, source/normalizer
hashes, reviewer/provenance fields, and explicit `retain_verbatim` decisions for
exact flag IDs. It does not rewrite a pronunciation or silently waive a flag.

## Runtime flow and resource limits

The new job runs:

`gate -> plan -> prepare/download -> probe -> optional model setup/preflight/render -> checkpoint upload -> complete-only assembly/candidate`

`plan`, `probe`, `render`, and `assemble` use the existing unprivileged offline
network namespace and protected key checks. Key variables are consumed and
removed before any producer subprocess. The gate and transport are keyless;
they use the existing same-repository job token only. The child never fetches
the private parent repository.

The probe authenticates/decrypts checkpoint records before deciding that any
chunk exists. A complete prefix skips model installation, download, and
inference, then assembles and verifies the candidate. An incomplete prefix
loads the frozen model once and continues the same frozen producer. It retains
the actual failed-chunk marker and refuses automatic retry of that failure.

The preflight requires at least 6 GiB of actual available memory, respecting a
finite cgroup memory limit, and verifies all pinned files and package versions
without loading the model. A 4 GiB local automation runtime is not assumed to
fit this model. Hosted-runner memory/capacity and protected-environment access
still require actual remote validation. Existing `setup_runtime.sh` and
`download_models.py` are reused unchanged; the latter also downloads its old
Whisper asset although this mode does not perform ASR. That extra download is
not an additional voice/profile dependency.

The adapter stops at the earlier of 240 minutes from render start or 300 minutes
from the observed launch-gate start. A separate no-committed-progress watchdog
is 20 minutes. Its one-second monitor can stop a chunk in flight through the
frozen supervisor; it does not wait until that chunk ends before enforcing the
overall deadline. The 330-minute job limit leaves a final interval for encrypted
checkpoint upload and, when complete, assembly/candidate transport. Model/setup
steps have their own workflow time limits. A soft deadline produces an explicit
partial checkpoint and no complete-lecture claim.

The supervisor records actual Linux boot ID, PID, process start ticks, PGID,
exec gate, and terminal status. The adapter's child receives SIGTERM if its
adapter parent disappears; the frozen supervisor forwards signals to only its
own process group with bounded SIGKILL fallback. The frozen direct child also
has a parent-death kill signal. Any additional fallback rechecks the recorded
boot/PID/start-tick/PGID identity. No process-name kill is used. Actual start,
exec, and terminal evidence is retained inside encrypted state records.

## Checkpoint durability and authentication

The producer atomically commits native `checkpoint.json` after each chunk. The
adapter observes it approximately once per second and then seals every newly
committed WAV plus the exact native state. **This is polling, not a synchronous
producer hook**: the next chunk may already be running while encryption occurs.
Detection/sealing delay depends on filesystem and bundle size. Final cleanup
captures the last committed prefix after a confirmed supervisor stop.

Each observation updates a local ciphertext ZIP atomically. On a regular render
exit, failure, or cancellation, the workflow's following keyless step uploads
the final local bundle and reads the remote bytes back. **There is no remote
upload while offline synthesis is running.** Runner loss before that upload
can lose the current job's progress, including any chunks after its last local
capture. A previously uploaded run's prefix remains durable. Do not describe
this candidate as remotely durable after every individual chunk.

The namespace and key ID are the existing crypto primitives. The envelope and
release names are new Park-only identities, never renamed FP32 records:

- `park-sojeong-48k-20261130-v1-{course}-checkpoints`
- `park-sojeong-48k-20261130-v1-{course}-candidates`
- `{lesson}-r{run}-a{attempt}.park-checkpoints.zip`
- `{lesson}-r{run}-a{attempt}.park-candidate.zip`

Both releases remain draft. Same-name uploads require identical bytes and are
never clobbered or deleted. Transport snapshots and validates every local file
before any remote mutation. JSON, container inventory, ciphertext hashes, and
exact fixed profile bindings are checked without keys. Checkpoint restore then
authenticates AES-GCM and verifies the encrypted inner binding, contiguous
prefix, every WAV hash/byte count/EOS/sample count, and state consistency. A
conflicting committed chunk, gap, relabelled source, or unresolved recorded
failure is a hold. Different authenticated source bindings are preserved and
are not relabelled as the current source.

Keyless candidate validation is a structure/ciphertext check, not proof of a
Park voice. `open_candidate(path, media_key, native_plan, destination=None)`
privately authenticates the encrypted generation manifest and both actual audio
files, compares every frozen identity field to the current native plan, and
recomputes the actual four-hash source revision. The protected assembly stage
calls this verifier immediately after sealing; the parent must call equivalent
keyed verification on received bytes before treating a delivered candidate as
bound to the current request. An optional destination receives plaintext only
after all checks. It remains private and must never be sent to keyless transport.

Neither authenticated encryption nor EOS/sample checks prove that every word
was pronounced correctly. Existing ASR, listening, timing, editorial, final
render, and production-admission reviews remain necessary. No old audio gets a
new voice tag merely because a request or plan exists.

### Current delivery limitation

The keyed readback above executes inside the protected assembly step. A parent
that has only ciphertext cannot repeat it or recover plaintext merely by reading
the public report. This candidate does not give the parent a production media
key, and does not add a new recipient, service, credential, or export permission.

The existing approved recovery implementations were inspected at the same
production base commit:

- `.github/workflows/owner-video-export.yml` calls
  `lecture-premium/code/owner_video_export.py`. It authenticates fixed FP32
  published index/descriptor/MP3-part objects offline and reseals them for the
  existing RSA owner recipient. It accepts neither a Park candidate ZIP nor its
  new generation manifest. Recipient private-key availability was not inspected.
- `.github/workflows/bora-private-yebijun.yml` references the existing protected
  media key and existing `YEBIJUN_AUDIO_WRITE_TOKEN`. It uses pinned old readers
  (`v4_original_283.py`/`ms034_owner_export.py`) to save authenticated original
  MP3s to the private import branch. Its checkout, source pins, old descriptor
  format, and destination scope do not currently admit this Park candidate.
  No secret value was read and present credential availability was not tested.
- `receiver-public.json` and `receiver-wrapped.json` serve sealed source ingress.
  They do not let a keyless parent decrypt media-key candidate envelopes.

Those are existing paths that could be reviewed for a narrowly bound Park
delivery integration; they are **not a working consumer for this new format**.
The 18-file candidate currently ends at an encrypted draft candidate. Before
production dispatch, an approved recovery path must carry the exact current
request/plan and actual WAV/MP3 identity through its private transfer and
readback, without exporting the production media key. This remains a concrete
integration blocker. Keep actual local audio production and its private
checkpoints progressing independently; do not report all-303 remote operation
as ready because these source files are committed.

## Entrypoints and local validation

The workflow supplies all paths and protected environment variables. The
entrypoints are:

```text
park_sojeong_contract.py gate --output GATE
park_sojeong_runtime.py plan --gate-report GATE --output PUBLIC_PLAN
park_sojeong_runtime.py probe --lesson-id ID --plan PUBLIC_PLAN --resume-dir RESUME --output REPORT --github-output OUTPUT
park_sojeong_runtime.py preflight --output REPORT
park_sojeong_runtime.py render --lesson-id ID --plan PUBLIC_PLAN --resume-dir RESUME --output CIPHER --github-output OUTPUT
park_sojeong_runtime.py assemble --lesson-id ID --plan PUBLIC_PLAN --resume-dir RESUME --new-checkpoint-dir CIPHER --output CANDIDATE
park_sojeong_transport.py prepare --course COURSE
park_sojeong_transport.py download --course COURSE --lesson ID --out RESUME
park_sojeong_transport.py upload --course COURSE --directory CIPHER
park_sojeong_transport.py candidate --course COURSE --lesson ID --directory CANDIDATE
```

The new tests use synthetic inputs and fake transport backends. Cryptographic
roundtrips use fixed synthetic keys; PCM fixtures are generated numerical
samples, with no voice/model synthesis. Tests cover request/ack scope, exact
source bytes, pending normalization, complete/partial/failed coverage,
checkpoint authentication and conflicts, candidate actual-byte binding,
canonical JSON/ZIP containers, and FP32 workflow compatibility. These checks
do not establish hosted-runner performance, real source-bank coverage,
environment approval, remote release access, or voice quality.
