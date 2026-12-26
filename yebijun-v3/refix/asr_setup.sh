#!/usr/bin/env bash
# public speech recognizers for choosing takes (no keys, no lecture data)
set -euo pipefail
python3 -m venv "$RUNNER_TEMP/asrenv"; "$RUNNER_TEMP/asrenv/bin/pip" install -q sherpa-onnx rapidfuzz numpy
mkdir -p "$RUNNER_TEMP/asr"; cd "$RUNNER_TEMP/asr"
for n in sherpa-onnx-zipformer-korean-2024-06-24 sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17; do
  curl -sSfL --retry 5 --retry-delay 5 -o m.tar.bz2 "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$n.tar.bz2"; tar xjf m.tar.bz2; rm m.tar.bz2
done
