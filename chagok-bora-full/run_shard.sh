#!/usr/bin/env bash
set -euo pipefail
chagok_shard="${1:?shard required}"
chagok_tag="${2:?checkpoint tag required}"
chagok_output="$RUNNER_TEMP/chagok-bora-clips"
chagok_stop="$RUNNER_TEMP/chagok-bora-publisher.stop"
python chagok-bora-full/publish_batches.py restore --repo "$GITHUB_REPOSITORY" --tag "$chagok_tag" \
  --corpus chagok-bora-full/corpus.json.gz --directory "$chagok_output" --shard "$chagok_shard" --shards 80
python chagok-bora-full/publish_batches.py watch --repo "$GITHUB_REPOSITORY" --tag "$chagok_tag" \
  --corpus chagok-bora-full/corpus.json.gz --directory "$chagok_output" --shard "$chagok_shard" --shards 80 \
  --batch-size 50 --poll-seconds 10 --stop-file "$chagok_stop" &
chagok_publisher=$!
cleanup() {
  touch "$chagok_stop"
  wait "$chagok_publisher" || true
}
trap cleanup EXIT
export BORA_HOST_NETNS="$(readlink /proc/self/ns/net)"
set +e
timeout --signal=TERM --kill-after=60s 18500s \
  sudo --preserve-env=BORA_HOST_NETNS,GITHUB_REPOSITORY,GITHUB_EVENT_NAME,GITHUB_REF,RUNNER_TEMP,HF_HUB_OFFLINE,TRANSFORMERS_OFFLINE,OMP_NUM_THREADS,MKL_NUM_THREADS,OPENBLAS_NUM_THREADS \
  unshare --net --setgid "$(id -g)" --setuid "$(id -u)" -- "$(command -v python)" \
  chagok-bora-full/render_corpus.py render --corpus chagok-bora-full/corpus.json.gz \
  --model-dir "$RUNNER_TEMP/chagok-bora-model" --output-dir "$chagok_output" \
  --shards 80 --shard "$chagok_shard" --soft-deadline-seconds 18000 --max-attempts 2
chagok_render_status=$?
touch "$chagok_stop"
wait "$chagok_publisher"
chagok_publish_status=$?
set -e
trap - EXIT
if [ "$chagok_publish_status" -ne 0 ]; then
  exit "$chagok_publish_status"
fi
exit "$chagok_render_status"

