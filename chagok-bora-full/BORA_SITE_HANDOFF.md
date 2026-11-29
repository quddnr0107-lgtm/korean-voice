# 김보라 음원 사이트 연결 인계

이 패치는 기존 사이트의 오늘 문장 화면을 유지하면서 기기 TTS를 완성된 김보라 MP3로 교체한다. **현재 준비물은 배포 전 코드이며, 이 문서의 작성만으로 사이트나 Cloudflare 설정을 변경하지 않는다.**

## 공개 저장소에 포함할 파일

- `site_bora_patch.py`: 원본 해시·원고·완료 큐 검증 및 별도 Worker 후보 생성
- `bora_audio_worker.mjs`: 일별 음원/큐 endpoint와 ZIP Range 검증·캐시
- `bora_day_adapter.js`: 기존 화면의 발화 재생 어댑터
- `site_bora_test.mjs`: 원본 Worker 없이 실행되는 독립 fixture 검사
- `BORA_SITE_HANDOFF.md`: 이 인계 문서

원본 Worker, 생성된 전체 Worker 후보, 계정 설정·인증 자료는 공개 커밋에 포함하지 않는다. 패치는 원본의 키나 기존 서비스 주소를 새 공개 코드에 복사하지 않는다.

## 완료 뒤 실행할 순서

1. 전체 렌더링과 최종 조립의 성공을 확인한다. 대상 릴리스는 `chagok-bora-365-48k-v1-20261129`이며, 공개된 완성 자산은 언어별 ZIP 3개, 외부 큐 JSON 3개, summary 1개다. summary의 `complete`, 1,095개 일일 음원, 원고/코퍼스 해시, 실제 제작 `source_commit`을 생산 기록과 대조한다.
2. `chagok-bora-release-summary.json`과 **릴리스에 별도로 게시된** `chagok-bora-{en,ja,ko}-cues.json`을 비공개 작업 디렉터리에 받는다. ZIP 내부의 원본 큐에는 ZIP offset이 없으므로 사용하지 않는다. 릴리스 자산 SHA/크기를 확인한다.
3. 현재 배포된 Worker 원본을 별도로 보관한다. 아래 production 명령을 실행한다. 원본을 덮어쓰지 않으며, 이미 존재하는 출력 경로도 거부한다.

```sh
node --test site_bora_test.mjs
python site_bora_patch.py \
  --worker-input /private/current-worker.mjs \
  --sentences sentences.json.gz \
  --release-summary /private/final/chagok-bora-release-summary.json \
  --cue-dir /private/final \
  --output /private/bora-production-candidate.mjs
```

성공 JSON의 `mode`가 `production`인지 확인한다. `inline_index_bytes`는 1,000,000 미만이어야 한다. 원본 SHA가 달라지면 배포 중 사이트가 바뀐 것이므로 새 원본의 변경분과 원고를 검토한다. 검사를 통과시키기 위해 해시만 바꾸지 않는다.

4. 후보의 실제 `export default.fetch()`를 통해 새 `/audio/bora/<version>/en/day-001.json` 경로가 200인지, `/`와 `/ja`가 기존 화면을 반환하는지 확인한다. 실제 원본을 사용한 로컬 fixture 검사는 이미 이 경로를 통과했다. 최종 후보로도 확인한다.
5. 최종 음원으로 아래 실제 미디어 검증을 수행한다. Node fixture 검사는 브라우저의 MP3 해독이나 iOS 재생 권한을 증명하지 않는다.
6. 검증을 마친 후보만 기존 Worker에 반영한다. **기존 D1 바인딩 및 다른 바인딩·설정은 보존**하고 스크립트 교체 범위로 처리한다. 원본은 롤백용으로 남긴다. 배포 직후 기존 오늘 화면·일본어 화면·주문 경로 설정과 새 음원 경로를 확인한다.

## 실제 최종 음원으로 남은 검사

새 endpoint는 다음 두 패턴이다.

```text
GET/HEAD /audio/bora/chagok-bora-365-48k-v1-20261129/<en|ja|ko>/day-001.mp3
GET/HEAD /audio/bora/chagok-bora-365-48k-v1-20261129/<en|ja|ko>/day-001.json
```

- 세 언어의 첫날/마지막 날과 가장 긴 날의 MP3를 가져온다. 최종 큐의 파일 크기·SHA와 일치해야 한다. cold 요청은 ZIP의 해당 구간만 가져와야 하며 `Content-Type: audio/mpeg`, 일별 `Content-Length`, 일별 ETag를 반환해야 한다.
- 브라우저는 현재 하루 MP3를 한 번 받아 24 kHz mono로 해독한다. **해독한 `AudioBuffer.length`가 최종 큐 `samples`와 정확히 같은지** 확인한다. LAME gapless metadata를 다르게 처리하는 브라우저는 명확한 오류를 보여 주며 다른 음성으로 대체하지 않는다.
- 실제 클릭으로 Chrome에서 시작하고, 가능하면 실제 iOS Safari에서도 시작한다. 첫 클릭의 동기 구간에서 `AudioContext.resume()`와 동일 `<audio>` 요소의 짧은 무음 재생이 실행된다. 다운로드 후 같은 요소를 계속 재사용한다. 실제 iOS 검증을 하지 않았다면 완료 보고에서 이를 구분한다.
- 영어/일본어 각각 `외국어 → 한국어 → 외국어` 3회 발화, 12단계 후 다음 반복, `.75/.9/1.1` 배속과 음높이 보존을 확인한다. 한국어 off는 단계당 외국어 한 번이며, 한국어 발화 도중 off는 그 단계의 두 번째 외국어로 넘어간다.
- 정지 후 현재 발화 처음부터 재개, 첫 단계로 돌아가기, 다운로드 중 정지 후 늦은 응답이 재생되지 않는지 확인한다. 날짜가 바뀌면 이전 하루 버퍼와 Blob을 해제한다.
- 발화 끝에서 기존과 같은 `setTimeout(..., 650)`으로 다음 발화를 시작한다. 녹음된 650 ms 무음은 Blob에서 제외하므로 배속에 따라 쉼이 늘어나지 않는다. 백그라운드 탭의 타이머 지연은 기존 방식과 마찬가지로 실제 간격을 늘릴 수 있다.

이 검증이 실패하면 먼저 원인을 해결하거나 원본을 유지한다. 자동으로 기기의 다른 목소리로 바꾸지 않는다.

## 미완성 상태 확인용 모드

최종 자산이 없을 때만 별도 출력으로 실행한다.

```sh
python site_bora_patch.py \
  --worker-input /private/current-worker.mjs \
  --sentences sentences.json.gz \
  --allow-unready \
  --output /private/bora-unready-preview.mjs
```

이 후보의 새 음원 경로는 외부 호출 없이 `503`, `Cache-Control: no-store`, 준비 중 안내를 반환한다. **production 배포용이 아니다.** `--allow-unready`와 완료 릴리스 입력은 동시에 사용할 수 없다.

## 동작과 비용 경계

빌드 시 3개 외부 큐의 SHA, 제작 커밋, 365일×12단계, 원문·clip ID, 발화 순서, 정확한 15,600샘플 간격, 반복 음원 길이와 ZIP 범위를 검증한다. 코드에는 날짜별 `[bytes, sha256, samples, zipOffset, segmentEndSamples]`와 언어별 ZIP 크기만 넣는다. 긴 원문이나 clip ID를 반복해서 넣지 않는다. 서버는 요청한 하루의 12~36개 구간만 구성하며 전체 큐 JSON을 다운로드·파싱하거나 요청 사이의 IO Promise를 공유하지 않는다.

일별 음원은 최대 8 MiB, 해독 분량은 최대 900초로 제한한다. 실제 완성 자산이 이 경계를 넘으면 production 패치 생성이 실패한다. 임의로 한계를 높이기 전에 모바일 메모리와 Worker 메모리를 검토한다. 클라이언트 metadata는 256 KiB, MP3는 고정된 일별 bytes까지 스트림으로 읽는다.

서버는 공개 릴리스 URL을 사용하며 토큰을 쓰지 않는다. upstream이 정확한 `206`, 구간·전체 ZIP 크기·길이, 무압축 응답을 반환해야 한다. 본문 SHA가 다르거나 전체 ZIP을 보내면 저장·재생하지 않는다. 전체 ZIP을 버퍼링하지 않는다. 검증된 하루 MP3를 독립된 200 응답으로 캐시한 뒤 일별 Range/HEAD/ETag를 처리한다. 캐시는 POP별 성능 최적화이며 원본 저장을 대신하지 않는다.

## 준비 단계에서 확인한 내용

독립 Node 검사는 ZIP 범위·해시·오류 처리, day-relative Range/HEAD/조건부 요청, 완료 색인의 원문 검증, 650 ms·단계·반복·한국어 off, 동기 unlock 호출 순서, 취소 뒤 늦은 fetch/decode, WAV 샘플 경계와 크기 제한을 확인한다. 테스트 파일은 `test_*.py` discovery에 포함되지 않고 원본 Worker를 필요로 하지 않는다.

실제 원본을 사용한 임시 후보에서 outer export→learning→새 router 경로를 검사했다. 미준비 후보는 503, 완료 fixture 후보는 day JSON 200/36구간이었고 `/`와 `/ja`는 둘 다 정상 HTML을 반환했다. 기존 원본과 D1 참조를 보존했고, 기존 출력 덮어쓰기를 거부했다. 1,095-track fixture 색인은 약 305 kB, 이를 포함한 전체 후보는 약 643 kB였다. 최종 자산의 실제 크기와 실제 모바일 재생은 완성 후 검사 결과로 갱신한다.

## 현재 실행과 자료 조회
전체 제작 실행은 `46238920005`, 실제 제작 기준 커밋은 `b9a687f677a4acfd0c680a39ca60a95ca1155029`다. 중간 저장 release ID는 `462153147`이다. 최신 상태는 API로 다시 확인하며 이 문서의 수치를 완료 상태로 간주하지 않는다. GitHub jobs는 `?per_page=100`으로 전체 80개를 조회하고, release assets는 100개씩 마지막 페이지까지 확인한다. 일부 편의 도구는 첫 페이지만 반환하므로 전체 완료 판단에 단독으로 사용하지 않는다.

외부 큐 JSON을 정확한 원본 bytes로 받기 어렵다면, 승인된 작업 브랜치에 작은 별도 Actions 작업을 추가해 해당 공개 release의 summary와 큐 3개만 다운로드·SHA 검증하고 ZIP artifact로 전달할 수 있다. 기존 전체 request.json은 변경하지 않아 중복 음성 생성을 막는다. 네트워크·권한 검사를 완화하지 않으며, 원본 Worker 전문은 이 artifact나 공개 커밋에 넣지 않는다.

배포 직전 현재 Worker 원본과 설정을 다시 읽는다. 기존 주문 기능은 바인딩·라우팅 설정을 읽어 확인하며 실제 주문을 제출하지 않는다. 현재 알려진 D1 바인딩은 `CHAGOK_ORDERS`이고, 이를 포함한 기존 설정을 보존한다.
