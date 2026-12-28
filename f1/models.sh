#!/usr/bin/env bash
# Public models only. usage: models.sh [supertonic] [asr]
set -euo pipefail
cd "$RUNNER_TEMP"
get() { curl -sSfL --retry 6 --retry-all-errors --retry-delay 5 -o "$1" "$2"; }
for what in "$@"; do case $what in
supertonic)
  mkdir -p supertonic3/{onnx,voice_styles,py}; B=https://huggingface.co/Supertone/supertonic-3/resolve/main
  for f in config.json onnx/{duration_predictor,text_encoder,vector_estimator,vocoder}.onnx onnx/tts.json onnx/unicode_indexer.json; do get supertonic3/$f "$B/$f"; done
  for s in F1 F2 F3 F4 F5 M1 M2 M3 M4 M5; do get supertonic3/voice_styles/$s.json "$B/voice_styles/$s.json"; done
  for f in helper.py example_onnx.py; do get supertonic3/py/$f "https://raw.githubusercontent.com/supertone-inc/supertonic/main/py/$f"; done;;
asr)
  mkdir -p asr; B=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models
  for n in sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17:sv sherpa-onnx-whisper-turbo:wh; do get m.tar.bz2 "$B/${n%%:*}.tar.bz2"; tar xjf m.tar.bz2; mv "${n%%:*}" "asr/${n##*:}"; rm m.tar.bz2; done;;
esac; done
