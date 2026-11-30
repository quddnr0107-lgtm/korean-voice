"""Create one fixed public-law sample with the unstyled Sohee preset."""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import signal
import subprocess
import time


MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
REVISION = "0c0e3051f131929182e2c023b9537f8b1c68adfe"
SEED = 5192
TOKEN_CAP = 1100
OUTPUT_STEM = "sohee-tonghap-article1"
SOURCE_TEXT = (
    "이 법은 적의 침투·도발이나 그 위협에 대응하기 위하여 국가 총력전의 개념을 "
    "바탕으로 국가방위요소를 통합·운용하기 위한 통합방위 대책을 수립·시행하기 "
    "위하여 필요한 사항을 규정함을 목적으로 한다."
)
SPOKEN_TEXT = "통합방위법 제일조, 목적. " + SOURCE_TEXT.replace("·", ", ")
EXPECTED_REQUEST = {
    "schema": "sohee-public-article-preview/v1",
    "article": "통합방위법 제1조(목적)",
    "source_url": "https://www.law.go.kr/LSW/lsInfoP.do?lsId=000920",
    "source_text": SOURCE_TEXT,
    "spoken_text": SPOKEN_TEXT,
}
MODEL_FILES = {
    "model.safetensors": 3833402552,
    "speech_tokenizer/model.safetensors": 682293092,
    "config.json": None,
    "generation_config.json": None,
    "tokenizer_config.json": None,
    "preprocessor_config.json": None,
    "vocab.json": None,
    "merges.txt": None,
    "speech_tokenizer/config.json": None,
    "speech_tokenizer/configuration.json": None,
    "speech_tokenizer/preprocessor_config.json": None,
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate(request_path: Path) -> dict:
    request = json.loads(request_path.read_text(encoding="utf-8"))
    if request != EXPECTED_REQUEST:
        raise ValueError("Only the fixed public Article 1 preview is supported")
    return request


def download(model_dir: Path) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(
        repo_id=MODEL,
        revision=REVISION,
        local_dir=model_dir,
        allow_patterns=list(MODEL_FILES),
        token=False,
        max_workers=4,
    )
    for name, expected_bytes in MODEL_FILES.items():
        path = model_dir / name
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"Missing model file: {name}")
        if expected_bytes is not None and path.stat().st_size != expected_bytes:
            raise ValueError(f"Unexpected model file size: {name}")
    config = json.loads((model_dir / "config.json").read_text())
    if config.get("tts_model_type") != "custom_voice" or config.get("tts_model_size") != "1b7":
        raise ValueError("The downloaded model is not the expected CustomVoice 1.7B model")
    print("SOHEE_MODEL_READY", flush=True)


def render(model_dir: Path, output_dir: Path, request: dict) -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import numpy as np
    import soundfile as sf
    import torch
    from qwen_tts import Qwen3TTSModel

    output_dir.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    load_started = time.perf_counter()
    model = Qwen3TTSModel.from_pretrained(
        str(model_dir), device_map="cpu", dtype=torch.float32,
        attn_implementation="sdpa", low_cpu_mem_usage=True, local_files_only=True,
    )
    if any(p.dtype != torch.float32 or p.device.type != "cpu"
           for p in model.model.parameters() if p.is_floating_point()):
        raise ValueError("Model must use CPU float32")
    model_load_seconds = time.perf_counter() - load_started
    print("SOHEE_RENDER_STARTED", flush=True)

    observed = {}
    talker = model.model.talker
    original_generate = talker.generate
    eos_id = int(model.model.config.talker_config.codec_eos_token_id)

    def observe(*args, **kwargs):
        generation = original_generate(*args, **kwargs)
        tokens = generation.sequences[0].tolist()
        observed.update(
            sequence_tokens=len(tokens),
            natural_eos=bool(tokens and tokens[-1] == eos_id and len(tokens) < TOKEN_CAP),
            eos_id=eos_id,
        )
        return generation

    def deadline(*unused):
        raise TimeoutError("Public article synthesis exceeded 720 seconds")

    talker.generate = observe
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(720)
    started = time.perf_counter()
    try:
        with torch.inference_mode():
            torch.manual_seed(SEED)
            waves, rate = model.generate_custom_voice(
                text=request["spoken_text"], language="Korean", speaker="Sohee",
                max_new_tokens=TOKEN_CAP,
            )
    finally:
        signal.alarm(0)
        talker.generate = original_generate
    synthesis_seconds = time.perf_counter() - started
    if len(waves) != 1 or rate != 24000 or observed.get("natural_eos") is not True:
        raise ValueError("Incomplete synthesis or unexpected output format")
    wave = np.asarray(waves[0], dtype=np.float32)
    if wave.ndim != 1 or not np.isfinite(wave).all():
        raise ValueError("Invalid audio samples")
    duration = len(wave) / rate
    peak = float(np.max(np.abs(wave)))
    rms = float(np.sqrt(np.mean(wave.astype(np.float64) ** 2)))
    if not (5.0 < duration < 80.0 and 1e-5 < rms and peak <= 1.0):
        raise ValueError("Audio duration or signal check failed")

    wav_path = output_dir / f"{OUTPUT_STEM}.wav"
    mp3_path = output_dir / f"{OUTPUT_STEM}.mp3"
    sf.write(wav_path, wave, rate, subtype="PCM_16")
    subprocess.run([
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(wav_path),
        "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "48k",
        "-ar", "24000", "-ac", "1", str(mp3_path),
    ], check=True, timeout=60)
    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
        "stream=codec_name,sample_rate,channels,bit_rate:format=duration,size",
        "-of", "json", str(mp3_path),
    ], text=True, timeout=30))
    stream = probe["streams"][0]
    if (stream.get("codec_name") != "mp3" or stream.get("sample_rate") != "24000"
            or stream.get("channels") != 1 or stream.get("bit_rate") != "48000"):
        raise ValueError("MP3 format validation failed")
    subprocess.run([
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
        "-i", str(mp3_path), "-f", "null", "-",
    ], check=True, timeout=60)
    receipt = dict(
        request, model=MODEL, model_revision=REVISION,
        speaker="Sohee", language="Korean", style="plain_defaults", instruct=None,
        seed=SEED, max_new_tokens=TOKEN_CAP, device="cpu", dtype="float32",
        attention="sdpa", threads=4, interop_threads=1,
        sample_rate=rate, channels=1, mp3_bitrate=48000,
        seconds=duration, peak=peak, rms=rms, eos=observed,
        model_load_seconds=model_load_seconds, synthesis_seconds=synthesis_seconds,
        wav_sha256=sha256(wav_path), mp3_sha256=sha256(mp3_path),
        mp3_bytes=mp3_path.stat().st_size, decode_verified=True,
        asr_performed=False, human_listening_verified=False,
        production_audio_replaced=False,
        packages={name: importlib.metadata.version(name) for name in
                  ("qwen-tts", "torch", "transformers", "soundfile", "numpy", "huggingface-hub")},
        ffprobe=probe,
    )
    (output_dir / "generation-report.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "article.txt").write_text(
        request["article"] + "\n\n" + request["source_text"] + "\n", encoding="utf-8"
    )
    # This log transport contains only the fixed public-law audio above, never model files or credentials.
    encoded = base64.b64encode(mp3_path.read_bytes()).decode("ascii")
    parts = [encoded[i:i + 8192] for i in range(0, len(encoded), 8192)]
    print("SOHEE_AUDIO_META " + json.dumps({
        "filename": mp3_path.name, "bytes": receipt["mp3_bytes"],
        "sha256": receipt["mp3_sha256"], "seconds": duration, "parts": len(parts),
    }), flush=True)
    for index, part in enumerate(parts):
        print(f"SOHEE_AUDIO_PART {index} {part}", flush=True)
    print("SOHEE_AUDIO_END", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("validate", "download", "render"))
    parser.add_argument("--request", type=Path, default=Path("sohee-preview/request.json"))
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    request = validate(args.request)
    if args.mode == "validate":
        print("SOHEE_PUBLIC_REQUEST_VALID", flush=True)
    elif args.mode == "download":
        if args.model_dir is None:
            parser.error("--model-dir is required")
        download(args.model_dir)
    else:
        if args.model_dir is None or args.output_dir is None:
            parser.error("--model-dir and --output-dir are required")
        render(args.model_dir, args.output_dir, request)


if __name__ == "__main__":
    main()
