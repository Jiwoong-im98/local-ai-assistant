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
