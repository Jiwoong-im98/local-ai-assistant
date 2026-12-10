# Phase 1 구현 설계
2026-12-10

기준: TRD §2, §3, §11, §12, §13. 이 문서는 TRD와 달라진 점과 구현 중 발견한 사실을 기록한다.

## 만든 파일

| 파일 | 역할 |
|---|---|
| `app/config.py` | `Config`(frozen dataclass) + `load_config()`. 환경변수 > `.env` > 기본값. `.env` 직접 파싱 (ADR-08) |
| `llm/errors.py` | `AssistantError` → `LLMError` → 5개 하위 예외, 각자 한국어 `user_message` |
| `llm/ollama_client.py` | `OllamaClient`: chat(스트리밍/비스트리밍, 취소, 5xx 1회 재시도), health, list_models, unload, think 지원 확인 |
| `llm/prompt_manager.py` | 시스템 프롬프트, `trim_history`, `build_messages` |
| `app/main.py` | 콘솔 멀티턴 대화. 생성은 워커 스레드, Ctrl+C로 취소. `/help /reset /model /models /stats /exit` |
| `tests/` | 단위 35개 + 통합 4개 (`-m integration`) |
| `_tools/bench_llm.py` | 모델 × think 모드 실측 → `benchmark.md`, `benchmark_raw.json` |
| `requirements.txt`, `.env.example` | 버전 고정, 설정 예시 |

## 의존성 (TRD §13과 동일)

`ollama 0.6.5`, `psutil 7.2.2`, `nvidia-ml-py 13.615.71`, `pytest 9.2.0`.
대안: ollama → httpx 직접 호출 / nvidia-ml-py → `nvidia-smi` 파싱. 추가 의존성 없음 (httpx는 ollama가 설치).

## 구현 중 발견한 사실 (TRD 반영 필요)

1. **`qwen3:4b` 태그는 thinking 전용 모델이다.** `/api/show`의 `thinking.values`가 `[true]`뿐이다.
   `think=False`로 보내면 Ollama가 생각 과정을 분리하지 못하고 `content`에 영어 추론 + `</think>`가 섞여 나온다.
   실측: 짧은 한국어 답 하나에 출력 2,228토큰, 38초.
   - 대응 1: `effective_think()` — `/api/show`로 허용 값을 확인하고, 지원하지 않는 값이면 지원하는 값으로 보낸다
     (thinking은 별도 필드로 분리되어 화면·기록에 들어가지 않는다).
   - 대응 2: `split_leaked_thinking()` — 그래도 본문에 `</think>`가 있으면 기록용 텍스트에서 떼어 낸다.
   - 대응 3: 비-thinking 4B인 `qwen3:4b-instruct-2507-q4_K_M`을 비교 대상에 추가 (스펙의 "Qwen3 4B" 범위 안).
   - `ollama` 파이썬 클라이언트의 `ShowResponse`에는 `thinking` 필드가 없어 REST `/api/show`를 직접 호출한다.
2. **Windows에서 닫힌 포트는 `ConnectTimeout`으로 나타난다** (거부가 아님). 이를 `LLMTimeoutError`가 아닌
   `LLMUnavailableError`로 분류하도록 수정했다. 통합 테스트로 발견.
3. **스트리밍 경로의 연결 실패는 `httpx.ConnectError`, 비스트리밍은 `ConnectionError`로 올라온다** (ollama 0.6.5 소스 확인).
   둘 다 처리한다.

## TRD와 다른 점

- `AssistantError`를 `llm/errors.py`에 둠 (Phase 1에 core/가 없음). Phase 2에서 `core/`로 이동 검토.
- 콘솔에서 생각 중일 때 "(생각 중…)" 표시 (`on_thinking` 콜백 추가).
- Ctrl+C 대기 중 동작: 확인 질문 대신 "한 번 더 누르면 종료".

## 기본 모델 변경 (사람 확정 대기)

- `app/config.py`, `.env.example`의 기본 `LLM_MODEL`을 `qwen3:4b` → `qwen3:4b-instruct-2507-q4_K_M`로 변경.
  근거: benchmark.md (thinking 전용 qwen3:4b는 응답 15~18초).
- TRD §2 설정 표와 §12 측정 대상은 00_requirements 스테이지에서 갱신해야 한다 (이 스테이지는 TRD 수정 권한 없음).
