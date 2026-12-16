<div align="center">

<img src="gui/assets/gora/app_icon.png" width="96" alt="고라 아이콘">

# 고라 (GORA)

**노트북 안에서 듣고, 생각하고, 말하고, PC를 다루는 한국어 음성 AI 비서**

LLM·음성 인식·음성 합성까지 전부 노트북 한 대(GPU 6GB) 안에서 돌린다. 인터넷은 날씨·뉴스 조회에만 쓰고, AI가 할 수 있는 일은 **권한 단계**로 코드에서 막는다.

🔧 **계속 개선 중** — 1차 완성(2026-12-15) 뒤에도 실제로 쓰면서 나온 문제를 측정하고 고쳐 나가고 있다.

![Python](https://img.shields.io/badge/Python_3.11-3776AB?style=flat-square&logo=python&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-000000?style=flat-square&logo=ollama&logoColor=white)
![Whisper](https://img.shields.io/badge/faster--whisper-412991?style=flat-square&logo=openai&logoColor=white)
![ONNX](https://img.shields.io/badge/ONNX_Runtime-005CED?style=flat-square&logo=onnx&logoColor=white)
![Qt](https://img.shields.io/badge/PySide6_(Qt)-41CD52?style=flat-square&logo=qt&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white)
![Windows](https://img.shields.io/badge/Windows_11-0078D4?style=flat-square&logo=windows&logoColor=white)

<img src="docs/portfolio/images/main.png" width="860" alt="고라 메인 화면: 날씨와 메모리를 묻고 도구 실행 결과와 함께 답한 대화">

**[📄 포트폴리오 (문제 해결 상세)](docs/portfolio/README.md)** · [주요 화면](#3-주요-화면) · [실행 방법](#6-실행-방법) · [사용 설명서](docs/usage.md)

</div>

## 목차

1. [한눈에 보기](#1-한눈에-보기)
2. [문제와 설계](#2-문제와-설계)
3. [주요 화면](#3-주요-화면)
4. [문제 해결](#4-문제-해결)
5. [검증과 회고](#5-검증과-회고)
6. [실행 방법](#6-실행-방법)
7. [저장소 구성](#7-저장소-구성)

## 1. 한눈에 보기

| 항목 | 내용 |
|---|---|
| **역할** | 1인 개발 (요구사항 정리 · LLM 에이전트 · 음성 · 데스크톱 UI · 보안 · 패키징) |
| **기간** | 2026.12.10 ~ 2026.12.14 |
| **환경 제약** | 노트북 RTX 3060 **GPU 6GB** · RAM 16GB · 전부 로컬 실행 |
| **AI 모델** | 대화·도구 `qwen3:4b-instruct-2507` (4비트) · 음성 인식 `faster-whisper large-v3-turbo` · 음성 합성 `Supertonic` · 임베딩 `embeddinggemma` (ONNX int8) |
| **규모** | 앱 코드 약 10,300줄 · 테스트 약 5,700줄 (자동 테스트 424개) · 도구 26개 |
| **결과물** | Windows 실행 파일 1.33GB (설치 없이 폴더째 실행) |

| 도구 선택 정확도 | 문서 질문 | 말 끝나고 첫 소리 | 실행 파일 |
|:---:|:---:|:---:|:---:|
| **21 / 21** | **14 / 14** | **1.3~1.8초** | **1.33GB** |
| 처음엔 14~16/20 | 없는 내용은 "못 찾았다"고 답함 | 문장 단위로 바로 읽기 | 처음엔 2.3GB |

- **작은 모델의 실수는 측정해서 고쳤다.** 같은 질문 세트로 바꿀 때마다 재고, 틀린 답을 하나씩 열어 원인을 찾았다.
- **위험은 말이 아니라 코드로 막았다.** 권한 단계보다 깊은 도구는 아예 등록하지 않아 모델이 존재조차 모른다.
- **GPU 6GB를 나눠 썼다.** LLM과 음성 인식은 GPU, 임베딩과 음성 합성은 CPU.
- **개인정보는 AI에 넘기기 전에 가린다.** 클립보드·화면 글자·문서 발췌에서 주민번호·카드·전화·계좌 등을 가린다. 로그에는 내용 없이 도구 이름·결과·시간만 남긴다.

## 2. 문제와 설계

**왜 만들었나**

- **클라우드 비서는 맡기기 부담스럽다**: 내 PC의 파일·화면·클립보드를 외부 서버로 보내야 한다.
- **로컬 모델은 작아서 실수한다**: 4B 모델은 도구를 잘못 고르거나, 날짜를 착각하거나, 문서에 없는 내용을 지어낸다.
- **목표**: 작은 로컬 모델로도 **매일 믿고 쓸 수 있는** 비서. 정확도는 측정해서 올리고, 위험은 코드로 막는다.

**제약을 어떻게 풀었나**

| 제약 | 설계 결정 | 효과 |
|---|---|---|
| **GPU 6GB** | LLM(3.3GB)·음성 인식만 GPU, 임베딩·TTS는 CPU | 대화 중 모델 교체 멈춤 없음 |
| **4B 모델의 도구 선택 실수** | 질문에 맞는 **도구 묶음만** 보내고, 도구를 안 고르면 **보조 규칙**이 대신 고름 | 14~16/20 → **19/19** |
| **AI가 PC를 망가뜨릴 수 있음** | 권한 단계 0~3 · 매번 승인 창 · 임의 명령 실행 없음 · 삭제·덮어쓰기 없음 | 위험 도구는 모델이 존재도 모름 |
| **문서에 없는 걸 지어냄** | 발췌마다 "물은 낱말 없음" 표시, 없으면 먼저 "못 찾았다"고 말하게 | 없는 내용 질문 **3/3 "못 찾음"** |
| **음성 응답이 느림** | 문장 단위로 끊어 바로 읽기, 모델 미리 올리기 | 첫 소리 **1.3~1.8초** |

**구조**

```mermaid
flowchart LR
    MIC[마이크] --> VAD[Silero VAD] --> STT["faster-whisper<br/>large-v3-turbo (GPU)"]
    STT --> AS[Assistant<br/>대화·기억 관리]
    GUI[PySide6 HUD] <--> AS
    AS --> AG[Agent<br/>도구 묶음 선택 + 보조 규칙]
    AG <--> LLM["Ollama qwen3 4B (GPU)"]
    AG --> RT[ToolRouter<br/>인자 검증 · 권한 단계 · 승인]
    RT --> TOOLS[도구 26개<br/>PC 제어 · 웹 · OCR · 문서 검색 …]
    AS --> MEM["기억·문서 색인<br/>ONNX embeddinggemma (CPU)"]
    AS --> DB[(SQLite)]
    AS --> TTS[Supertonic TTS] --> SPK[스피커]
```

**말 한마디가 실행되기까지**

1. **듣기**: '고라야'라고 부르거나 F9를 누르고 말한다. VAD가 말 끝을 잡고 Whisper가 글로 바꾼다.
2. **도구 고르기**: 질문에 맞는 도구 묶음만 모델에 보낸다. 모델이 도구를 안 고르면 보조 규칙이 확인한다.
3. **검사하고 실행**: `ToolRouter`가 등록 여부 → 인자(Pydantic) → 권한 단계 → (위험하면) 승인 창 → 실행 → 이력 기록 순서로 통과시킨다.
4. **답하기**: 실제 실행 결과로 답을 쓰고, 문장이 끝날 때마다 바로 읽는다. 말하는 중 '고라야'로 끼어들 수 있다.

| 영역 | 기술 | 왜 골랐나 |
|---|---|---|
| LLM | Ollama · qwen3 4B instruct (4비트) | 6GB에서 음성 인식과 같이 올릴 수 있는 최대 크기, tool calling 지원 |
| 음성 | Silero VAD · faster-whisper · Supertonic | 한국어 인식 품질과 속도, GPU 없으면 CPU로 자동 전환 |
| 임베딩 | embeddinggemma ONNX int8 (프로세스 안) | Ollama에 두 번째 모델을 올리면 대화 모델이 밀려나서 |
| UI | PySide6 | 테두리 없는 HUD, 트레이, 워커 스레드로 화면이 멈추지 않게 |
| 저장 | SQLite (마이그레이션 6개) | 대화·기억·작업 이력·문서 색인을 파일 하나에 |
| 배포 | PyInstaller (onedir) | 설치 없이 폴더째 실행, 빌드해도 데이터 유지 |

## 3. 주요 화면

| 내 문서 검색 | 위험 작업 승인 |
|:---:|:---:|
| <img src="docs/portfolio/images/doc_search.png" width="420"> | <img src="docs/portfolio/images/approval.png" width="380"> |
| 바탕화면 설계 문서에서 '권한 단계'를 찾아 출처와 함께 답함 | 기본 선택은 '취소', 60초 답이 없으면 취소 |

| 화면 글자 보내기 전 확인 | 말할 때 움직이는 파형 |
|:---:|:---:|
| <img src="docs/portfolio/images/ocr_review.png" width="380"> | <img src="docs/portfolio/images/voice.png" width="200"> |
| 개인정보를 가린 글을 먼저 보여 주고 다시 승인 | 소리 크기에 맞춰 고리가 움직임 |

**고라 표정** (상태와 도구 결과에 따라 바뀜)

| <img src="gui/assets/gora/happy.png" height="64"> | <img src="gui/assets/gora/listening.png" height="64"> | <img src="gui/assets/gora/thinking.png" height="64"> | <img src="gui/assets/gora/speaking.png" height="64"> | <img src="gui/assets/gora/surprised.png" height="64"> | <img src="gui/assets/gora/sad.png" height="64"> | <img src="gui/assets/gora/sleepy.png" height="64"> |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 성공 | 듣는 중 | 생각 중 | 말하는 중 | 멈춤·시간 초과 | 실패 | 준비 중·졸림 |

**할 수 있는 일**

| 분류 | 기능 |
|---|---|
| 대화 | 텍스트·음성, 'F9 누르고 말하기' 또는 '고라야' 호출, 대답 중 끼어들기 |
| PC 제어 | 허용된 프로그램 실행·종료, 볼륨·음소거, 미디어 키, 허용 폴더 파일 검색·복사·이동, YouTube Music 곡 재생 |
| 정보 | 날씨, 웹 검색(출처 표시), 뉴스(기사 제목·언론사·날짜, 요청하면 누르는 기사 링크), 시스템 정보. 오늘 날짜를 알고 최근 일은 검색해서 답함 |
| 생활 | 타이머·알람, 클립보드 읽기·복사, 화면 글자 읽기(OCR) |
| 기억 | "○○ 기억해 줘"로만 저장하고, 질문과 관련된 기억만 골라 참고 |
| 내 문서 검색 | 문서·다운로드·바탕화면의 txt·md·csv·docx·**hwpx**·pdf 내용에서 찾아 답함 |

## 4. 문제 해결

<details open>
<summary><b>1. 4B 모델이 도구를 자주 잘못 골랐다 — 14~16/20 → 19/19</b></summary>

- **원인**: 도구 23개의 설명이 한꺼번에 들어가 비슷한 도구끼리 헷갈렸다. 틀린 답을 보니 "음악 틀어 줘"에 웹 페이지 열기를 고르는 식이었다.
- **해결**: ① 질문에 맞는 **도구 묶음만** 보낸다. ② 모델이 도구를 안 고르면 쓰는 **보조 규칙**을 둔다. ③ 규칙은 실측에서 틀린 문장을 테스트로 고정한다.
- **결과**: 같은 질문 세트에서 19/19, 음악 요청 42/42.

</details>

<details open>
<summary><b>2. 문서에 없는 내용을 지어냈다 — "지원 동기"를 성장 과정으로 답함</b></summary>

- **원인**: 자기소개서에 '지원 동기' 항목이 없는데, 검색 결과의 '성장 과정' 발췌를 지원 동기처럼 답했다. 작은 모델은 "없다"고 말하기보다 가까운 걸 끌어다 쓴다.
- **해결**: 발췌마다 질문 낱말 중 없는 것을 "※ 없음"으로 적고, 절반 이상 없으면 "먼저 못 찾았다고 말하라"는 안내를 붙였다. 동사 꼴('나눠', '놨었지')은 없는 낱말로 세지 않는다.
- **결과**: 없는 내용 질문 3/3 "찾지 못했다". 실제 exe 창에 직접 물어 확인.

</details>

<details open>
<summary><b>3. 있는 내용도 "명시돼 있지 않다"고 했다 — 권한 단계 질문</b></summary>

- **원인 3가지**: ① '단계는'·'단계로'처럼 조사가 붙은 채 검색했다. ② 표가 다음 조각으로 넘어가 '권한'이라는 말이 사라졌다. ③ 점수가 같은 조각 중 표 조각이 파일당 2개 제한에 걸려 빠졌다.
- **해결**: 끝 조사 떼기, 조각 앞에 소제목 붙이기(조각 방식이 바뀌면 다시 색인), 소제목·낱말 횟수로 동점 가르기.
- **결과**: "고라 권한 단계는 몇 단계?" → "4단계"와 단계별 내용, 출처 파일까지 답함.

</details>

<details open>
<summary><b>4. 문서 색인에 몇 시간 걸렸다 — 첫 색인 5.5분, 이후 0.1초</b></summary>

- **원인**: 조각 하나 임베딩에 0.2초 × 수만 조각.
- **해결**: ① 글자를 먼저 저장해 키워드 검색은 바로 된다. ② 의미 벡터는 파일마다 앞부분만, 최근 파일부터. ③ 키워드 검색은 메모리에 올리지 않고 DB에서 바로.
- **결과**: 문서 514개 첫 색인 5.5분, 바뀐 파일만 다시 읽어 이후 0.1초, 검색 0.2초.

</details>

<details open>
<summary><b>5. 기사 링크를 지어냈다 — 지어낸 링크 32개 중 2개 → 26개 중 0개</b></summary>

- **원인**: "정확한 기사 링크"를 달라고 하자 없는 주소를 만들어 냈다 (열면 오류). 웹 검색 결과는 언론사 목록 페이지뿐이라 기사 주소가 처음부터 없었다.
- **해결**: ① 뉴스 검색(Google 뉴스 RSS)으로 기사마다 제목·언론사·날짜·링크를 받는다. ② 답의 링크를 이번 대화의 도구 결과와 **주소 단위로 대조**해 없는 링크는 지운다 (프롬프트 규칙만으로는 못 막았다). ③ 말풍선에서 누르는 짧은 링크로 보여 준다. ④ 링크 5개를 옮겨 쓰느라 답이 51초 걸려, 링크는 요청할 때만 붙인다.
- **결과**: 실제 모델에서 지어낸 링크 0. 모델이 기억으로 말한 주소도 확인할 수 없으면 지운다.

</details>

<details open>
<summary><b>6. 날씨를 받아 와 놓고 "받아올 수 없다"고 했다 — 도구 25개 전체 점검</b></summary>

- **원인**: 도구가 결과를 '확인 안 됨'으로 표시해 "확인 못 한 건 못 했다고 말하라"는 규칙과 부딪혔다. 기존 측정의 가짜 도구는 늘 '성공'만 돌려줘서 이 종류를 못 잡았다.
- **해결**: 결과 표시를 고치고 도구 25개를 전부 점검했다. 직접 실행(PC를 바꾸지 않는 방식) + 실제 모델 질문(가짜 도구도 실제와 같은 상태를 돌려주게).
- **더 찾은 것**: 타이머 목록만 보고 "껐어요", 저장 없이 "기억했어요"처럼 **하지 않은 일을 했다고 답함** → 도구 설명 분리와 보조 규칙.
- **결과**: 직접 실행 30/30, 실제 모델 질문 32개 중 문제 5개 → 38개 중 36개 (타이머 끄기 3/3, 기억 저장 5/5).

</details>

<details>
<summary><b>7. 의미 검색을 켜자 대화가 멈췄다 — 임베딩을 프로세스 안으로</b></summary>

이 PC의 Ollama는 모델을 하나만 올려서, 임베딩 모델을 부르면 대화 모델이 밀려났다. 임베딩을 ONNX int8로 고라 안에서 CPU로 돌려 해결했다. 검색 0.14초, 기억 찾기 6/18 → 14/18.

</details>

<details>
<summary><b>8. "2025년 노벨상은 아직 발표 안 됐다"고 답했다</b></summary>

모델이 학습 시점 이후를 미래로 착각했다. 프롬프트에 오늘 날짜와 "최근 일은 검색" 규칙을 넣었다. 최근 일 질문 6/6.

</details>

<details>
<summary><b>9. 요청마다 2초씩 느렸다 — 2.0초 → 0.04초</b></summary>

Windows에서 `localhost`가 IPv6를 먼저 시도해 매번 2초를 기다렸다. Ollama 주소를 `127.0.0.1`로 바꿨다.

</details>

<details>
<summary><b>10. 실행 파일이 2.3GB였다 — 1.36GB</b></summary>

GPU 라이브러리를 통째로 넣고 있었다. 음성 인식을 실제로 돌리며 **올라온 DLL만** 측정해 그것만 넣었다.

</details>

<details>
<summary><b>11. 마이크가 아무것도 못 들었다</b></summary>

블루투스 헤드셋의 동글 마이크가 0만 보내고 있었다(RMS 0.000015). 무음 진단과 마이크 선택·테스트 화면을 만들어 장치 문제로 확정하고, 블루투스 핸즈프리 마이크로 해결했다.

</details>

## 5. 검증과 회고

| 목표 | 기준 | 결과 | 확인 방법 |
|---|---|---|---|
| **도구 선택** | 질문 세트 전부 맞게 | ✅ **21/21** · 음악 42/42 (12-16) | 실제 모델·앱과 같은 구성으로 같은 질문 세트 반복 |
| **문서 검색** | 있는 건 찾고, 없는 건 없다고 | ✅ **14/14** | 실제 문서 526개 색인 + 실제 모델 |
| **실제 실행 파일** | 창에 직접 물어도 같은 판단 | ✅ **8/8** | UI 자동 입력으로 exe에 질문 |
| **음성 응답** | 말 끝나고 첫 소리까지 | ✅ **1.3~1.8초** | 녹음 파일 왕복 측정 |
| **장시간 실행** | 오류·메모리 누수 없음 | ✅ 12분 574턴, 오류 0, 1분 이후 메모리 증가 없음 | `tests/soak_run.py` (RAM·GPU 온도 기록) |
| **안전** | 정책 밖 실행 불가 | ✅ 보안 테스트 | 코드 전체에서 `subprocess`·`eval` 사용처를 허용 목록과 대조 |
| **전체 도구 점검** | 도구마다 실제로 되고, 한 일만 했다고 말함 | ✅ 직접 실행 30/30 · 실제 모델 38개 중 36개 | 직접 실행(PC를 바꾸지 않는 방식) + 실제 모델 질문 |
| **링크** | 답에 지어낸 링크 없음 | ✅ 26개 중 0개 | 도구 결과와 주소 단위 대조 |
| **로그** | 대화·문서 내용이 로그에 없음 | ✅ 유출 회귀 테스트 | 점검 중 문서 발췌가 로그에 남는 것을 발견해 수정, 기존 로그 삭제 |
| **실사용** | 2~3일 써서 멈춤·데이터 손실·엉뚱한 실행 없음 | ⏳ 진행 중 (12-15~) | 시작·종료·턴 시간 기록 + `tests/usage_check.py` 보고서 |

- **자동 테스트 424개**: 단위·통합·GUI(화면 밖에서 그리기)·보안. 가짜 LLM으로 도구 루프·승인·중단을 검사한다.
- **측정은 PC를 바꾸지 않는다**: 실제 모델 측정 때 메모장·볼륨·음악·파일 도구는 '실행한 척'으로 바꿔 돌린다.

**한계와 다음 개선**

| 한계 | 다음 |
|---|---|
| 4B 모델이라 여러 단계 작업과 긴 추론이 약함 | 6GB 안에서 더 나은 모델이 나오면 같은 질문 세트로 비교 |
| 호출어 '고라야'를 음성 인식으로 찾음 | 경량 호출어 모델로 교체 |
| 웹 검색이 공식 API가 아님 | 검색 API 연결 (키는 `.env`) |
| 곡 제목을 가끔 잘못 옮김 ('밤편지'→'백편지', 2번 중 1번) | 더 큰 모델이나 제목을 그대로 넘기는 방식 |
| .hwp(옛 한글)·스캔 PDF는 못 읽음 | 필요하면 OCR 연동 |

**배운 점**

- **작은 모델은 "틀린 답"을 하나씩 열어 봐야 고칠 수 있다.** 평균 정확도보다 틀린 문장 하나가 원인을 더 잘 알려 줬다.
- **안전은 프롬프트가 아니라 구조로.** "하지 마"라고 쓰는 것보다 도구를 등록하지 않는 편이 확실하다.
- **측정 자체도 안전해야 한다.** 도구 측정이 실제로 메모장을 열고 볼륨을 바꾼 뒤로, 측정용 가짜 실행을 따로 만들었다.

## 6. 실행 방법

```powershell
# 1. Ollama 설치 후 모델 받기
ollama pull qwen3:4b-instruct-2507-q4_K_M

# 2. 소스에서 실행 (Python 3.11)
git clone https://github.com/Jiwoong-im98/local-ai-assistant.git
cd local-ai-assistant
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
.venv\Scripts\python -m app.gui_main

# 3. (선택) 실행 파일 만들기 → dist\Gora\Gora.exe
.\build\build.ps1
```

- 처음 켤 때 음성 모델(약 1.9GB)을 내려받는다. GPU가 없으면 CPU로 자동 전환한다.
- 권한 단계·허용 폴더는 `.env`의 `PERMISSION_LEVEL`·`EXTRA_FILE_ROOTS`에서만 바꾼다 (기본 2단계).
- 콘솔 명령, 빌드, 테스트, 권한 단계 자세히: [사용 설명서 `docs/usage.md`](docs/usage.md)

## 7. 저장소 구성

요구사항부터 출시까지를 단계(stage)로 나눠 진행했다. 각 단계는 완료 조건(`check.md`)을 통과해야 다음으로 넘어간다.

| 단계 | 한 일 | 주요 산출물 |
|---|---|---|
| [00 요구사항](stages/00_requirements/output/) | 명세서를 PRD·TRD로 정리 | PRD, TRD |
| [01 LLM](stages/01_env_llm/output/) | Ollama 연결, 모델 실측 비교 | 벤치마크 |
| [02 대화·DB](stages/02_conversation_db/output/) | 멀티턴 대화, SQLite 기록 | 스키마 |
| [03 음성](stages/03_voice/output/) | VAD·STT·TTS 엔진 선택과 왕복 | 엔진 선택, 음성 벤치마크 |
| [04 도구](stages/04_agent_tools/output/) | Tool Registry·인자 검증·권한·승인 | 도구 설계 |
| [05 PC 제어](stages/05_pc_control/output/) | 프로그램·볼륨·미디어·파일·음악 | 도구 목록 |
| [06 GUI](stages/06_gui/output/) | PySide6 HUD, 워커 스레드 | UI 노트, 화면 |
| [07 기억](stages/07_memory/output/) | 설정·기억·작업 이력·문서 검색 | 기억 설계 |
| [08 출시](stages/08_release/output/) | 보안 점검·최적화·장시간 실행·패키징 | 출시 보고서 |

| 위치 | 내용 |
|---|---|
| `app/` `core/` `agent/` `llm/` `tools/` `voice/` `memory/` `database/` `gui/` `security/` | 실제 소스 코드 |
| [`tests/`](tests/) | 자동 테스트 424개 |
| [`build/`](build/) | 실행 파일 빌드 스크립트 |
| [`docs/portfolio/`](docs/portfolio/README.md) | 포트폴리오 (문제 해결 상세) |
| [`CONTEXT.md`](CONTEXT.md) · [`WORKLOG.md`](WORKLOG.md) | 단계 규칙과 작업 기록 |

## 라이선스

코드와 문서는 [MIT](LICENSE). 캐릭터 그림(`gui/assets/gora/`)은 ChatGPT(OpenAI 이미지 생성)로 만들었다. 저작권을 주장하지 않으며, OpenAI 이용약관에 따라 자유롭게 쓸 수 있다.
쓰는 모델은 저장소에 포함하지 않고 각자 받는다: qwen3 4B(Apache-2.0), Whisper(MIT), Supertonic(모델 OpenRAIL-M), EmbeddingGemma(Gemma 이용 약관).
날씨는 [Open-Meteo](https://open-meteo.com/) 데이터(CC BY 4.0, 무료 API는 비상업). 전체 목록: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
