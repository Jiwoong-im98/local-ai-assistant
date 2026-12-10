# Phase 2 대화 저장 설계
2026-12-10

기준: TRD §4. 이 문서는 실제 구현된 스키마와 TRD와 달라진 점을 기록한다. Phase 7은 이 문서를 Inputs로 읽는다.

## 파일
| 파일 | 역할 |
|---|---|
| `database/db.py` | `Database`(연결·트랜잭션·마이그레이션), `open_database()`, `now_iso()` |
| `database/migrations/001_conversations.sql` | conversations, messages, 인덱스 |
| `database/repositories.py` | `ConversationRepository`, `ConversationSummary`, `StoredMessage`, `NewMessage`, `make_title` |
| `memory/conversation.py` | `ConversationManager` (현재 대화, 문맥 구성, 기록), `complete_turns`, `estimate_tokens` |
| `core/assistant.py` | `Assistant` — UI의 유일한 창구 (send_text, list/open/delete/new) |
| `app/main.py` | 콘솔에 `/new /list /load /show /delete` 추가 |

DB 파일: `DATA_DIR/assistant.db` (기본 `./data/`, git 제외).

## 스키마 (version 1)
```sql
schema_version(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)
conversations(id, title DEFAULT '새 대화', created_at, updated_at, model)
messages(id, conversation_id → conversations ON DELETE CASCADE,
         role CHECK(system|user|assistant|tool), content,
         status CHECK(ok|cancelled|error) DEFAULT ok,
         input_mode CHECK(text|voice) DEFAULT text,
         created_at, tokens_in, tokens_out, latency_ms)
INDEX idx_messages_conv(conversation_id, id)
INDEX idx_conversations_updated(updated_at DESC)
```
- 시간: 로컬 시간 + 오프셋 ISO8601 초 단위 (`2026-12-10T13:08:41+09:00`).
- PRAGMA: `foreign_keys=ON`, `journal_mode=WAL`.

## 마이그레이션 규칙
- `database/migrations/NNN_이름.sql`, 번호 순서대로 적용. 각 파일은 한 트랜잭션 (실패 시 그 파일 전체 롤백).
- 적용된 번호는 `schema_version`에 기록. 이미 적용된 파일은 수정하지 않고 새 번호로 추가한다.
- Phase 4: `002_task_history.sql`, Phase 7: `user_settings`, `memories`, `tool_permissions` (TRD §9).

## 저장·문맥 규칙
- 대화는 **첫 사용자 메시지를 기록할 때** 만든다. 제목 = 첫 메시지 앞 30자.
- 사용자 메시지는 LLM 호출 **전에** 저장 (중간에 죽어도 입력은 남음).
- 응답: 정상 `ok` / 취소 `cancelled`(부분 텍스트) / LLM 오류 `error`(사용자 안내 문구).
- 문맥에는 **user + 바로 뒤 assistant(ok)** 쌍만 넣는다 (`complete_turns`). 취소·오류 턴은 기록만 하고 제외.
- 문맥 제한: 최근 `HISTORY_MAX_TURNS - 1`턴, 그리고 토큰 추정(글자 수 / 2 + 4) 합이 `num_ctx × 0.7 − (시스템 프롬프트 + 새 입력)` 이하가 되도록 오래된 턴부터 뺀다.
- 같은 Assistant에 동시에 두 요청이 오면 두 번째는 `RuntimeError` (spec §10 중복 요청 방지).

## TRD와 달라진 점 (TRD 반영 필요)
1. **연결 하나 + RLock** (TRD §4.1은 "스레드마다 연결"). 콘솔은 워커 스레드에서 LLM과 DB 기록을 함께 하므로,
   `check_same_thread=False` 연결 하나를 잠금으로 보호하는 편이 단순하다. 4스레드 동시 쓰기 테스트 통과.
2. **`ConversationManager.start_new()`는 id를 돌려주지 않는다** (TRD는 `-> int`). 빈 대화가 목록에 쌓이지 않도록
   첫 메시지 때 생성하기 때문.
3. 토큰 예산 계산은 `llm/prompt_manager`가 아니라 `memory/conversation.py`에 있다 (Phase 2에서 llm/ 수정 권한 없음).
4. `AssistantError`는 아직 `llm/errors.py`에 있다 (계약상 `core/` 쓰기는 assistant.py만 허용).
