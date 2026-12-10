# 04_agent_tools — Agent와 Tool Registry로 검증된 Tool을 호출한다

## Inputs
- Reference (every run): ../00_requirements/output/prd.md, ../00_requirements/output/trd.md (이 스테이지 해당 절)
- Working (this run): ../03_voice/output/check.md
- Reference (every run): ../../_config/conventions.md
- Reference (spec): ../../_config/spec.md 의 §5.3, §6, §11.1
- Reference (this stage): references/

## Do NOT load
- stages/05_*, stages/06_*, stages/07_*, stages/08_*

## Process
1. Tool 정의 형식: 이름, 설명, Pydantic 인자 모델, 위험도(low/medium/high), 타임아웃.
2. `agent/tool_registry.py`, `agent/schemas.py`, `agent/tool_router.py`, `agent/agent.py` (Ollama tool calling).
3. `security/validator.py`, `security/permission_manager.py`: 미등록 Tool 거부, 인자 검증, medium 이상 승인 요청.
4. 결과 검증 후에만 성공 보고. 실패 원인 안내.
5. 무해한 시험용 Tool(예: 현재 시각)로 전체 흐름 테스트. 잘못된 이름·인자 거부 테스트.

## Outputs
- Code: agent/, security/, tools/, core/, tests/, llm/ (tool calling 지원), database/ (task_history, FR-27), app/ (콘솔 승인·표시)
- tool-design.md -> output/
- check.md -> output/

## Check
- 정상 호출·미등록 거부·잘못된 인자 거부·승인 전 미실행 테스트 통과 시 pass.
