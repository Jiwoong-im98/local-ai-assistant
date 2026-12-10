# TRD — Local AI Assistant
2026-12-10

- 문서 버전: 0.9 (Phase 8 출시 점검 반영)
- 기준: `_config/spec.md` v2.0, `prd.md` v0.1
- 상세도: **Phase 1~2 = 구현 수준**, Phase 3~8 = 인터페이스 수준 (각 스테이지 진입 시 구체화)
- 표기: **[제안]** = 명세서에 없는 새 결정. **[확인]** = 설치된 패키지에서 직접 확인한 사실.

---

## 1. 아키텍처

### 1.1 계층과 의존 방향

```
gui (PySide6) ──▶ core ──▶ agent ──▶ llm
     │              │        │
     │              │        └──▶ tools ──▶ security
     │              ├──▶ voice
     │              └──▶ memory ──▶ database
     └── app (진입점, config, 조립)
```

규칙:
- 의존은 화살표 방향으로만. 아래 계층은 위 계층(gui, core)을 import 하지 않는다.
- `gui`는 `core.Assistant`의 공개 메서드와 이벤트만 쓴다. llm/voice/tools를 직접 부르지 않는다.
- 계층 사이에는 Python `Protocol`로 인터페이스를 정의해 테스트에서 가짜(fake)로 바꿀 수 있게 한다 **[제안]**.
- 조립(의존성 주입)은 `app/main.py` 한 곳에서 한다.

### 1.2 Phase별 활성 모듈

| Phase | 새로 만드는 모듈 | 진입점 |
|---|---|---|
| 1 | app/config, llm/ollama_client, llm/prompt_manager, app/main(콘솔) | `python -m app.main` |
| 2 | database/*, memory/conversation, core/assistant | 콘솔 |
| 3 | voice/* | 콘솔 (PTT) |
| 4 | agent/*, security/validator, security/permission_manager, tools/(시험용) | 콘솔 |
| 5 | tools/*, security/allowlist | 콘솔 |
| 6 | gui/*, core/event_bus, core/task_manager | `python -m app.main` (GUI 기본, `--console` 옵션) |
| 7 | memory/long_term_memory, memory/memory_manager | GUI |
| 8 | 패키징 | `LocalAssistant.exe` |

## 2. 설정 (`app/config.py`)

- 우선순위: 환경변수 > `.env` > 기본값. Phase 7부터 사용자 설정(DB `user_settings`)이 일부 항목을 덮어쓴다.
- `.env` 파싱은 표준 라이브러리로 직접 구현(10줄 내외) **[제안]**. 대안: `python-dotenv` 의존성 추가.
- 불변 `@dataclass(frozen=True)` 하나로 노출: `load_config() -> Config`.

| 키 | 기본값 | 설명 |
|---|---|---|
| `OLLAMA_HOST` | `http://localhost:11434` | |
| `LLM_MODEL` | `qwen3:4b-instruct-2507-q4_K_M` | Phase 1 실측으로 확정 (ADR-09) |
| `LLM_NUM_CTX` | `4096` | KV Cache·VRAM 제한 |
| `LLM_THINK` | `false` | Qwen3 thinking 모드. 지연 때문에 기본 끔 **[제안]** |
| `LLM_TEMPERATURE` | `0.7` | 대화용. Tool 선택 시는 0.2 **[제안]** |
| `LLM_KEEP_ALIVE` | `30m` | 모델 메모리 유지 시간 |
| `LLM_CONNECT_TIMEOUT_S` | `3` | 서버 연결 |
| `LLM_READ_TIMEOUT_S` | `120` | 응답 전체 |
| `HISTORY_MAX_TURNS` | `10` | 프롬프트에 넣는 최근 턴 수 |
| `DATA_DIR` | `./data` | DB, 로그 |
| `LOG_LEVEL` | `INFO` | |

## 3. LLM 계층 (Phase 1 상세)

### 3.1 `llm/ollama_client.py`

공식 `ollama` 파이썬 클라이언트 0.6.5 사용 **[확인]**:
`Client(host, **httpx_kwargs).chat(model, messages, *, tools, stream, think, format, options, keep_alive)`.
응답 필드에 `load_duration`, `prompt_eval_count`, `prompt_eval_duration`, `eval_count`, `eval_duration`(ns)이 있어 측정에 바로 쓴다 **[확인]**.

```python
@dataclass
class ChatMessage:
    role: Literal["system", "user", "assistant", "tool"]
    content: str

@dataclass
class ChatStats:
    load_ms: float; prompt_tokens: int; prompt_ms: float
    output_tokens: int; output_ms: float; total_ms: float
    @property
    def tokens_per_s(self) -> float: ...

@dataclass
class ChatResult:
    text: str
    stats: ChatStats | None
    cancelled: bool = False

class LLMClient(Protocol):
    def chat(self, messages: list[ChatMessage], *, on_token: Callable[[str], None] | None = None,
             cancel: threading.Event | None = None) -> ChatResult: ...
    def health(self) -> HealthStatus: ...          # 서버 연결, 모델 설치 여부
    def list_models(self) -> list[str]: ...

class OllamaClient(LLMClient): ...
```

동작:
- `on_token`이 있으면 `stream=True`로 받아 조각마다 호출. 없으면 비스트리밍.
- `cancel`이 set되면 스트림 순회를 멈추고 `ChatResult(cancelled=True)` 반환. 받은 부분 텍스트는 유지.
- `think=Config.LLM_THINK`. thinking이 켜져 있어도 사용자에게는 `message.content`만 보여준다.
- 재시도: 연결 실패는 재시도하지 않고 즉시 예외(사용자가 Ollama를 켜야 함). 5xx는 1회 재시도 **[제안]**.

### 3.2 예외 체계

```
AssistantError                 (사용자에게 보여줄 user_message: str 보유)
└── LLMError
    ├── LLMUnavailableError    서버 연결 실패 (httpx.ConnectError)
    ├── ModelNotFoundError     ResponseError status 404
    ├── LLMTimeoutError        httpx.TimeoutException
    ├── LLMOutOfMemoryError    ResponseError 메시지에 메모리 관련 문구
    └── LLMResponseError       그 외 ResponseError / RequestError
```

| 예외 | 사용자 메시지 (예) |
|---|---|
| LLMUnavailableError | "AI 엔진(Ollama)이 실행 중이 아니에요. Ollama를 켠 뒤 다시 말씀해 주세요." |
| ModelNotFoundError | "모델 'qwen3:4b'가 설치되어 있지 않아요. `ollama pull qwen3:4b`로 설치해 주세요." |
| LLMTimeoutError | "응답이 너무 오래 걸려 중단했어요. 잠시 후 다시 시도해 주세요." |
| LLMOutOfMemoryError | "메모리가 부족해 모델을 실행하지 못했어요. 다른 프로그램을 닫거나 더 작은 모델을 선택해 주세요." |

- 로그에는 예외 타입·상태 코드만 남기고 프롬프트 전문은 DEBUG에서만 기록한다.

### 3.3 `llm/prompt_manager.py`

- 시스템 프롬프트 템플릿 관리. Phase 1은 고정 문자열 1개:
  "당신은 한국어 개인 비서입니다. 항상 한국어 존댓말로 짧고 정확하게 답합니다. 모르면 모른다고 말합니다."
- `build_messages(system, history, user_text, max_turns) -> list[ChatMessage]`
  - 최근 `max_turns`턴(사용자+비서 한 쌍 = 1턴)만 포함. 오래된 것부터 자른다.
  - Phase 2 이후 토큰 추정(문자 수 / 2 **[제안: 한국어 대략치]**)으로 `num_ctx`의 70%를 넘으면 추가로 자른다.
- Phase 4에서 Tool 설명 섹션, Phase 7에서 기억 섹션이 추가된다.

### 3.4 콘솔 UI (`app/main.py`, Phase 1~5)

- 시작 시 `health()` 확인 → 문제 있으면 안내 후 계속 대기(입력 시 재확인).
- 명령: `/exit`, `/reset`(문맥 비움), `/model <name>`, `/stats`(마지막 응답 측정치). Phase 2에서 `/list`, `/load <id>`, `/new`.
- Ctrl+C: 생성 중이면 취소(`cancel.set()`), 대기 중이면 종료 확인.
- 생성은 워커 스레드에서, 메인 스레드는 Ctrl+C 처리 **[제안]**.

## 4. 대화 관리와 저장 (Phase 2 상세)

### 4.1 SQLite

- 표준 `sqlite3`. ORM 없음 **[제안]** (대안: SQLAlchemy — 테이블 수가 적어 불필요).
- 파일: `DATA_DIR/assistant.db`. `PRAGMA journal_mode=WAL; foreign_keys=ON`.
- 연결 하나(`check_same_thread=False`)를 `RLock`으로 보호해 여러 스레드에서 쓴다 (ADR-11). 쓰기는 `core`의 단일 경로로.
- 마이그레이션: `database/migrations/NNN_*.sql` + `schema_version` 테이블. 시작 시 미적용분 순서대로 적용.

### 4.2 스키마 (Phase 2 범위)

```sql
CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);

CREATE TABLE conversations (
  id          INTEGER PRIMARY KEY,
  title       TEXT NOT NULL DEFAULT '새 대화',
  created_at  TEXT NOT NULL,              -- ISO8601 로컬시간+오프셋
  updated_at  TEXT NOT NULL,
  model       TEXT                         -- 마지막 사용 모델
);

CREATE TABLE messages (
  id               INTEGER PRIMARY KEY,
  conversation_id  INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role             TEXT NOT NULL CHECK (role IN ('system','user','assistant','tool')),
  content          TEXT NOT NULL,
  status           TEXT NOT NULL DEFAULT 'ok' CHECK (status IN ('ok','cancelled','error')),
  input_mode       TEXT NOT NULL DEFAULT 'text' CHECK (input_mode IN ('text','voice')),
  created_at       TEXT NOT NULL,
  tokens_in        INTEGER, tokens_out INTEGER, latency_ms INTEGER
);
CREATE INDEX idx_messages_conv ON messages(conversation_id, id);
```

- 제목: 첫 사용자 메시지 앞 30자 **[제안]** (LLM 요약 제목은 Later).
- 취소·오류 응답도 `status`와 함께 저장하되, 다음 프롬프트에는 `ok`만 넣는다.

### 4.3 인터페이스

```python
class ConversationRepository:
    def create(self, model: str | None) -> int
    def list(self, limit: int = 50) -> list[ConversationSummary]
    def get_messages(self, conversation_id: int) -> list[StoredMessage]
    def add_message(self, conversation_id: int, msg: NewMessage) -> int
    def delete(self, conversation_id: int) -> None

class ConversationManager:            # memory/conversation.py
    def start_new(self) -> None        # 대화는 첫 메시지 기록 때 생성 (ADR-12)
    def load(self, conversation_id: int) -> None
    def context_messages(self) -> list[ChatMessage]   # 최근 N턴, status=ok
    def record_user(self, text: str, mode: str) -> None
    def record_assistant(self, result: ChatResult) -> None

class Assistant:                      # core/assistant.py — UI가 쓰는 유일한 창구
    def send_text(self, text: str, on_token, cancel) -> ChatResult
    def new_conversation(self) -> int
    def list_conversations(self) -> list[ConversationSummary]
    def open_conversation(self, conversation_id: int) -> list[StoredMessage]
```

## 5. 음성 (Phase 3, 인터페이스 수준)

### 5.1 파이프라인과 상태

```
IDLE ─PTT down─▶ RECORDING ─PTT up─▶ TRANSCRIBING ─▶ THINKING ─▶ SPEAKING ─▶ IDLE
                     │                    │ (VAD: 무음)            │ (stop)
                     └── 오류 ──▶ ERROR ──┴────────▶ IDLE ◀────────┘
```
- 한 번에 하나의 파이프라인만 (중복 요청 무시). 모든 상태 전이는 이벤트로 발행.

### 5.2 인터페이스
```python
class Recorder(Protocol):      def start(self) -> None; def stop(self) -> AudioClip   # 16kHz mono float32
class VAD(Protocol):           def speech_segments(self, clip: AudioClip) -> list[Segment]
class STT(Protocol):           def transcribe(self, clip: AudioClip) -> Transcript   # text, language, duration_ms
class TTS(Protocol):           def synthesize(self, text: str) -> AudioClip
class Player(Protocol):        def play(self, clip: AudioClip) -> None; def stop(self) -> None
```

### 5.3 엔진 (확정, 근거: `03_voice/output/engine-selection.md`, `voice-benchmark.md`)
| 역할 | 기본 | 대체 | 코드 |
|---|---|---|---|
| 오디오 I/O | sounddevice | — | `voice/microphone.py` |
| VAD | faster-whisper 내장 Silero (ONNX, CPU) | — | `voice/vad_engine.py` |
| STT | faster-whisper large-v3-turbo, GPU int8_float16 | CPU small int8 (DLL 없음·워밍업 90초 초과 시 자동) | `voice/stt_engine.py` |
| TTS | Supertonic 3, 음색 F1, CPU | Windows SAPI Heami (실패 시 자동, 이후 유지) | `voice/tts_engine.py` |

- 응답은 문장 단위로 합성·재생하고 첫 문장부터 말한다 (`voice/speaker.py`). 첫 조각이 20자를 넘으면 쉼표에서 먼저 끊는다.
- 시작 시 preload: STT 로드 → LLM 1토큰 → TTS 1회 합성 (순서는 ADR-15).
- 실측: preload 후 첫 소리 1.3~1.8s (음성 파일 입력, 마이크 미측정).
- 콘솔 PTT: `/v` 입력으로 녹음 시작, Enter로 끝. 누르고 있는 동안 녹음하는 방식은 Phase 6에서 Qt 키 이벤트로.

## 6. Agent / Tool (Phase 4 상세: `04_agent_tools/output/tool-design.md`)

### 6.1 Tool 정의
```python
class RiskLevel(StrEnum): LOW = "low"; MEDIUM = "medium"; HIGH = "high"

@dataclass(frozen=True)
class ToolSpec:
    name: str                      # snake_case, 고유
    description: str               # LLM에 보여줄 한국어 설명
    args_model: type[BaseModel]    # Pydantic v2 — 스키마 생성과 검증에 함께 사용
    risk: RiskLevel
    timeout_s: float
    handler: Callable[[BaseModel], ToolResult]

@dataclass
class ToolResult:
    ok: bool
    verified: bool                 # 실제 결과를 확인했는가 (FR-24)
    message: str                   # 사용자에게 보여줄 요약
    data: dict | None = None
```
- Pydantic은 ollama 클라이언트 의존성으로 이미 설치됨 (2.14.4) **[확인]**.

### 6.2 실행 흐름 (spec §6.1)
```
LLM 응답 (Ollama tool calling: tools=[JSON Schema]) 
 → ToolRouter: 이름이 Registry에 있나?          아니면 거부 + 기록
 → Validator: args_model.model_validate()       실패면 거부 + LLM에 오류 전달(1회 재시도)
 → PermissionManager: risk ≥ MEDIUM 이면 승인 요청 (UI 콜백, 시간 제한 60초 → 자동 거부)
 → 실행 (별도 스레드, timeout_s)
 → ToolResult 검증 → task_history 기록 → LLM이 결과를 자연어로 설명
```
- Tool 결과 텍스트는 "데이터"로만 프롬프트에 넣고, 그 안의 지시는 따르지 않도록 시스템 프롬프트에 명시.
- ~~Tool 선택이 약하면 2단계 JSON 방식~~ → 불필요. Ollama 기본 tool calling으로 FR-20 18/20 실측 (ADR-16).
- 구현 반영: `ToolResult`의 판정은 `Outcome` 9종(success/unverified/failed/error/timeout/unknown_tool/invalid_args/denied/cancelled).
  잘못된 인자는 1회 재시도, 같은 호출 반복·거부·중단 뒤에는 도구를 끄고 설명만 받는다. 최대 4라운드.
- `messages`에는 사용자 입력과 최종 답만 저장하고, Tool 호출은 `task_history`에 저장한다.

## 7. PC 제어 (Phase 5 상세: `05_pc_control/output/tool-list.md`)

| Tool | 위험 | 구현 후보 | 결과 확인 |
|---|---|---|---|
| open_application(name) | low | allowlist의 실행 경로로 `subprocess.Popen` (shell=False) | psutil로 프로세스 확인 |
| close_application(name) | medium | psutil terminate | 프로세스 사라짐 확인 |
| set_volume(level 0–100) / mute | low | pycaw (Windows Core Audio) — Phase 5에서 대안 비교 | 값 다시 읽기 |
| media_control(action) | low | 가상 미디어 키 (Win32 keybd_event / SendInput) | 확인 불가 → verified=False |
| search_files(query, root) | low | allowlist 루트 내 `os.scandir` | 결과 수 |
| copy_file / move_file | medium (덮어쓰기 high) | shutil | 대상 존재 확인 |
| open_url(url) | low | `webbrowser` (http/https만) | — |
| youtube_music_* | low | Playwright 전용 프로필 vs 미디어 키 — 진입 시 결정 | 페이지 상태 |

- allowlist(`security/allowlist.py`): 프로그램 이름 → 절대 경로, 허용 파일 루트 목록. 사용자 설정에서 편집(Phase 7).
- 경로 검증: `Path.resolve()` 후 허용 루트 하위인지 확인 (심볼릭 링크·`..` 우회 방지).
- 구현 반영: 권한 단계 `PERMISSION_LEVEL` 0~3 (`security/policy.py`, ADR-18), 보호 폴더·실행 파일 확장자 차단, 종료는 WM_CLOSE, open_application은 창이 보여야 verified, 덮어쓰기·삭제 미지원. YouTube Music은 검색 화면 열기 + 미디어 키 (ytmusicapi 실측 실패로 C 미채택).

## 8. GUI (Phase 6 상세: `06_gui/output/ui-notes.md`)

- PySide6(-Essentials). 메인 스레드는 UI만. 작업은 `gui/bridge.py`의 Python 데몬 워커 스레드, 결과는 Signal로 (ADR-19). `busy`는 메인 스레드에서만 변경.
- 별도 event_bus 없이 core 콜백(on_token·on_transcript·on_state·`Assistant.tool_listeners`)을 Bridge가 Signal로 변환 → core는 Qt 비의존 (ADR-05 유지).
- 승인 요청: core가 `ApprovalRequest` 이벤트 발행 → GUI 다이얼로그 → `threading.Event`로 응답 전달.
- 이벤트 목록(초안): `state_changed`, `token`, `message_done`, `transcript`, `tool_started`, `tool_finished`, `approval_requested`, `error`.

## 9. 기억·설정 (Phase 7 상세: `07_memory/output/memory-design.md`)

테이블 (`003_memory_settings.sql`, schema version 3):
```sql
user_settings(key PRIMARY KEY, value, updated_at)          -- 허용 키만: llm_model, tts_voice, tts_for_text, window_geometry
memories(id, content 1~300자, source chat|manual, created_at, updated_at, last_used_at, use_count)
tool_permissions(tool_name PRIMARY KEY, enabled 0|1, always_ask 0|1, updated_at)
task_history(...)                                           -- Phase 4 (002)
```
- 초안과 다른 점: `memories.tags/source_message_id` → `source/last_used_at/use_count`, `tool_permissions.risk_override` → `always_ask`(올리기만 가능).
- **권한 단계·허용 폴더는 DB·화면에 저장하지 않는다** (.env 전용). 도구별 제한은 끄기·항상 확인 등 줄이는 방향만.
- 기억 저장은 `remember` 도구(1단계). 이번 사용자 말에 명시 요청 표현이 없거나 민감 정보면 코드에서 거부.
- 기억 검색: 조사 떼기 + 불용어 + 부분 문자열 키워드 매칭, 최대 3개 (ADR-20). 임베딩 검색은 필요성이 확인되면 제안.
- 관련 기억은 이번 사용자 말 뒤에 참고 글로 붙여 LLM 요청에만 쓴다. DB·다음 턴 문맥에는 넣지 않음 (ADR-21).
- `args_json`에는 비밀값을 넣지 않는다 (Tool 인자에 비밀값이 오지 않도록 설계). 기억 내용은 로그에 남기지 않는다.

## 10. 횡단 관심사

### 10.1 로깅
- `logging` + `RotatingFileHandler` → `DATA_DIR/logs/assistant.log` (5MB × 3).
- 형식: `시간 레벨 모듈 메시지`. 사용자 발화·응답 전문은 DEBUG에서만.

### 10.2 동시성 규칙 (spec §10)
- 무거운 작업(LLM, STT, TTS, Tool, 브라우저)은 UI/메인 스레드 밖에서.
- 작업 하나당 `cancel: threading.Event`. 취소는 협조적(각 단계가 확인).
- 같은 종류 작업 중복 실행 방지: `TaskManager`가 실행 중 작업을 추적 (Phase 6). Phase 1~5는 콘솔이 순차라 불필요.
- asyncio는 Playwright 등 필요한 곳에 한정 **[제안]** (spec §3은 asyncio를 후보로 둠).

### 10.3 보안 체크리스트 (spec §6.2)
- `subprocess`는 `shell=False` + allowlist 경로만. `eval`/`exec`/동적 import 금지.
- 모든 Tool 인자 Pydantic 검증. 경로는 resolve 후 루트 검사.
- 위험 작업 승인 전 실행 0건을 테스트로 보장.
- `.env`·DB·로그는 git 제외 (`.gitignore` 반영됨).

## 11. 테스트 전략

| 종류 | 범위 | 실행 |
|---|---|---|
| 단위 | 순수 로직, 가짜 LLM/DB/오디오 | `pytest -q` (기본) |
| 통합 | 실제 Ollama, 실제 SQLite 파일, 실제 마이크 | `pytest -m integration` |
| 수동 | 음성 품질, GUI 반응, 장시간 실행 | 체크리스트를 스테이지 output에 기록 |

Phase 1 필수 테스트:
- 서버 미실행 → `LLMUnavailableError` (가짜 httpx 오류)
- 404 → `ModelNotFoundError`
- 타임아웃 → `LLMTimeoutError`
- 스트리밍 중 cancel → `cancelled=True`, 부분 텍스트 유지
- `build_messages`가 최근 N턴만 남김
- (integration) 실제 모델로 3턴 문맥 유지: 1턴에 이름을 알려주고 3턴에서 물어 맞히는지

## 12. 성능 측정 (Phase 1 `_tools/bench_llm.py`)

- 대상: `qwen3:4b-instruct-2507-q4_K_M`, `qwen3:4b`(thinking 전용), `qwen3:1.7b`, 각각 지원하는 think 모드.
- 모델별 think 지원 값은 `/api/show`의 `thinking.values`로 확인한다 (파이썬 클라이언트에는 이 필드가 없음).
- 절차: 모델 언로드(`keep_alive=0`) → 콜드 요청 1회(load_duration) → 웜 요청 5회 (한국어 프롬프트 5종).
- 수집: Ollama 응답 시간 필드, 첫 토큰 시간(클라이언트 측정), NVML VRAM 사용량, psutil 시스템 RAM, `ollama ps`의 CPU/GPU 분할 비율.
- 기록: 측정 조건(전원 모드, 전원 연결 여부, num_ctx, 날짜) + 결과 표 + 응답 샘플 → `stages/01_env_llm/output/benchmark.md`.

## 13. 의존성

| 패키지 | Phase | 이유 | 대안 |
|---|---|---|---|
| ollama 0.6.5 | 1 | 공식 클라이언트, 스트리밍·tool calling·통계 필드 | httpx로 REST 직접 호출 |
| pytest 9.2 | 1 | spec §3 | unittest |
| psutil 7.2 | 1 | RAM·프로세스 확인 (Phase 5 재사용) | Windows API 직접 |
| nvidia-ml-py 13.615 | 1 | VRAM 측정 | `nvidia-smi` 출력 파싱 |
| (pydantic 2.14, httpx 0.29) | — | ollama가 함께 설치 | — |
| faster-whisper 1.2.1 | 3 | STT + 내장 Silero VAD (별도 silero-vad·torch 불필요) | openai-whisper(torch 필요, 느림) |
| supertonic 1.3.1 | 3 | 한국어 TTS, CPU ONNX, 명료도 CER 1.1% (코드 MIT, 모델 OpenRAIL-M) | Qwen3-TTS(VRAM 부족·9s/문장), Windows SAPI |
| sounddevice 0.5.6, soundfile 0.14 | 3 | 녹음·재생, WAV | pyaudio |
| nvidia-cublas-cu12, nvidia-cudnn-cu12 | 3 | CUDA Toolkit 없이 GPU STT | CUDA Toolkit 설치, 또는 CPU만 |
| pycaw 20260927 / comtypes 1.5 | 5 | 볼륨 제어, 설정 후 값 다시 읽기 (MIT) | comtypes로 COM 직접 작성, nircmd(비권장) |
| playwright | 5 | spec §3 | 미디어 키만 사용 |
| PySide6-Essentials 6.12 | 6 | spec §3 (QtWidgets·QtTest만, Addons 제외) | 전체 PySide6 (수백 MB 추가) |
| pyinstaller | 8 | spec §3 | — |

## 14. 결정 기록 (ADR)

| ID | 결정 | 근거 | 상태 |
|---|---|---|---|
| ADR-01 | GUI·core 단일 프로세스, 외부 서버 없음 | spec §4 | 확정 |
| ADR-02 | STT→LLM→TTS 순차 처리로 시작 | spec §2.2, §5.2 | 확정 |
| ADR-03 | LLM이 만든 코드·셸 실행 금지, Tool Registry만 | spec §6.2 | 확정 |
| ADR-04 | ORM 없이 sqlite3 + SQL 마이그레이션 | 테이블 6개 수준 | 제안 |
| ADR-05 | core는 Qt 비의존, GUI 어댑터가 Signal 변환 | 콘솔·테스트 재사용 | 제안 |
| ADR-06 | Qwen3 thinking 기본 끔 | 음성 지연 (thinking 시 첫 토큰 15~18초 실측) | 확정 |
| ADR-09 | 기본 모델 `qwen3:4b-instruct-2507-q4_K_M` | 첫 토큰 0.04s, 84tok/s, VRAM +2.9GB, 한국어 품질 최상 (01 benchmark.md) | 확정 |
| ADR-11 | SQLite 연결 하나 + RLock | 콘솔·GUI 워커에서 LLM 호출과 기록을 같은 스레드에서 함. 4스레드 동시 쓰기 테스트 통과 | 확정 |
| ADR-12 | 대화는 첫 사용자 메시지 때 생성 | 빈 대화가 목록에 쌓이지 않게 | 확정 |
| ADR-10 | 모델이 지원하지 않는 think 값은 지원 값으로 바꿔 요청, 본문에 섞인 생각은 제거 | `qwen3:4b` 태그는 thinking 전용 | 확정 |
| ADR-07 | Pydantic v2로 Tool 인자 스키마·검증 통일 | 이미 의존성에 포함 | 제안 |
| ADR-08 | `.env` 직접 파싱, python-dotenv 미사용 | 의존성 최소화 | 제안 |
| ADR-13 | STT faster-whisper large-v3-turbo GPU int8_float16, CPU small 대체 | 짧은 명령 0.31s, CER 1.1%, LLM과 합쳐 VRAM 4.2GB (03 engine-selection.md) | 확정 |
| ADR-14 | TTS Supertonic 3 (CPU), Windows Heami 대체. Qwen3-TTS 기각 | 0.8~1.0s/짧은 문장, CER 1.1%. Qwen3-TTS는 LLM과 VRAM 6.06/6.14GB, RTF 2.7 | 확정 |
| ADR-21 | 관련 기억은 시스템 프롬프트가 아니라 사용자 말 뒤에 참고 글로 | 4B 모델이 시스템 프롬프트의 기억을 말로 되풀이하고 도구를 안 부름 (S7 재즈 검색 약 5/10 → 7~9/10) | 확정 |
| ADR-22 | 도구 호출 과정을 messages에 `role='tool'` 행(JSON: 이름·인자·결과)으로 저장하고 문맥에서 tool_call + tool 메시지로 복원 | 사용자 말·최종 답만 저장하면 후속 명령("조금 더 올려줘")에서 도구 없이 '했다'고 답함 0/15 → 15/15. 목록 메시지 수는 user·assistant만 | 확정 |
| ADR-23 | 패키징은 PyInstaller onedir, 모델 미포함, `.env`·`data/`는 exe 옆 | onefile은 실행마다 수 GB 압축 해제. 결과 2.3GB (CUDA DLL 대부분) | 확정 |
| ADR-20 | 기억 검색은 FTS5 대신 파이썬 키워드 매칭 | unicode61은 조사 붙은 말 불일치, trigram은 2글자 단어 검색 불가. 기억 수백 개 이하라 성능 문제 없음 | 확정 |
| ADR-19 | GUI 워커는 Python threading 데몬 스레드 (QRunnable 미사용) | core가 threading 기반, 창 닫은 뒤 QRunnable Signal 오류 확인. 대기 중 QTest.qWait는 GIL 점유로 워커를 굶기므로 테스트에서 쓰지 않음 | 확정 |
| ADR-18 | 권한 단계(0 조회·1 일상·2 파일/종료·3 고위험, 기본 2): 단계 밖 Tool은 등록하지 않음. 보호 폴더·실행 파일은 단계와 무관하게 차단 | 사용자 요청(음성으로 권한 위임 시 깊이 제한) | 확정 |
| ADR-16 | Ollama 기본 tool calling 사용 (2단계 JSON 방식 미채택) | 기본 모델이 `tools`를 지원하고 대화/작업 구분 18/20, 인자 추출 정확 (04 tool-design.md) | 확정 |
| ADR-17 | 승인은 기본 거부 (콜백 없음·60초 무응답·오류 → 거부), 위험도는 올리기만 허용 | FR-23, spec §6.2 | 확정 |
| ADR-15 | GPU STT는 시간 제한 워밍업 후 사용, preload는 STT→LLM→TTS 순서 | DLL 누락 시 GPU 인코딩이 오류 없이 멈춤(평가 중 실측). Whisper 로드 직후 첫 LLM 호출 +2.1s | 확정 |

## 15. 미결 기술 사항

1. ~~기본 모델~~ → ADR-09로 확정
2. ~~한국어 TTS 엔진~~ → ADR-14 (음색은 사용자 청취 후 `TTS_VOICE`로 조정)
3. ~~STT 모델 크기~~ → ADR-13
4. YouTube Music 제어 방식 — C(ytmusicapi) 승인됐으나 실측 0/4로 미채택, A(검색 화면+미디어 키) 유지. 자동 재생은 B(Playwright) 재검토
5. ~~2단계 JSON 방식 전환 여부~~ → ADR-16 (불필요)
6. PTT 전역 단축키 구현 방식 — 콘솔은 `/v`+Enter로 확정, GUI 방식은 Phase 6

## 변경 이력

| 버전 | 날짜 | 내용 |
|---|---|---|
| 0.1 | 2026-12-10 | 초안 |
| 0.3 | 2026-12-10 | Phase 2 반영: ADR-11·12, 문맥 토큰 예산은 memory/conversation.py (02 schema.md) |
| 0.2 | 2026-12-10 | Phase 1 실측 반영: 기본 모델 확정(ADR-09), think 처리(ADR-10), §12 측정 대상 갱신 |
| 0.4 | 2026-12-10 | Phase 3 반영: 음성 엔진 확정 §5.3, ADR-13·14·15, §13 의존성 |
| 0.5 | 2026-12-10 | Phase 4 반영: §6 구현 내용, task_history 생성, ADR-16·17 |
| 0.6 | 2026-12-10 | Phase 5 반영: §7 구현, 권한 단계 ADR-18, pycaw |
| 0.7 | 2026-12-10 | Phase 6 반영: §8 구현, ADR-19, PySide6-Essentials |
| 0.8 | 2026-12-10 | Phase 7 반영: §9 구현, ADR-20·21 |
| 0.9 | 2026-12-10 | Phase 8 반영: ADR-22(도구 기록 저장)·23(패키징), 출시 점검 결과 08 release-report.md |
