# local-ai-assistant

로컬 LLM(Ollama) 중심의 Windows 한국어 음성·텍스트 개인 비서. 명세: `_config/spec.md`,
요구사항·설계: `stages/00_requirements/output/prd.md`, `trd.md`.

개발은 ICM 워크플로우로 진행한다. 구조와 규칙은 `CLAUDE.md`, 작업 라우팅은 `CONTEXT.md`,
단계별 계약은 `stages/NN_*/CONTEXT.md`, 진행 상태는 `stages/NN_*/output/check.md`.

## 현재 상태
Phase 4: 콘솔 텍스트·음성 대화 + SQLite 저장 + 검증된 Tool 호출 (등록·인자 검증·승인·이력).
실제 Tool은 아직 현재 시각(`get_current_time`)뿐이고, PC 제어 Tool은 Phase 5에서 추가된다. GUI는 아직 없음.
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
.venv\Scripts\python -m app.main
```

콘솔 명령: `/help`, `/new`, `/list`, `/load <번호>`, `/show`, `/delete <번호>`, `/model <이름>`, `/models`, `/stats`, `/exit`. 생성 중 `Ctrl+C`로 응답 중단. 대화는 `data/assistant.db`에 저장된다.

음성 명령: `/v`(녹음 시작 → 말한 뒤 Enter), `/wav <파일>`(WAV를 음성 입력으로), `/say <문장>`(TTS 확인), `/tts on|off`(텍스트 응답도 읽기), `/voice`(장치·엔진 상태). 말하는 중 `Ctrl+C`로 멈춤.

도구 명령: `/tools`(사용 가능한 도구), `/history`(최근 도구 실행 이력). 위험도 중간 이상 도구는 실행 전에 `y`/`네`로 승인해야 하며, 다른 입력이나 60초 무응답은 취소로 처리한다. 응답 아래 `✓ [도구] 결과` 줄이 실제 처리 결과다.

처음 실행 때 음성 모델을 내려받는다 (Whisper turbo 약 1.6GB, Supertonic 약 0.3GB → Hugging Face 캐시). 시작하면 백그라운드에서 모델을 미리 불러오고 "음성 준비 완료"를 표시한다. GPU 라이브러리가 없거나 GPU 초기화가 90초 안에 끝나지 않으면 CPU(small)로 자동 전환한다.

## 테스트

```powershell
.venv\Scripts\python -m pytest -q                  # 단위 테스트
.venv\Scripts\python -m pytest -m integration      # 실제 Ollama 필요
```

## 성능 측정

```powershell
.venv\Scripts\python _tools\bench_llm.py --models qwen3:4b-instruct-2507-q4_K_M qwen3:1.7b
```
결과: `stages/01_env_llm/output/benchmark.md`
