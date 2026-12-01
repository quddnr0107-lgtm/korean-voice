# Park Sojeong mode in the existing Bora workflow

This implementation is for `quddnr0107-lgtm/korean-voice`, production branch
`integrated-lectures-premium-20261028`. The first prepared adapter was committed
at `dae68c614e9697b48fdde4d495c2ead14fa6bc4a`; the existing CPU-wait test harness
was corrected at `4113960f67410538dc98aad5881861c98f234755`. Its synthetic CI
run `46360741445` passed 594 tests, with one skip. Those are historical
preparation results, not evidence of a later producer or private-delivery run.
The bounded-checkpoint extension is prepared against
`c2ecd07feb6e1a3b5146b4bd03b58dff73dad198` and tested with synthetic fixtures;
preparing or testing that extension does not dispatch a protected job.
No secret, permission, protected environment, source bank, or FP32 namespace is
added or changed. The existing five FP32 jobs are preserved, apart from selecting
the eager branch before its preflight.

## Scope and fixed voice

The new explicit `park_sojeong` request selects one protected job for one lesson.
The existing trigger remains a push changing `bora-production/request.json`.
The existing concurrency group, `admin-law-premium-production` environment, and
offline namespace/key checks remain in force. `queue: max` retains up to 100
pending runs in that same group, with `cancel-in-progress: false`; it does not
increase the one-running-workflow limit or any parent worker/render allowance.
This prevents a newer pending request from replacing the previous pending
request under the default single-pending policy. The parent must still observe
every real queued/run identity and maintain its existing lease checks.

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

`gate -> plan -> prepare/download -> probe -> optional model setup/preflight -> bounded offline render/keyless upload units -> final offline probe -> complete-only assembly/candidate`

`plan`, `probe`, `render`, and `assemble` use the existing unprivileged offline
network namespace and protected key checks. Key variables are consumed and
removed before any producer subprocess. The gate and transport are keyless;
they use the existing same-repository job token only. The child never fetches
the private parent repository.

The probe authenticates/decrypts checkpoint records before deciding that any
chunk exists. A complete prefix skips model installation, download, and
inference, then assembles and verifies the candidate. An incomplete prefix uses
the frozen producer's existing `--limit-chunks 4` option. Each sequential unit
restores and authenticates the committed prefix, loads the same pinned model,
and generates at most four missing chunks. Reloading the model between units
has an overhead; it makes encrypted progress remotely recoverable between
units without giving the offline producer network access or a job token.
The actual failed-chunk marker remains authoritative and is never retried
automatically. A final offline probe authenticates the remotely verified
prefix before complete-only assembly.

The 32 bounded composite calls run sequentially inside the same protected job,
with the same actual run/attempt and parent binding. They create no jobs,
leases, worker slots or new source/voice identities. The maximum is 128 newly
generated chunks per job, subject to the earlier time deadline. If a prefix
remains incomplete, it is preserved without a candidate; any later run still
requires the existing parent launch/registration protocol.

The preflight requires at least 6 GiB of actual available memory, respecting a
finite cgroup memory limit, and verifies all pinned files and package versions
without loading the model. A 4 GiB local automation runtime is not assumed to
fit this model. Hosted-runner memory/capacity and protected-environment access
still require actual remote validation. Existing `setup_runtime.sh` and
`download_models.py` are reused unchanged; the latter also downloads its old
Whisper asset although this mode does not perform ASR. That extra download is
not an additional voice/profile dependency.

The adapter stops at the earlier of 240 minutes from the first bounded render
start or 300 minutes from the observed launch-gate start. An immutable local
session clock binds that first start to the actual run, attempt, request,
owner and launch acknowledgement; subsequent units cannot reset it. Time
spent uploading or reloading between units counts against this same deadline.
A unit also stops after 15 minutes once it has committed new progress; a
separate no-committed-progress watchdog is 20 minutes. Its one-second monitor
can stop a chunk in flight through the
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

Each observation updates a local ciphertext ZIP atomically. After the owned
producer stops, the adapter freezes the exact ZIP bytes under a name containing
their SHA-256. Multiple units in the same real run/attempt therefore have
distinct immutable names without inventing run attempts. On a regular unit
exit, failure, or cancellation, the following keyless step uploads the bundle
and reads the remote bytes back. Only after every remote byte matches does it
commit the verified ciphertext into the local resume directory and clear those
unchanged outbox files. A failed upload/readback blocks the next unit and leaves
the outbox available for an identical retry. Existing remote assets are never
overwritten or deleted.

**There is no remote upload while an offline unit is running.** Runner loss
before its upload can lose the current unit's progress, at most four newly
committed chunks; prior remotely verified units remain recoverable. The
15-minute interval returns a new committed prefix when available, while the
20-minute no-progress watchdog still fails a stalled producer. This is bounded
unit durability, not synchronous remote durability after each individual
chunk. Incomplete and failed states retain their original review requirements.

The namespace and key ID are the existing crypto primitives. The envelope and
release names are new Park-only identities, never renamed FP32 records:

- `park-sojeong-48k-20261130-v1-{course}-checkpoints`
- `park-sojeong-48k-20261130-v1-{course}-candidates`
- `{lesson}-r{run}-a{attempt}-s{zip_sha256}.park-checkpoints.zip`
- `{lesson}-r{run}-a{attempt}.park-checkpoints.zip` (existing legacy checkpoints remain readable)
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
Park voice. Candidate bundle and final-envelope schemas are now explicitly v2;
native chunk checkpoints remain v1. The media-key metadata envelope contains
the exact native plan, generation manifest, and actual producer identity. The
plan's original source text stays encrypted. `open_candidate` revalidates that
text and plan using the frozen producer, checks every identity field and both
actual audio hashes, and recomputes the four-hash source revision. Protected
assembly immediately reads its candidate back through this verifier.

The same verifier supports `plan=None` only with independently supplied expected
lesson, script SHA, WAV/MP3 SHA, actual revision, original producer identity,
and normalization review. It compares those fields with the authenticated plan
and manifest before atomically exposing any plaintext. This is used by the
protected private-delivery mode below, so the parent need not obtain a production
media key. Plaintext must never go to the ciphertext-only release transport.

Neither authenticated encryption nor EOS/sample checks prove that every word
was pronounced correctly. Existing ASR, listening, timing, editorial, final
render, and production-admission reviews remain necessary. No old audio gets a
new voice tag merely because a request or plan exists.

### Protected private delivery: implemented, production unexecuted

The explicit Park mode of the existing `.github/workflows/bora-private-yebijun.yml`
now provides a narrowly scoped consumer using only its existing protected media
key and `YEBIJUN_AUDIO_WRITE_TOKEN`. It verifies the original producer's actual
successful terminal run and pinned request, fetches the exact draft candidate,
performs the keyed native-plan/audio verification offline, and writes four
immutable files to a new Park-only directory on the existing private audio
import branch. It never changes the old FP32 readers or audio paths.

The parent registers and acknowledges this actual delivery run under its current
valid grant, independently of the earlier producer's ownership. It receives a
metadata receipt only after the private commit and actual bytes are read back.
LFS readback uses a fresh empty object store rather than the upload cache.
See `PARK-SOJEONG-PRIVATE-DELIVERY.md` for the exact request, registration,
acknowledgement, cancellation, and parent readback procedure.

This closes the missing consumer **in code**. Actual protected environment/key
availability, encrypted-source equality, hosted production capacity, private
token scope, and successful real delivery remain unvalidated until separately
authorized runs. No new recipient, key export, secret, service, permission or
workflow is added. The preparation commit starts neither publisher job. Existing
owner RSA export and source-ingress receiver files are unchanged and are not
reinterpreted as Park consumers.

## Entrypoints and local validation

The workflow supplies all paths and protected environment variables. The
entrypoints are:

```text
park_sojeong_contract.py gate --output GATE
park_sojeong_runtime.py plan --gate-report GATE --output PUBLIC_PLAN
park_sojeong_runtime.py probe --lesson-id ID --plan PUBLIC_PLAN --resume-dir RESUME --output REPORT --github-output OUTPUT
park_sojeong_runtime.py preflight --output REPORT
park_sojeong_runtime.py render --lesson-id ID --plan PUBLIC_PLAN --resume-dir RESUME --output CIPHER --github-output OUTPUT --limit-chunks 4 --session SESSION
park_sojeong_runtime.py assemble --lesson-id ID --plan PUBLIC_PLAN --resume-dir RESUME --new-checkpoint-dir CIPHER --output CANDIDATE
park_sojeong_transport.py prepare --course COURSE
park_sojeong_transport.py download --course COURSE --lesson ID --out RESUME
park_sojeong_transport.py upload --course COURSE --lesson ID --directory CIPHER --resume-out RESUME
park_sojeong_transport.py candidate --course COURSE --lesson ID --directory CANDIDATE
```

The new tests use synthetic inputs and fake transport backends. Cryptographic
roundtrips use fixed synthetic keys; PCM fixtures are generated numerical
samples, with no voice/model synthesis. Tests cover request/ack scope, exact
source bytes, pending normalization, complete/partial/failed coverage,
checkpoint authentication and conflicts, candidate actual-byte binding,
canonical JSON/ZIP containers, and FP32 workflow compatibility. The bounded
chain test executes three fake producer units using real AES and tiny numerical
PCM, deletes every local encrypted prefix between units, downloads it from the
fake remote backend, and proves committed chunks are not generated again.
It also exercises loss before upload, corrupted remote readback, identical
retry, immutable names, clock exhaustion and cross-owner/run refusal. These checks
do not establish hosted-runner performance, real source-bank coverage,
environment approval, remote release access, or voice quality.
