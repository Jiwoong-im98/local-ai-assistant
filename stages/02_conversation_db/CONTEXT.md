# 02_conversation_db — 멀티턴 대화를 관리하고 SQLite에 저장한다

## Inputs
- Reference (every run): ../00_requirements/output/prd.md, ../00_requirements/output/trd.md (이 스테이지 해당 절)
- Working (this run): ../01_env_llm/output/check.md
- Working (this run): ../01_env_llm/output/plan.md
- Reference (every run): ../../_config/conventions.md
- Reference (spec): ../../_config/spec.md 의 §5.1, §8
- Reference (this stage): references/

## Do NOT load
- stages/03_*, stages/04_*, stages/05_*, stages/06_*, stages/07_*, stages/08_*

## Process
1. 최소 스키마 설계: `conversations`, `messages` (나머지 테이블은 해당 스테이지에서). 마이그레이션 버전 테이블 포함.
2. `database/db.py`(연결·마이그레이션), `database/repositories.py`.
3. `core/assistant.py` 또는 `memory/conversation.py`: 세션 생성, 메시지 저장, 최근 문맥 구성(토큰/턴 제한).
4. 콘솔에서 이전 대화 목록·불러오기 명령 추가.
5. 단위 테스트(임시 DB) + 재실행 후 대화 복원 확인.

## Outputs
- Code: database/, memory/__init__.py, memory/conversation.py, core/__init__.py, core/assistant.py, app/, tests/
- schema.md -> output/
- check.md -> output/

## Check
- 재실행 후 이전 대화를 불러와 이어서 대화 가능, 테스트 통과하면 pass.
