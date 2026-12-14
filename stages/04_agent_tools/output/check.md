pass: 정상 호출·미등록 거부·잘못된 인자 거부·승인 전 미실행 테스트 통과 (단위 122, 통합 12). FR-20 실측 18/20

# 04_agent_tools 점검

2026-12-10

## Check 항목

| 항목 | 결과 | 근거 (tests/test_agent.py) |
|---|---|---|
| 정상 호출 | 통과 | `test_router_success_is_recorded`, `test_agent_single_tool_then_answer`, `test_agent_sequential_tools_in_order`, 실제 LLM `test_real_time_question_uses_tool` |
| 미등록 Tool 거부 | 통과 | `test_router_unknown_tool_not_executed_but_recorded`, `test_agent_unknown_tool_reported_to_llm`: 실행 0건, 이력 기록 |
| 잘못된 인자 거부 | 통과 | `test_validator_rejects` 8가지(볼륨 150·-1·누락·문자열·추가 인자·잘못된 JSON·리스트·숫자), `test_router_invalid_args_not_executed`, `test_agent_invalid_args_one_retry_then_stops` |
| 승인 전 미실행 | 통과 | `test_router_high_risk_denied_before_execution`, `..._without_approver_denied`, `test_permission_yes_no_error_timeout`, `test_agent_denial_skips_following_calls`, 실제 LLM `test_real_denied_delete_is_not_executed_and_not_claimed` |

## PRD 요구사항

| FR | 결과 |
|---|---|
| FR-20 대화/작업 구분 | 18/20 (기준: 오분류 2개 이하) |
| FR-21 등록된 Tool만 | 통과 |
| FR-22 인자 스키마 검증 | 통과 |
| FR-23 위험도별 승인 | 통과. 거부하면 "취소했어요" |
| FR-24 결과 검증 후 보고 | 통과. ok와 verified가 모두 참일 때만 success. 콘솔은 실제 결과를 따로 한 줄씩 표시 |
| FR-25 모호하면 되묻기 | 확인됨 ("볼륨 좀 바꿔 줘" → 값을 물음, 삭제 경로를 물음) |
| FR-26 순차 실행 | 통과 (가짜 LLM). 실제 LLM도 두 호출을 생성함 (tool-design.md) |
| FR-27 실행 이력 | 통과. 거부·건너뜀 포함, 비밀처럼 보이는 키는 가림 |

## 테스트

- 단위 테스트 122 passed, 12 skipped. 이 중 test_agent.py가 42개이고, 기존 test_database의 마이그레이션 기대값을 [1, 2]로 고쳤습니다.
- 통합 테스트 12 passed (`-m integration`, 실제 Ollama 사용). Phase 1~3의 9개와 Phase 4의 3개입니다.

## 사용자 확인 대기

- [ ] 실제 콘솔에서 승인 프롬프트를 확인해야 합니다. 지금은 medium 이상 실제 Tool이 없어서 Phase 5에서 파일·종료 Tool과 함께 확인합니다.
- [ ] (Phase 1~3에서 이어짐) Ctrl+C, 한글 입력, 마이크 `/v`, 음색 청취

## 알려진 한계

- tool-design.md의 "한계 · 다음 단계"에 정리했습니다.
  - 콘솔 승인이 시간 초과된 뒤 입력한 한 줄은 대기 중이던 승인 질문이 가져갑니다.
  - 음성으로 승인하는 방식은 아직 없습니다.
  - "다음 곡"이 도구 선택에서 빠졌습니다.

## 도구 추가 (2026-12-14, 사용자 요청): 날씨·웹 검색·타이머·알람·클립보드·시스템 정보·화면 글자 읽기
- 새 도구 10개 (권한 단계: security/policy.py)
  - 0단계: get_system_info, get_weather(Open-Meteo, 키 없음), web_search(DuckDuckGo HTML, 키 없음), list_timers
  - 1단계: set_timer, set_alarm(24시간 안), cancel_timer, read_clipboard, copy_to_clipboard
  - 2단계 + 매번 승인: read_screen_text (Windows 내장 한국어 OCR, 새 패키지 없음)
- 개인정보 가리기 security/redact.py: 주민번호·카드(Luhn)·전화·이메일·계좌·여권·비밀번호 줄·API 키 → [종류]. 날짜·가격·시각은 그대로.
  클립보드·화면 글자는 가린 뒤에만 LLM에 넘김. 내용은 로그에 안 남김. 화면 그림은 파일로 저장하지 않음(PowerShell 메모리 안).
- 인터넷: 검색어·도시 이름만 나감. 결과는 unverified로 표시, 결과 속 지시는 따르지 않음(TOOL_RULES).
- 타이머는 앱 안에서만 (끄면 사라짐). 울리면 Assistant.timers.listeners로 알림 (콘솔 출력, GUI는 06에서 연결).
- **LLM_NUM_CTX 4096 → 8192**: 도구 23개 스키마로 첫 요청이 5212토큰이 되어 4096 초과 오류(실측). VRAM 2.9 → 3.3GB (+0.4GB, ollama ps 실측).
- 보조 규칙 tools/intents.py (모델이 도구를 안 골랐을 때만): 음악, 'N분 뒤 알려줘', 시스템 정보, 클립보드 읽기, 화면 읽기, '…검색해줘'.
  실측: 모델이 '10분 뒤에 알려줘'에 도구 없이 "설정했어요"라고 거짓 완료한 적 있음 → 규칙으로 막음.
- 실측 (qwen3 4B, 19문장: 새 도구 15 + 기존 4): 16/19 → 18/19 → 19/19, 19/19 (2회 연속). 날씨·검색은 실제 인터넷.
- OCR 실측: 그림 속 한국어 4줄 0.7초, 개인정보 4종 가림. 테스트 331 통과.
- [ ] 사용자 확인: 실제 화면에서 '화면에 뭐라고 써 있어?' (승인 창 → 읽기), 실제 클립보드 요약

## exe 실측에서 나온 문제 수정 (2026-12-14)
- 날짜 착각: 모델이 오늘 날짜를 몰라 검색 결과를 받고도 "2025 노벨상은 아직 발표 안 됨", "2026년 이슈는 모름"이라고 답함.
  → 시스템 프롬프트 끝에 오늘 날짜(시각은 빼서 하루 동안 프롬프트 캐시 유지) + "검색 결과가 학습 지식보다 최신" 규칙.
- 최근 일 질문을 검색 없이 답하거나, 검색하지 않고 "검색해 보니"라고 말함 → 보조 규칙(올해·요즘·시세·누가 받았어·N년 이슈 → web_search,
  나이·요일·날씨·내 기억 등은 제외).
- 실측: 최근 일 4문장 + 일반 2문장 6/6 × 2회 (수정 전 2/4). 기존 19문장 19/19 유지. 테스트 345 통과.
- 의미 기반 기억 검색 기본 끔 (자세한 이유: 07 check.md). MEMORY_EMBED_MODEL 기본값 "".

## 질문에 맞는 도구 묶음만 보내기 (2026-12-14, 사용자 요청)
- agent/tool_selector.py: 사용자 말의 단어로 묶음(media·web·timer·clip·app·files·basic)을 고르고, 기본 도구(시각·시스템 정보·기억)는 항상 포함.
  바로 앞 턴에서 쓴 도구 묶음은 유지(이어지는 말). 아무 묶음도 안 걸리면 전체 도구(예전과 같음). 보조 규칙의 도구는 항상 포함.
- 측정 먼저: 속도 이득은 없음 — Ollama가 도구 설명을 캐시해 전체 23개여도 첫 응답 0.08초. 목적은 정확도.
- 실측 (보조 규칙 끔, 20문장 × 2회): 전체 도구 16/20·14/20 → 맞는 묶음만 19/20·19/20.
- 전체 흐름 실측 (묶음 + 보조 규칙): 기존 19문장 19/19 × 2, 최근 일 6/6, 이어지는 말 3대화 6/6 ('10만 더 올려줘', '그거 취소해줘', '부산은?').
- 테스트 15개 추가 (test_tool_selector.py), 전체 360 통과.

## 남은 문제 정리 (2026-12-14, v1.0 기준 ③)
- "크롬에서 유튜브 뮤직으로 ○○ 틀어줘" → 모델이 크롬을 먼저 열어(3/3) 창이 두 번 뜸. 재생 요청에 브라우저 이름만 있으면 프로그램 실행 도구를 빼서 보냄
  → open_youtube_music 바로 호출 3/3 (엣지도 확인). '메모장 열고 노래 틀어줘'처럼 다른 프로그램이 있으면 그대로.
- 웹 검색 결과 줄마다 (출처: 사이트) 표시, 답 끝에 출처 사이트 이름을 붙이라는 규칙.
- 화면 글자 읽기: 가린 글을 사용자에게 먼저 보여 주고 '보낼까요?' 한 번 더 승인 (이름·주소 같은 자동으로 못 가리는 개인정보 대비).
  취소하면 모델에는 "보내지 않기로 했다"만 전달. 1500자 넘으면 앞부분만 보여 줌.
- 테스트 370 통과.
