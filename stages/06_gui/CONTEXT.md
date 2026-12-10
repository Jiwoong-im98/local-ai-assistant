# 06_gui — PySide6 GUI에서 대화·음성·작업 상태를 다룬다

## Inputs
- Reference (every run): ../00_requirements/output/prd.md, ../00_requirements/output/trd.md (이 스테이지 해당 절)
- Working (this run): ../05_pc_control/output/check.md
- Reference (every run): ../../_config/conventions.md
- Reference (spec): ../../_config/spec.md 의 §7, §10
- Reference (this stage): references/

## Do NOT load
- stages/07_*, stages/08_*

## Process
1. `gui/main_window.py`, `gui/chat_widget.py`, `gui/voice_widget.py`, `gui/task_widget.py`, `gui/settings_widget.py`.
2. LLM·STT·TTS·Tool은 Worker/QThread에서, 결과는 Signal/Slot으로. 취소 버튼.
3. 승인 다이얼로그(위험 작업), 오류 표시, 대화 기록 화면.

## Outputs
- Code: gui/, core/, app/, tests/, requirements.txt
- ui-notes.md -> output/
- check.md -> output/

## Check
- 생성 중에도 창이 반응, 텍스트·음성 대화와 Tool 승인이 GUI에서 동작하면 pass.
