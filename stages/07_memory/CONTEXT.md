# 07_memory — 사용자 설정, 장기 기억, 작업 이력

## Inputs
- Reference (every run): ../00_requirements/output/prd.md, ../00_requirements/output/trd.md (이 스테이지 해당 절)
- Working (this run): ../06_gui/output/check.md
- Working (this run): ../02_conversation_db/output/schema.md
- Reference (every run): ../../_config/conventions.md
- Reference (spec): ../../_config/spec.md 의 §5.6, §8
- Reference (this stage): references/

## Do NOT load
- stages/08_*

## Process
1. 테이블 추가: `user_settings`, `memories`, `task_history`, `tool_permissions` (마이그레이션).
2. `memory/long_term_memory.py`, `memory/memory_manager.py`: 명시 저장만, 필요한 기억만 검색해 프롬프트에 넣기.
3. 기억 조회·수정·삭제 GUI, 작업 이력 화면, 설정 복원.

## Outputs
- Code: memory/, database/, gui/, core/, tests/, app/ (조립·설정 복원), security/policy.py (remember 도구 권한 단계), agent/tool_registry.py (꺼진 도구도 조회)
- memory-design.md -> output/
- check.md -> output/

## Check
- 재실행 후 설정 복원, 기억 CRUD, 작업 이력 조회 동작 시 pass.
