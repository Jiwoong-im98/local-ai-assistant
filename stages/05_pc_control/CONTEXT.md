# 05_pc_control — 허용된 PC·미디어·웹 작업을 Tool로 수행한다

## Inputs
- Reference (every run): ../00_requirements/output/prd.md, ../00_requirements/output/trd.md (이 스테이지 해당 절)
- Working (this run): ../04_agent_tools/output/check.md
- Working (this run): ../04_agent_tools/output/tool-design.md
- Reference (every run): ../../_config/conventions.md
- Reference (spec): ../../_config/spec.md 의 §5.4, §5.5, §6.3, §11.3
- Reference (this stage): references/

## Do NOT load
- stages/06_*, stages/07_*, stages/08_*

## Process
1. `security/allowlist.py`: 실행 허용 프로그램, 허용 루트 경로.
2. `tools/system.py`(프로그램 실행/종료), `tools/volume.py`, 미디어 키, `tools/file_manager.py`(검색·복사·이동), `tools/browser.py`.
3. YouTube Music: Playwright vs 미디어 세션 방식 비교 후 사람 승인 → `tools/music.py`.
4. 실행 결과를 실제로 확인(프로세스 존재, 볼륨 값 등). 확인 불가면 "확인 불가"로 보고.

## Outputs
- Code: tools/, security/, tests/, requirements.txt, app/ (allowlist 설정 연결)
- tool-list.md -> output/
- check.md -> output/

## Check
- 최소 프로그램 실행·볼륨·미디어 제어 동작, 허용 경로 밖 차단·위험 작업 승인 테스트 통과 시 pass.
