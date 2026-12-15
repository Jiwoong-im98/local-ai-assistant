# 외부 구성 요소와 라이선스

고라의 코드와 문서는 [MIT](LICENSE)입니다. 캐릭터 그림(`gui/assets/gora/`, 앱 아이콘 포함)은 ChatGPT(OpenAI 이미지 생성)로 만들었습니다. 저작권을 주장하지 않으며, OpenAI 이용약관에 따라 자유롭게 쓸 수 있습니다.
아래 모델·라이브러리·서비스는 각자의 라이선스를 따릅니다. **모델 파일은 이 저장소에 들어 있지 않고**, 사용자가 Ollama나 Hugging Face에서 각자 받습니다.

## AI 모델

| 용도 | 모델 | 받는 곳 | 라이선스 |
|---|---|---|---|
| 대화·도구 선택 | Qwen3-4B-Instruct-2507 (Q4_K_M) | Ollama `qwen3:4b-instruct-2507-q4_K_M` | Apache-2.0 |
| 음성 인식 | Whisper large-v3-turbo (faster-whisper 변환본) | Hugging Face, 첫 실행 때 | MIT |
| 말 끝 감지 | Silero VAD (faster-whisper에 포함) | 패키지 안 | MIT |
| 음성 합성 | Supertonic | Hugging Face `Supertone/supertonic`, 첫 실행 때 | 코드 MIT, **모델 OpenRAIL-M** (사람 사칭·기계 생성 사실 숨기기·불법 용도 등 사용 제한 조항) |
| 의미 검색 | EmbeddingGemma 300M (ONNX) | Hugging Face `onnx-community/embeddinggemma-300m-ONNX` | **Gemma Terms of Use** (금지 용도 정책 포함) |

## 라이브러리

| 라이브러리 | 라이선스 | 비고 |
|---|---|---|
| ollama (Python) | MIT | |
| faster-whisper · CTranslate2 | MIT | |
| supertonic (Python) | MIT | |
| onnxruntime | MIT | |
| huggingface_hub · tokenizers | Apache-2.0 | |
| PyAV (av) | BSD-3-Clause | 안에 든 FFmpeg는 LGPL |
| PySide6 (Qt for Python) | **LGPL-3.0** | 실행 파일은 Qt를 별도 DLL로 둔다 (동적 링크). 사용자가 Qt DLL을 바꿔 끼울 수 있다 |
| numpy · psutil · soundfile · pypdf | BSD-3-Clause | |
| sounddevice · pycaw · comtypes | MIT | |
| nvidia-ml-py | BSD-3-Clause | |
| nvidia-cublas-cu12 · nvidia-cudnn-cu12 | NVIDIA 소프트웨어 라이선스 | 실행 파일에 GPU 음성 인식용 DLL 일부를 넣는다 (NVIDIA 재배포 허용 범위) |
| pytest · PyInstaller | MIT · GPL-2.0(부트로더 예외) | 개발·빌드에만 사용. PyInstaller 예외 조항으로 만든 실행 파일에는 GPL이 적용되지 않는다 |

## 외부 서비스 (인터넷이 필요한 기능만)

| 기능 | 서비스 | 조건 |
|---|---|---|
| 날씨 | [Open-Meteo](https://open-meteo.com/) | 무료 API는 **비상업 용도**, 하루 1만 회 이하. 데이터는 **CC BY 4.0** — 고라는 답에 "Open-Meteo 예보"로 출처를 표시한다 |
| 웹 검색 | DuckDuckGo HTML 검색 결과 | 공식 API가 아니다. 개인 용도로만 쓰고, 검색어가 인터넷으로 나간다는 점을 권한 단계 설명에 적었다 |
| 화면 글자 읽기 | Windows 내장 OCR (`Windows.Media.Ocr`) | 운영체제 기능. 추가 패키지 없음 |

## 이 저장소의 용도

개인 사이드 프로젝트·포트폴리오입니다. 코드는 MIT라 자유롭게 써도 되지만, 위 모델·서비스를 함께 쓸 때는 각 라이선스(특히 Supertonic OpenRAIL-M, Gemma 이용 약관, Open-Meteo 비상업 조건)를 따라야 합니다.
