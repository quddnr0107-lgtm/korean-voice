"""Render the owner's two public Chagok sample lines with the existing Bora voice."""
from __future__ import annotations
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bora-production"))
from no_asr_preview import download, TTS_PACKAGES
from fp32_renderer import (
    MODEL_REPOSITORY, MODEL_REVISION, MODEL_REQUIRED, SAMPLING, STYLES,
    eos_observation, file_hash, quiet_native, require_guard, signal_stats, verify_assets
)

SAMPLES = [
    {"id": "chagok-bora-english", "language": "English",
     "text": "Mom, can I have some cold water, please, before we leave for soccer practice?"},
    {"id": "chagok-bora-japanese", "language": "Japanese",
     "text": "お母さん、サッカーの練習に出かける前に、冷たいお水を少しもらえる？"}
]
KOREAN = "엄마, 축구 연습하러 가기 전에 찬물 좀 주시겠어요?"
SEED = 5192
MAX_NEW_TOKENS = 1100

def render(model_dir, output_dir):
    require_guard()
    assert os.environ.get("GITHUB_REPOSITORY") == "quddnr0107-lgtm/korean-voice"
    assert os.environ.get("GITHUB_REF") == "refs/heads/chagok-bora-en-ja-sample-20261129"
    assert os.environ.get("GITHUB_EVENT_NAME") == "push"
    assets = verify_assets(model_dir, MODEL_REQUIRED, MODEL_REVISION)
    assert {k: importlib.metadata.version(k) for k in TTS_PACKAGES} == TTS_PACKAGES
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    with quiet_native():
        import numpy as np
        import torch
        import soundfile as sf
        from qwen_tts import Qwen3TTSModel
        torch.set_num_threads(4)
        torch.set_num_interop_threads(1)
        model = Qwen3TTSModel.from_pretrained(str(model_dir), device_map="cpu",
            dtype=torch.float32, attn_implementation="sdpa",
            low_cpu_mem_usage=True, local_files_only=True)
    assert {p.dtype for p in model.model.parameters() if p.is_floating_point()} == {torch.float32}
    assert {p.device.type for p in model.model.parameters()} == {"cpu"}
    result = {
        "schema": "chagok-bora-language-sample/v1",
        "model": MODEL_REPOSITORY, "model_revision": MODEL_REVISION,
        "speaker": "Sohee", "site_voice_name": "김보라", "device": "cpu",
        "dtype": "float32", "seed": SEED, "sampling": dict(SAMPLING, max_new_tokens=MAX_NEW_TOKENS),
        "style_basis": "Existing Bora explain style, changing only the requested spoken language.",
        "source": "Current chagok-english-private Worker dayPage, day 1, level 12",
        "korean_meaning": KOREAN,
        "production_audio_replaced": False, "pitch_shift": 0, "tempo_factor": 1,
        "model_asset_hashes": assets, "samples": []
    }
    for item in SAMPLES:
        language = item["language"]
        style = STYLES["explain"].replace("Speak Korean to one learner.", "Speak " + language + " to one learner.", 1)
        assert not style.startswith("Speak Korean")
        observed = {}
        talker = model.model.talker
        original = talker.generate
        eos_id = int(model.model.config.talker_config.codec_eos_token_id)
        def observe(*args, **kwargs):
            generation = original(*args, **kwargs)
            observed.update(eos_observation(generation.sequences[0].tolist(), eos_id, MAX_NEW_TOKENS))
            return generation
        talker.generate = observe
        begin = time.perf_counter()
        def deadline(*args):
            raise TimeoutError("sample_generation_deadline")
        signal.signal(signal.SIGALRM, deadline)
        signal.alarm(480)
        try:
            with quiet_native(), torch.inference_mode():
                torch.manual_seed(SEED)
                waves, rate = model.generate_custom_voice(
                    text=item["text"], language=language, speaker="Sohee",
                    instruct=style, **SAMPLING, max_new_tokens=MAX_NEW_TOKENS)
        finally:
            signal.alarm(0)
            talker.generate = original
        assert len(waves) == 1 and rate == 24000 and observed.get("natural_eos") is True
        wave = np.asarray(waves[0], dtype=np.float32)
        stats = signal_stats(wave, rate)
        assert stats["blocked"] is False and 1.0 < stats["seconds"] < 30.0, stats
        wav = out / (item["id"] + ".wav")
        mp3 = out / (item["id"] + ".mp3")
        sf.write(str(wav), wave, rate, subtype="PCM_16")
        subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-i", str(wav), "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "128k",
            "-ar", "24000", "-ac", "1", str(mp3)], check=True, timeout=60)
        subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-i", str(mp3), "-f", "null", "-"], check=True, timeout=60)
        receipt = dict(item, original_style=style, seed=SEED, signal=stats, eos=observed,
            synthesis_and_encode_seconds=time.perf_counter()-begin,
            wav_sha256=file_hash(wav), mp3_sha256=file_hash(mp3),
            mp3_bytes=mp3.stat().st_size, asr_performed=False)
        result["samples"].append(receipt)
        (out / "generation-report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")
        print(json.dumps({"status":"audio_ready","id":item["id"],"seconds":stats["seconds"],
                          "natural_eos":observed["natural_eos"]}, ensure_ascii=False), flush=True)
    result["total_render_seconds"] = time.perf_counter()-started
    (out / "generation-report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")
    (out / "sentences.txt").write_text(
        "차곡차곡 1일차 · 12단계 · 김보라 음성 샘플\n\n"+
        "영어: "+SAMPLES[0]["text"]+"\n일본어: "+SAMPLES[1]["text"]+"\n뜻: "+KOREAN+"\n",
        encoding="utf-8")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["download", "render"])
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--output-dir")
    args = parser.parse_args()
    if args.mode == "download":
        download(args.model_dir)
    else:
        assert args.output_dir
        render(args.model_dir, args.output_dir)
