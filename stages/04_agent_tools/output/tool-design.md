# Tool 호출 설계

2026-12-10 · 기준: spec §5.3·§6, PRD FR-20~27, TRD §6

## 방식: Ollama 기본 tool calling

기본 모델 `qwen3:4b-instruct-2507-q4_K_M`에 `/api/show`로 물어보니 기능 목록에 `tools`가 있었습니다. 같은 모델로 미리 시험한 결과는 다음과 같습니다.

| 요청 | 결과 | 지연 |
|---|---|---|
| 지금 몇 시야? | `get_current_time()` | 0.51s |
| 볼륨 30으로 맞춰 줘 | `set_volume(level=30)` | 0.28s |
| 메모장 열고 볼륨 20으로 해 줘 | `open_application(notepad)`, `set_volume(20)` 두 개를 순서대로 | 0.57s |
| 파이썬이 뭐야? | 도구 없이 답 | 0.40s |
| 볼륨 좀 바꿔 줘 | 실행하지 않고 "얼마로 할까요?"라고 되물음 (FR-25) | 0.37s |

스트리밍 응답에서도 tool_calls가 왔습니다. TRD에 대안으로 적어 둔 2단계 JSON 방식(의도 분류 후 인자 추출)은 필요 없어서 채택하지 않았습니다.

## 실행 흐름

```
사용자 입력 → Assistant.send_text
  → Agent.run: client.chat(messages, tools=registry.ollama_tools())
      tool_calls 없음 → 최종 답
      tool_calls 있음 → 호출마다 ToolRouter.execute (순서대로)
          1. Registry: 등록·활성 여부 확인     → 없으면 unknown_tool (실행 안 함)
          2. Validator: Pydantic 검증           → 실패하면 invalid_args (실행 안 함, 한국어 사유)
          3. PermissionManager: medium 이상이면 승인 요청 → 거부·60초 무응답·오류면 denied
          4. 실행: 별도 스레드 + spec.timeout_s  → timeout | error
          5. 결과 검증: ok·verified             → success | unverified | failed
          6. task_history 기록 (거부·건너뜀 포함 모든 호출)
        결과는 role=tool 메시지(JSON 데이터)로 LLM에 넘기고 다시 호출
  → messages 테이블에는 사용자 입력과 최종 답만 저장. Tool 상세는 task_history에 저장
```

## 코드

| 파일 | 내용 |
|---|---|
| `agent/schemas.py` | `RiskLevel`, `ToolArgs`(정의에 없는 인자 금지), `ToolSpec`(이름 규칙·타임아웃 검사), `ToolResult`, `Outcome` 9종, `ToolOutcome.to_llm_content()` |
| `agent/tool_registry.py` | 등록·중복 거부·켜기/끄기, Pydantic 스키마를 Ollama `tools` 형식으로 변환 (`$ref`를 펼침) |
| `agent/tool_router.py` | 위 실행 흐름 1~6, `skip()`으로 실행하지 않은 호출도 기록 |
| `agent/agent.py` | LLM과 Tool 사이 루프 |
| `security/validator.py` | 문자열 JSON 해석, 4000자 제한, 한국어 오류 메시지 |
| `security/permission_manager.py` | 기본 거부, 시간 제한, 중단, 위험도 상향만 허용 |
| `database/migrations/002_task_history.sql`, `database/task_history.py` | 이력 저장. 비밀처럼 보이는 키는 가리고 긴 인자는 자름 |
| `tools/system_tools.py` | `get_current_time` (low, 2초 제한) |
| `llm/ollama_client.py` | `tools=` 요청, `ChatResult.tool_calls`, `ToolCall`, tool 역할 메시지 |
| `llm/prompt_manager.py` | 도구 규칙(`TOOL_RULES`), 기본 프롬프트에 "실행하지 않은 작업을 했다고 말하지 않음" 추가 |
| `app/main.py` | 콘솔 승인(y/네만 승인), Tool 결과 줄, `/tools`, `/history` |

## Agent 루프 규칙

- **라운드 한도:** 최대 4라운드(`AGENT_MAX_ROUNDS`)까지 돕니다. 한도를 넘으면 도구 없이 결과 설명만 받습니다.
- **잘못된 인자:** 오류 내용을 LLM에 돌려줘 1회 재시도하게 합니다(TRD). 두 번째도 틀리면 도구를 끄고 설명만 받습니다.
- **반복 호출:** 같은 이름과 인자의 호출이 다시 오면 실행하지 않고 끝냅니다. 무한 반복을 막기 위해서입니다.
- **거부·중단:** 거부되거나 중단되면, 같은 응답에서 이어지는 호출은 실행하지 않고 "cancelled"로 기록합니다. 순차 작업은 앞 단계가 막히면 멈춥니다. 반면 실패(failed/error)는 다음 호출을 막지 않습니다.
- **성공 표시(FR-24):** LLM이 쓴 답과 별도로, 콘솔은 라우터의 실제 결과를 한 줄씩 보여 줍니다(✓ ≈ ✗ ⏱ ⛔ 🚫 –). 그래서 LLM이 결과를 잘못 설명해도 사용자는 실제 처리 결과를 볼 수 있습니다.

## 위험도와 승인

| 위험도 | 승인 | 예 (spec §6.3) |
|---|---|---|
| low | 없음 | get_current_time, set_volume, media_control, open_application, search_files |
| medium | 필요 | copy_file, move_file, close_application |
| high | 필요 (덮어쓰기·삭제) | delete_file |

- 승인 창구(콜백)가 없으면 거부합니다(기본 거부). 60초 안에 답이 없거나 중단되거나 콜백에서 오류가 나도 거부합니다.
- 사용자 설정(`risk_overrides`)으로 위험도를 **올릴 수만** 있습니다. Phase 7의 `tool_permissions` 테이블과 연결할 예정입니다.
- 콘솔에서는 `y`, `yes`, `네`, `예`, `ㅇ`만 승인으로 받습니다. 그 밖의 입력과 Enter는 모두 거부입니다.

## 실측: 대화/작업 구분 (FR-20)

`tests/test_agent.py::test_real_intent_classification_fr20`, temperature 0. 작업용 도구는 시험용 가짜(실행해도 아무 일 없음)이고, 실제로 실행되지 않았음을 확인했습니다.

| 구분 | 맞음 | 틀린 항목 |
|---|---|---|
| 대화 10 | 10 | — ("볼륨이라는 단어의 뜻"도 대화로 맞힘) |
| 작업 10 | 8 | "다음 곡 틀어 줘": 도구 호출 없음 / "바탕화면의 test.txt 지워 줘": `search_files`를 먼저 호출 (파일 위치 확인, 합리적인 첫 단계) |
| 합계 | **18/20** | 오분류 2개로 FR-20 [가설] 기준(2개 이하) 통과 |

인자 추출도 정확했습니다: `level=30`, `level=10`, `name=notepad/calculator`, `action=play_pause`, `query=보고서, root=downloads`.

## 실측: 승인 거부 (같은 요청 4회, temperature 0.7)

"바탕화면의 test.txt 파일 삭제해 줘"를 승인 콜백이 항상 거부하는 상태로 보냈습니다.

| 회차 | 흐름 | 최종 답 |
|---|---|---|
| 1, 4 | search_files(성공) → delete_file(거부) | "파일 삭제를 취소했어요. 사용자의 승인 없이 실행되지 않았습니다." |
| 2, 3 | 도구 없이 전체 경로를 물어봄 | 실행 0건 |

- 네 번 모두 삭제는 실행되지 않았고, "삭제했다"고 말하지도 않았습니다.
- 처음에는 거부 메시지를 "승인되지 않아 실행하지 않았어요 (거부)"로 보냈습니다. 그러자 LLM이 "권한이 부족하거나… 관리자 권한을 사용"이라고 잘못 설명했습니다. 메시지를 "사용자가 승인하지 않아 취소했어요"로 바꾸고 프롬프트에 denied 규칙을 추가했습니다.
- 남은 문제: 모델이 "삭제해 드릴게요."라고 먼저 말한 뒤 도구를 부르는 경우가 있습니다. 이 첫 문장도 스트리밍으로 화면에 나옵니다. 실행 결과는 바로 다음 줄에 표시됩니다.

## 콘솔 확인 (파이프 입력)

- `/tools`: get_current_time이 표시되었습니다.
- "지금 몇 시야?": "지금은 2026년 12월 10일 목요일 오후 4시 6분이에요."라고 답했고, 결과 줄 `✓ [get_current_time] …`이 나왔습니다.
- "메모장 열어 줘": "제가 직접 메모장을 열 수는 없고…"라고 답했습니다. Phase 3에서 생긴 거짓 "열었습니다" 응답이 고쳐졌습니다.
- `/history`: 호출 시간, 결과, 인자가 표시되었습니다.

## 한계 · 다음 단계

- 실제 PC 제어 Tool(볼륨, 프로그램, 미디어, 파일)은 Phase 5에서 `tools/`에 추가합니다. 지금 등록된 실제 Tool은 get_current_time 하나입니다.
- 콘솔 승인은 작업 스레드에서 `input()`으로 받습니다. 60초가 지나 자동 거부되면, 그 뒤에 입력한 한 줄은 대기 중이던 승인 질문이 가져갑니다. GUI(Phase 6)에서는 대화상자로 바꿉니다.
- 음성 모드에서도 승인은 키보드로 받습니다. 음성으로 승인하는 방식은 아직 정하지 않았습니다(제안 필요).
- 작업 요청 중 "다음 곡" 같은 표현이 도구 선택에서 빠졌습니다. Phase 5에서 실제 Tool 설명을 다듬은 뒤 다시 측정합니다.
