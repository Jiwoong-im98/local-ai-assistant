# local-ai-assistant

로컬 LLM(Ollama) 중심의 Windows 한국어 음성·텍스트 개인 비서. 명세: `_config/spec.md`,
요구사항·설계: `stages/00_requirements/output/prd.md`, `trd.md`.

개발은 ICM 워크플로우로 진행한다. 구조와 규칙은 `CLAUDE.md`, 작업 라우팅은 `CONTEXT.md`,
단계별 계약은 `stages/NN_*/CONTEXT.md`, 진행 상태는 `stages/NN_*/output/check.md`.

## 현재 상태
Phase 2: 콘솔 텍스트 대화 + SQLite 대화 저장·불러오기 (음성·GUI·PC 제어는 아직 없음).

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
