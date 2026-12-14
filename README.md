# local-ai-assistant

> 📄 프로젝트 소개·문제 해결 사례: [**포트폴리오**](docs/portfolio/README.md)

로컬 LLM(Ollama) 중심의 Windows 한국어 음성·텍스트 개인 비서. 명세: `_config/spec.md`,
요구사항·설계: `stages/00_requirements/output/prd.md`, `trd.md`.

개발은 ICM 워크플로우로 진행한다. 구조와 규칙은 `CLAUDE.md`, 작업 라우팅은 `CONTEXT.md`,
단계별 계약은 `stages/NN_*/CONTEXT.md`, 진행 상태는 `stages/NN_*/output/check.md`.

## 현재 상태
Phase 1~8 완료 (MVP). 지금은 v1.0 "매일 써도 되는 상태" 마무리 중 — 기준과 진행: `WORKLOG.md`.

- 대화: GUI(자비스 스타일 HUD, 테두리 없는 창·트레이)·콘솔, 텍스트·음성(F9 누르고 말하기, '고라야' 호출, 말하는 중 끼어들기)
- PC 제어: 허용 프로그램 실행·종료, 볼륨·음소거, 미디어 키, 허용 폴더 파일 검색·복사·이동, 웹 페이지 열기, YouTube Music 곡 재생
- 정보: 날씨(Open-Meteo), 웹 검색(DuckDuckGo, 출처 표시), 시스템 정보, 오늘 날짜를 알고 최근 일은 검색
- 생활: 타이머·알람(고라가 켜져 있는 동안), 클립보드 읽기·복사, 화면 글자 읽기(OCR)
- 개인정보: 클립보드·화면 글자는 주민번호·카드·전화·메일·계좌 등을 가린 뒤에만 AI에 넘김. 화면 글자는 보내기 전에 사용자가 한 번 더 확인
- 기억: "○○ 기억해 줘"로만 저장, 키워드 + 의미 기반 검색(embeddinggemma ONNX, CPU)
- 내 문서 검색: 허용 폴더의 txt·md·csv·docx·hwpx·pdf 내용을 백그라운드 색인 → "자기소개서에 뭐라고 썼지?" (끄기: `DOC_SEARCH=false`)
- 저장: SQLite (exe는 `%LOCALAPPDATA%\Gora\data`)

### 안전장치 (권한 단계)
`.env`의 `PERMISSION_LEVEL`로 비서에게 줄 권한의 깊이를 정한다. 단계보다 깊은 도구는 아예 등록되지 않는다.

| 단계 | 할 수 있는 일 |
|---|---|
| 0 조회만 | 시각·볼륨·시스템 정보, 허용 폴더 검색, 날씨·웹 검색(검색어가 인터넷으로 나감), 타이머 목록 |
| 1 일상 제어 | + 허용 프로그램 실행, 볼륨, 미디어 키, 웹 페이지·YouTube Music, 타이머·알람, 클립보드·내 문서 내용 검색(개인정보 가림) |
| 2 파일·종료 (기본) | + 파일 복사·이동, 프로그램 창 닫기, 화면 글자 읽기 — 매번 승인 |
| 3 고위험 | 예약 (현재 해당 도구 없음) |

어느 단계에서도: 임의 명령 실행 없음, 허용 목록 밖 프로그램 실행 없음, 시스템 폴더(Windows·Program Files·AppData 등) 접근 불가, 실행 파일(.exe·.bat·.ps1 등) 복사·이동 불가, 덮어쓰기·삭제 없음, 파일 탐색기 종료 불가, 강제 종료 없음. 상세: `stages/05_pc_control/output/tool-list.md`.
음성: faster-whisper large-v3-turbo(GPU, 안 되면 CPU small) → LLM → Supertonic 3(안 되면 Windows Heami).

## 설치 (Windows)

준비물: Python 3.11, [Ollama](https://ollama.com/download)

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
ollama pull qwen3:4b-instruct-2507-q4_K_M
copy .env.example .env    # 필요하면 LLM_MODEL 등 수정
```

## 실행

```powershell
.venv\Scripts\python -m app.gui_main   # GUI (Phase 6)
.venv\Scripts\python -m app.main       # 콘솔
```

GUI: 왼쪽 대화 기록, 가운데 대화·작업 이력·설정 탭. 🎙 버튼(또는 창이 활성일 때 F9)을 누르고 있는 동안 말하면 된다.
위험 작업은 승인 창이 뜨며 기본 선택은 '취소', 60초 무응답이면 취소된다. 설정 탭의 변경(모델·음색·소리로 읽기·도구별 제한)과 창 크기는 저장되어 다시 켜도 유지된다. 권한 단계·허용 폴더는 `.env`에서만 바꾼다.

콘솔 명령: `/help`, `/new`, `/list`, `/load <번호>`, `/show`, `/delete <번호>`, `/model <이름>`, `/models`, `/stats`, `/exit`. 생성 중 `Ctrl+C`로 응답 중단. 대화는 `data/assistant.db`에 저장된다.

음성 명령: `/v`(녹음 시작 → 말한 뒤 Enter), `/wav <파일>`(WAV를 음성 입력으로), `/say <문장>`(TTS 확인), `/tts on|off`(텍스트 응답도 읽기), `/voice`(장치·엔진 상태). 말하는 중 `Ctrl+C`로 멈춤.

도구 명령: `/tools`(사용 가능한 도구), `/history`(최근 도구 실행 이력). 위험도 중간 이상 도구는 실행 전에 `y`/`네`로 승인해야 하며, 다른 입력이나 60초 무응답은 취소로 처리한다. 응답 아래 `✓ [도구] 결과` 줄이 실제 처리 결과다.

기억: "나 아침엔 재즈 좋아해, 기억해 줘"처럼 **직접 부탁할 때만** 저장하고, 질문과 관련된 기억만 골라 참고한다(대화에 📌 표시).
GUI의 '기억' 탭이나 콘솔 `/mem`, `/mem add <내용>`, `/mem del <번호>`로 보고 고치고 지운다. 비밀번호·카드번호 같은 정보는 저장하지 않는다.

처음 실행 때 음성 모델을 내려받는다 (Whisper turbo 약 1.6GB, Supertonic 약 0.3GB → Hugging Face 캐시). 시작하면 백그라운드에서 모델을 미리 불러오고 "음성 준비 완료"를 표시한다. GPU 라이브러리가 없거나 GPU 초기화가 90초 안에 끝나지 않으면 CPU(small)로 자동 전환한다.

## 패키지 빌드 (exe)

```powershell
.\build\build.ps1          # 결과: dist\Gora\Gora.exe (폴더째 복사해서 사용)
```

- 받는 PC에도 Ollama와 LLM 모델(`ollama pull ...`)이 필요하다. 음성 모델은 첫 실행 때 내려받는다.
- 데이터: 대화 DB·기억·설정·로그는 `%LOCALAPPDATA%\Gora\data\`에 저장된다 (exe를 다시 빌드해도 지워지지 않음).
  예전 버전처럼 `dist\Gora\data\`에 있던 데이터는 처음 켤 때 한 번 옮겨 온다.
- 설정: `dist\Gora\.env.example`을 `%LOCALAPPDATA%\Gora\.env`(권장) 또는 exe 옆 `.env`로 복사해 고친다. 둘 다 있으면 exe 옆이 우선.
  빌드 스크립트는 exe 옆의 `data\`·`.env`를 빌드 동안 보관했다가 되돌린다.
- GPU 음성 인식용 CUDA DLL이 들어 있어 폴더가 크다 (약 3GB). GPU가 없으면 CPU(small)로 자동 전환.

## 테스트

```powershell
.venv\Scripts\python -m pytest -q                  # 단위 테스트
.venv\Scripts\python -m pytest -m integration      # 실제 Ollama 필요
.venv\Scripts\python -m tests.soak_run --minutes 12   # 장시간 실행 측정 (RAM·GPU 온도)
```

## 성능 측정

```powershell
.venv\Scripts\python _tools\bench_llm.py --models qwen3:4b-instruct-2507-q4_K_M qwen3:1.7b
```
결과: `stages/01_env_llm/output/benchmark.md`
