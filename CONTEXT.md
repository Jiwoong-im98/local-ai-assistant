# Routing — Layer 1 (Where do I go?)

## What do you want to do?

| 작업 | 스테이지 / 에이전트 | 먼저 로드 |
|---|---|---|
| 요구사항·설계 정리, PRD/TRD 수정 | 00 / `icm-00-requirements` | stages/00_requirements/CONTEXT.md |
| 개발환경, Ollama 연결, 모델 비교·성능 측정 | 01 / `icm-01-env-llm` | stages/01_env_llm/CONTEXT.md |
| 멀티턴 대화 관리, SQLite 저장·조회 | 02 / `icm-02-conversation-db` | stages/02_conversation_db/CONTEXT.md |
| 마이크, VAD, STT, TTS, Push-to-Talk | 03 / `icm-03-voice` | stages/03_voice/CONTEXT.md |
| Agent, Tool Registry, 인자 검증, 권한·승인 | 04 / `icm-04-agent-tools` | stages/04_agent_tools/CONTEXT.md |
| 프로그램 실행, 볼륨, 미디어, 파일, YouTube Music | 05 / `icm-05-pc-control` | stages/05_pc_control/CONTEXT.md |
| PySide6 화면, 스레드/Signal 연결 | 06 / `icm-06-gui` | stages/06_gui/CONTEXT.md |
| 설정·장기 기억·작업 이력 | 07 / `icm-07-memory` | stages/07_memory/CONTEXT.md |
| 보안 점검, 최적화, 통합 테스트, PyInstaller | 08 / `icm-08-release` | stages/08_release/CONTEXT.md |
| 진행 상태 확인 | 라우터 직접 | stages/*/output/check.md |
| 규칙·명세 변경 | 라우터 직접 | _config/ (사람 요청 시에만) |

버그 수정·작은 변경은 그 코드를 만든 스테이지로 보낸다. 여러 스테이지에 걸치면 번호 순서대로 하나씩.

## Session Start

1. CLAUDE.md로 지도를 확인한다.
2. 각 스테이지 `output/check.md` 첫 줄로 어디까지 왔는지 본다.
3. 위 표에서 스테이지를 고르고, 그 스테이지의 CONTEXT.md만 연다.

## Shared Resources

- _config/spec.md — 기준 명세서 (해당 절만 읽기)
- _config/conventions.md — 코드·문서·check 규칙
- _config/hardware.md — PC 사양과 실측 환경
- _config/glossary.md — 용어
