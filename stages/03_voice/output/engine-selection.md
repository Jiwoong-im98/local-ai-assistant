# Phase 3 음성 엔진 선정 (제안, 사람 승인 대기)
2026-12-10

## 측정 방법과 한계
- 임시 가상환경 2개(프로젝트 의존성 미변경)에서 측정. 원본 수치: `samples/voice_eval_raw.json`, `samples/stt_*.json`,
  `samples/qwen3tts_*_raw.json`, `samples/intelligibility.json`.
- 문장 10개(명령·질문) + 긴 문장 1개. **STT 입력은 TTS로 만든 합성 음성**이다. 실제 마이크 음성(잡음, 발음 차이)보다 쉽다
  → Phase 3 구현 후 실제 마이크로 다시 측정해야 한다.
- 글자 오류율(CER)은 공백·문장부호를 뺀 글자 단위 편집 거리. "일곱 시"→"7시", "아이유"→"IU" 같은 **표기 차이도 오류로 셈**.
- 음질(자연스러움)은 사람이 들어야 한다. 아래 "명료도"는 STT가 알아듣는 정도로, 음질의 일부만 반영한다.
- GPU 측정은 Ollama LLM(qwen3:4b-instruct, 2.8GB)을 GPU에 올린 실사용 조건에서 했다.

## STT — faster-whisper 1.2.1

| 모델 | 장치 | 짧은 명령 처리 시간(중앙값) | CER (Supertonic 음성 / Heami 음성) | VRAM (LLM 포함 시스템 최대) |
|---|---|---|---|---|
| small | CPU int8 (8스레드) | 1.48s | 3.6% / 7.8% | — |
| medium | CPU int8 | 3.8s | 1.6% / 2.2% | — |
| large-v3-turbo | CPU int8 | 5.8s | 1.1% / 1.1% | — |
| small | GPU float16 | 0.16s | 3.6% / 7.8% | 3.7GB |
| large-v3-turbo | GPU float16 | 0.33s | 1.1% / 1.1% | 5.2GB |
| **large-v3-turbo** | **GPU int8_float16** | **0.31s** | **1.1% / 1.1%** | **4.2GB** |

- large-v3-turbo의 남은 오류 1건은 "일곱 시"→"7시" 표기 차이뿐이다 (실질 오인식 0).
- small은 "메모장 열어 줘"→"메모짱 열어줘", "파이썬에서"→"파이선에서" 등 실제 오인식이 있다.
- VAD: faster-whisper 내장 Silero VAD(ONNX, `vad_filter=True`) — 별도 의존성·PyTorch 불필요.

### GPU 사용 시 주의 (발견한 문제)
- ctranslate2 GPU 실행에는 `cublas64_12.dll`, cuDNN 9 DLL이 필요하다. 이 PC에는 CUDA Toolkit이 없어
  **pip 휠 `nvidia-cublas-cu12`, `nvidia-cudnn-cu12`(약 1GB+)로 설치하고 DLL 폴더를 PATH에 추가**해야 동작했다.
- 첫 시도에서는 DLL이 없는 상태로 GPU 인코딩이 **오류 없이 2시간 멈췄다** (재시도에서는 오류로 종료).
  → 구현 시 시작할 때 GPU 사용 가능 여부를 시간 제한을 두고 먼저 확인하고, 실패하면 CPU로 자동 전환해야 한다.

## TTS

| 엔진 | 실행 | 로드 | 짧은 문장 합성 (음성 약 2.7초) | 긴 문장 (13초 음성) | 명료도 CER* | 라이선스 | 비고 |
|---|---|---|---|---|---|---|---|
| **Supertonic 3** (F1/M1) | CPU ONNX | 0.9~1.5s | **0.8~1.0s** | 3.1s | **1.1%** (표기 차이뿐) | 코드 MIT, 모델 OpenRAIL-M | VRAM 0, 음성 10종 |
| Supertonic 2 (F1) | CPU ONNX | 0.7s | 0.30s | 0.8s | 4.1% ("조금만" 누락) | 동일 | 더 빠르지만 누락 발생 |
| Windows SAPI Heami | OS 내장 | 0.6s | 0.01s | 0.03s | 1.1% (표기 차이뿐) | Windows 포함 | 설치 0, 기계음 |
| Qwen3-TTS 0.6B CustomVoice (sohee) | GPU bf16 | **155s** | **9.1s** | 42.7s | **0.0%** | Apache-2.0 | RTF 2.7 (실시간보다 2.7배 느림) |
| Qwen3-TTS 0.6B (aiden, 영어 화자) | GPU bf16 | — | 8.1s | 32.3s | 15.3% | 〃 | 한국어 문장에서 "탕, 탕…" 환각 발생 |

\* 명료도 CER: 각 TTS 샘플 10개를 large-v3-turbo(GPU)로 받아쓴 오류율.

### Qwen3-TTS가 느린 이유
- LLM(3.0GB) + Qwen3-TTS 적재 후 VRAM 5.3GB, 합성 중 **6.06GB / 6.14GB**로 거의 가득 참.
  PyTorch 최대 할당 2.5GB. Windows가 공유 메모리로 넘기면서 느려졌을 가능성이 높다.
- 실제 앱은 LLM + Whisper(+1.3GB) + TTS를 함께 올려야 하므로 **이 노트북에서는 Qwen3-TTS를 GPU에 같이 올릴 수 없다.**
- 추가로 PyTorch(CUDA) 설치가 약 2.5GB, 첫 로드 155초.
- 한국어 원어민 화자(sohee)의 명료도는 가장 좋았다 → 하드웨어 업그레이드(VRAM 12GB+) 시 재검토 가치 있음.

## 추천

| 역할 | 추천 | 대체(자동 전환) | 근거 |
|---|---|---|---|
| STT | **faster-whisper large-v3-turbo, GPU int8_float16** | small, CPU int8 (GPU 불가 시) | 0.31s, 실질 오인식 0, LLM과 함께 VRAM 4.2GB |
| VAD | faster-whisper 내장 Silero VAD | — | 추가 의존성 없음 |
| TTS | **Supertonic 3** (음색은 샘플 청취 후 선택) | Windows SAPI Heami | CPU 실행으로 GPU와 경쟁 없음, 짧은 문장 1초 이내, 명료도 최상급 |

### 예상 음성 왕복 지연 (NFR-03 목표 ≤ 5초 [가설])
STT 0.3s + LLM 첫 문장 약 0.3~0.5s + TTS 첫 문장 약 0.8s ≈ **1.5~2초** (응답을 문장 단위로 나눠 첫 문장부터 재생, TRD §5.3 제안).
마이크 녹음 종료 처리·재생 시작 지연은 실측 필요.

### 위험과 대응
- **Supertonic 지속성**: 개발사가 오픈소스 프로젝트를 중단했다는 미확인 주장이 있다. 패키지가 모델 리비전(SHA)을 고정해
  내려받고 이후 오프라인으로 동작하므로 당장 영향은 없다. 대응: TTS를 인터페이스로 분리하고 Heami를 대체 엔진으로 유지.
- **OpenRAIL-M**: 사용 제한 조항(유해 용도 금지 등)이 있는 모델 라이선스. 개인 사용은 문제없고, 배포 시 고지 필요.
- **GPU DLL**: 위 "GPU 사용 시 주의" 참고.

### 추가될 의존성 (승인 필요)
| 패키지 | 용도 | 크기(대략) | 대안 |
|---|---|---|---|
| faster-whisper (+ctranslate2, onnxruntime, av) | STT, VAD | 수십 MB + 모델 1.6GB | whisper.cpp |
| nvidia-cublas-cu12, nvidia-cudnn-cu12 | STT GPU 실행 | 약 1GB+ | CUDA Toolkit 직접 설치 |
| supertonic (+onnxruntime) | TTS | 수 MB + 모델 약 300MB | Windows SAPI만 사용 |
| sounddevice | 마이크 녹음·스피커 재생 | 수 MB | PyAudio |

## 들어볼 샘플 (집에서 청취)
`stages/03_voice/output/samples/` (WAV는 git에 올리지 않음)
- `supertonic-3_F1_00~10.wav`, `supertonic-3_M1_00~10.wav` — 추천 엔진, 여성/남성
- `supertonic-2_F1_*.wav` — 더 빠른 이전 버전
- `sapi_heami_*.wav` — 대체 엔진
- `qwen3tts-…_sohee_*.wav` — 참고용 (가장 명료하지만 이 PC에서 느림)
- `*_10.wav`가 긴 문장 (자연스러움 비교에 좋음)

## 결정 필요
1. STT: large-v3-turbo GPU + CPU 대체 — 승인?
2. TTS: Supertonic 3 + Heami 대체 — 승인? 음색(F1~F5, M1~M5)은 청취 후 선택 (기본값 F1 제안)
3. 위 의존성 추가 승인
4. PTT 단축키 (PRD 미결 2번)
