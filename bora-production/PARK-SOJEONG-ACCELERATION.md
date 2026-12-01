# 박소정 음성 가속 후보 실행기

`park_sojeong_acceleration.py`는 **실제 추론을 수행하는 선택형 벤치마크 CLI**다. 모델과 화자·한국어 지시·정규화기는 정본을 그대로 사용하며, CPU 정본 producer·고정 recipe·production workflow는 수정하지 않는다. 기본 24개 표본과 native CUDA 배치 1 → 2 → 4, 또는 vLLM/SGLang HTTP 동시 요청 1 → 2 → 4를 비교한다.

이 실행기는 후보 음원과 측정 결과를 만든다. 실제 GPU 성능과 박소정 톤의 동등성은 실행 전에는 확인되지 않았다. `quality_approval=false`, `activation=false`, `production_eligible=false`는 성공한 벤치마크에서도 유지된다. 303강 제작 큐나 기존 음원·영상으로 자동 등록하지 않는다.

## 보존되는 조건과 새로 기록하는 조건

| 항목 | 처리 |
| --- | --- |
| 모델 | `Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice`, revision `0c0e3051f131929182e2c023b9537f8b1c68adfe` |
| 모델 파일 | 정본 profile의 크기와 SHA256를 로드 전에 모두 확인 |
| 화자·언어·지시 | `Sohee`, `Korean`, 정본 `instruct` 원문 유지 |
| Talker 옵션 | `max_new_tokens=900`, sampling 켬, `temperature=0.8`, `top_p=0.9` |
| 잔여 코드 predictor | 로컬 고정 `generation_config.json` 및 qwen-tts 0.1.1 기본값을 해석하여 명시 기록. vLLM `extra_params.subtalker_sampling_params`, SGLang `stage_params.tts_engine`에 전달 |
| seed | native는 호출 직전 `5192`로 초기화. HTTP는 각 요청에 `5192` 전달 |
| 배치 의미 | native 배치 2/4는 하나의 RNG stream을 함께 소비한다. 문단별 seed가 CPU와 같은 파형을 보장한다고 표시하지 않음 |
| 출력 | 24 kHz 모노 FLOAT WAV. 피치·템포·쉼 추가 없음 |
| 실행 근거 | 후보 recipe hash, 표본 hash, runtime/package/source revision, 각 WAV hash, EOS/종료 근거, 측정 시간 기록 |

GPU·커널·런타임·배치 변경은 새 후보 recipe다. `batch1`부터 톤과 법령 용어 발음을 비교한 뒤 큰 배치와 다른 엔진을 평가한다. 동시 요청 수는 서버의 실제 GPU 배치 크기를 의미하지 않으므로 HTTP 보고서는 `client_concurrency`로 기록한다.

## 선택한 엔진만 준비

기존 CPU 환경과 별도의 환경을 사용한다. 스크립트가 패키지를 설치하거나 모델을 다운로드하거나 GPU 자원을 생성하지 않는다. 이미 확보한 **정본 모델의 일반 파일 디렉터리**를 사용한다. 파일 해시 검증은 Hugging Face cache의 개별 symlink를 허용하지 않으므로 검증 가능한 실파일 snapshot이 필요하다.

### Native CUDA

GPU/드라이버에 맞는 공식 CUDA PyTorch wheel을 먼저 선택하고 `requirements-park-native-cuda.txt`의 버전을 사용한다. `qwen-tts=0.1.1`, `transformers=4.57.3`와 실제 Qwen 생성 코드의 source hash를 검사한다. CUDA 또는 BF16 지원이 없으면 CPU로 조용히 대체하지 않고 exit 2로 차단한다.

```bash
python bora-production/park_sojeong_acceleration.py benchmark \
  --engine native-cuda \
  --model-dir /models/park-sojeong-pinned \
  --sizes 1,2,4 \
  --output /private-trials/park-native-cuda-001
```

기본 attention은 SDPA다. FlashAttention 2를 비교하려면 해당 GPU를 지원하는 `flash-attn`을 **이 환경에만** 준비하고 `--attention flash_attention_2`로 새 output 디렉터리에서 별도 실행한다. 지원 GPU와 의존성을 확인한 뒤 실제 attention 구현을 recipe에 기록한다.

### vLLM-Omni 또는 SGLang-Omni

각 서버는 공식 문서의 호환 Torch/CUDA 환경을 따른다. 두 서버를 같은 환경에 함께 설치할 필요가 없다. 검토한 API를 고정하기 위해 아래 selector는 `--no-deps`로 별도 설치하며, 실행기는 설치 메타데이터의 실제 source commit을 확인한다.

| 선택 | optional selector | 고정 source commit |
| --- | --- | --- |
| vLLM | `requirements-park-vllm-omni.txt` | `b8699bf29afe2c61aee0ad2454141fc007b8f06b` |
| SGLang | `requirements-park-sglang-omni.txt` | `7b2818129760a5cb105b2ff5f7ec64220675b0a1` |

SGLang의 Qwen 설치는 공식 cookbook의 `qwen-tts`/`sox` **`--no-deps`** 절차를 따른다. Native의 Transformers 4.57.3 또는 NumPy pin을 서버 환경에 설치하면 다른 의존성을 바꿀 수 있다. selector 파일은 서버 전체 CUDA 의존성을 대신하는 잠금 파일이 아니다.

```bash
python bora-production/park_sojeong_acceleration.py benchmark \
  --engine vllm-omni \
  --engine-executable /envs/vllm/bin/vllm \
  --model-dir /models/park-sojeong-pinned \
  --output /private-trials/park-vllm-001

python bora-production/park_sojeong_acceleration.py benchmark \
  --engine sglang-omni \
  --engine-executable /envs/sglang/bin/sgl-omni \
  --model-dir /models/park-sojeong-pinned \
  --output /private-trials/park-sglang-001
```

서버 실행 파일과 같은 `bin` 디렉터리에 그 환경의 `python`이 있어야 한다. 실행기는 모델 전체를 검증하고, 고유한 revision 포함 model ID와 loopback 주소로 해당 서버 한 개를 시작한다. `/v1/models`에서 그 ID를 확인한 후 실제 `/v1/audio/speech` 요청을 전송한다. 종료와 실패 때는 자신이 만든 프로세스 그룹을 정리한다.

vLLM은 `park-sojeong-vllm-deploy.yaml`의 full-utterance, BF16, 최대 동시 요청 4 설정을 사용한다. streaming 첫 응답 지연과 전체 파일 처리량을 혼동하지 않도록 `async_chunk=false`다. 메모리 예산은 실제 GPU에서 확인해야 하며, OOM을 자동으로 다른 모델이나 정밀도로 우회하지 않는다.

## 이미 운영 중인 endpoint

원격 서버에는 신뢰할 수 있는 배포 운영자가 생성한 identity 문서가 필요하다. 공식 `/v1/models`만으로는 모델 revision이나 파일 hash를 알 수 없으므로 model 이름만 보고 정본이라고 추정하지 않는다.

endpoint가 `/.well-known/park-sojeong-model.json`에서 `park-sojeong-serving-identity/v1` JSON을 제공하도록 운영자가 구성한다. 이 JSON은 `server-identity.json`과 같은 구조로 `engine`, `profile_sha256`, `model_repository`, `model_revision`, `model_files`, `served_model_id`, `resolved_sampling`, `packages`를 포함한다. raw JSON SHA256는 신뢰한 운영 기록을 통해 사전에 확보한다. 요청 시 같은 endpoint에서 받은 hash를 그 자리에서 신뢰값으로 채택하지 않는다.

```bash
python bora-production/park_sojeong_acceleration.py benchmark \
  --engine vllm-omni \
  --endpoint https://approved-gpu.example \
  --allow-origin https://approved-gpu.example \
  --identity-sha256 TRUSTED_64_HEX_DOCUMENT_SHA256 \
  --api-key-env PARK_TTS_ENDPOINT_KEY \
  --output /private-trials/park-remote-001
```

예시 도메인은 실제 서비스가 아니다. 공개 endpoint를 자동 생성하지 않는다. 명시한 HTTPS origin 외 원격 연결, URL 자격증명, redirect, proxy 상속, 다른 경로는 차단한다. 로컬 테스트와 SSH 터널은 literal `127.0.0.1`/`::1` 주소를 쓸 수 있다. 원격 identity는 고정한 운영자 attestation이며, 클라이언트가 원격 메모리 속 모델 바이트를 독립적으로 읽어 검증한 것이라고 주장하지 않는다.

기존 endpoint를 쓰는 client는 Python 표준 라이브러리만 필요하다. `requirements-park-http-client.txt`는 설명용 빈 requirements다. API key의 값은 명령행·로그·보고서에 쓰지 않는다.

## 실제 강의 표본 20–30개

기본 fixture 24개는 직접 작성한 공개 비교 문장이다. 짧은 문장, 숫자와 조항, 부정과 예외, 법령 용어, 괄호와 목록, 긴 문장을 포함한다. 실제 강의 원문을 대신하지 않는다.

실제 평가에는 정상 검증된 full canonical plan에서 표본을 추출한다. plan의 원문·정규화·hash를 frozen producer로 재구성하고 미검토 normalization flag가 없음을 확인한다. 원문과 발음용 문장을 보존하여 입력 순서에서 균등하게 24개를 뽑는다.

```bash
python bora-production/park_sojeong_acceleration.py prepare-corpus \
  --plan /private-plans/DR-025.full-plan.json \
  --plan /private-plans/MS-157.full-plan.json \
  --count 24 \
  --output /private-trials/park-corpus-24.json

python bora-production/park_sojeong_acceleration.py benchmark \
  --engine native-cuda \
  --model-dir /models/park-sojeong-pinned \
  --corpus /private-trials/park-corpus-24.json \
  --output /private-trials/park-canonical-cuda-001
```

원문을 포함한 corpus와 private engine log는 공개 artifact로 올리지 않는다. 출력은 repository와 모델 디렉터리 밖에만 만들고 파일 mode는 600, 디렉터리는 700이다. production source/media key가 환경에 남아 있으면 실행을 차단한다.

## 실패를 성공으로 승격하지 않는 검증

- Native: 실제 talker EOS 2150, cap 900보다 이른 자연 종료, 관찰한 PAD 값만 있는 suffix, decoder frame 수, frame당 1,920 samples를 모두 확인한다.
- vLLM: non-streaming 응답의 **`X-Audio-Truncated: false`가 명시되어야** 한다. missing/true/conflicting finish reason은 실패다.
- SGLang: **`X-Finish-Reason: stop`**만 허용한다. length/unknown/missing은 실패다.
- 모든 엔진: 24 kHz mono WAV, 완전한 RIFF 길이, 유한 PCM, 무음·클리핑·cap에 해당하는 길이 초과·codec frame 불일치를 거부한다.
- HTTP status 200, WAV 존재, 자연 EOS는 어휘 완전성과 톤 승인을 뜻하지 않는다. 생성된 법령 용어·숫자·부정/예외는 원문 대조 및 청취로 별도 확인한다.

실패한 요청은 seed를 바꾸어 자동 재생성하지 않는다. 완료된 그룹은 매번 원자적으로 기록하지만, 실패한 trial을 production checkpoint로 재사용하지 않는다. 재실행은 원인을 해결하고 새 output 디렉터리에서 한다.

각 mode의 warmup은 측정에서 분리한다. `generation_rtf`, 검증·저장까지 포함한 `end_to_end_rtf`, p95 요청 시간, 출력 음성 길이, native CUDA 최대 allocated/reserved memory를 남긴다. 고정된 mode 실행 순서와 RNG 차이가 비교에 영향을 줄 수 있으므로 실제 CPU 기준 음원 및 같은 corpus의 반복 측정과 함께 해석한다. 프로세스 전체 hard timeout은 기존 supervisor 또는 운영 환경의 job timeout으로 별도 적용한다. Python signal timeout만으로 GPU kernel hang을 완전히 중단할 수 있다고 주장하지 않는다.

## 확인한 공식 구현

접근일: 2026-12-01. upstream 변경은 새로운 후보 recipe 및 API contract 확인 후 반영한다.

- [Qwen 공식 CustomVoice 구현](https://github.com/QwenLM/Qwen3-TTS/blob/022e286b98fbec7e1e916cb940cdf532cd9f488e/qwen_tts/inference/qwen3_tts_model.py)
- [vLLM-Omni Qwen recipe](https://github.com/vllm-project/vllm-omni/blob/b8699bf29afe2c61aee0ad2454141fc007b8f06b/recipes/Qwen/Qwen3-TTS.md)
- [vLLM speech API: sampling과 truncated audio](https://github.com/vllm-project/vllm-omni/blob/b8699bf29afe2c61aee0ad2454141fc007b8f06b/docs/serving/speech_api.md)
- [SGLang Qwen cookbook와 의존성](https://github.com/sgl-project/sglang-omni/blob/7b2818129760a5cb105b2ff5f7ec64220675b0a1/docs/cookbook/qwen3_tts.md)
- [SGLang finish reason](https://github.com/sgl-project/sglang-omni/blob/7b2818129760a5cb105b2ff5f7ec64220675b0a1/docs/cookbook/qwen3_tts/reference.md)
- [SGLang generation field와 stage parameter 우선순위](https://github.com/sgl-project/sglang-omni/blob/7b2818129760a5cb105b2ff5f7ec64220675b0a1/sglang_omni/models/qwen3_tts/request_builders.py)
- [PyTorch 재현성 설명](https://docs.pytorch.org/docs/stable/notes/randomness.html)

## 로컬 검증

```bash
cd bora-production
python -m unittest -v test_park_sojeong_acceleration.py
```

테스트는 synthetic PCM과 실제 loopback HTTP 서버로 요청 매핑·동시성·모델 identity·truncation·redirect·불완전 WAV·source binding·부분 실패 보고서를 확인한다. end-to-end CLI 테스트는 24개 요청과 warmup을 실제 HTTP로 보내고 candidate WAV 및 manifest를 생성한다. 이는 GPU 추론·한국어 발음·음색의 실측 결과가 아니다.
