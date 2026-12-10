# _tools

AI가 필요 없는 기계적 작업용 스크립트. 스테이지 CONTEXT.md의 Process에서 호출한다.

| 파일 | 역할 |
|---|---|
| icm_guard.py | PreToolUse 훅. 활성 스테이지 계약(Inputs / Do NOT load / Outputs의 Code 경로)으로 읽기·쓰기·Bash 검사 |
| icm_stage.py | 활성 스테이지 수동 제어 (`show` / `set <stage>` / `clear`) |
| bench_llm.py | (01에서 생성) 모델별 속도·메모리 실측 |
