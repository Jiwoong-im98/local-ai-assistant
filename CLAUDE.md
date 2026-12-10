# Local AI Assistant — ICM Workspace, Layer 0 (Where am I?)

로컬 LLM(Ollama) 중심의 Windows 한국어 음성·텍스트 개인 비서를 만드는 저장소.
ICM(Interpretable Context Methodology) 구조를 따른다. 이 파일은 지도와 규칙만 담는다.
기준 명세서: `_config/spec.md` (필요한 절만 읽는다).

## Folder Map

```
local-ai-assistant/
├── CLAUDE.md          Layer 0  지도·규칙 (이 파일)
├── CONTEXT.md         Layer 1  작업 → 스테이지 라우팅
├── _config/           Layer 3  공장 설정 (실행 중 수정 금지)
│   ├── spec.md        기준 명세서 v2.0
│   ├── conventions.md 코드·문서·check 형식 규칙
│   ├── hardware.md    개발 PC 사양 / 실측 환경
│   └── glossary.md    용어
├── _tools/            가드 훅, 스테이지 제어, 측정 스크립트
├── .claude/           훅 설정, 스테이지별 서브에이전트
├── .icm/active_stage  현재 활성 스테이지 (git 제외)
├── stages/NN_name/    CONTEXT.md(계약) · references/ · output/(문서 산출물, check.md)
└── app/ core/ llm/ agent/ voice/ tools/ memory/ database/ gui/ security/ tests/
                       실제 코드 (spec §9). 스테이지가 필요할 때만 만든다
```

## Stage Table (00 = 요구사항, 01~08 = spec §12 Phase 1~8)

PRD·TRD(`stages/00_requirements/output/`)가 명세서보다 구체적인 기준이다. 둘이 충돌하면 차이를 보고한다.

| 번호 | 스테이지 | 완료 기준 | 상태 |
|---|---|---|---|
| 00 | requirements | PRD·TRD 작성, 사람 승인 | 완료 (TRD v0.9) |
| 01 | env_llm | Ollama 모델과 Python에서 대화 + 성능 실측 | 완료 (기본 모델 qwen3:4b-instruct-2507) |
| 02 | conversation_db | 멀티턴 대화와 SQLite 기록 저장 | 완료 |
| 03 | voice | Push-to-Talk 음성 왕복 (VAD·STT·TTS) | 완료 (마이크 실측은 사용자 확인 대기) |
| 04 | agent_tools | 검증된 Tool 호출 (Registry·스키마·권한) | 완료 (FR-20 18/20) |
| 05 | pc_control | 허용된 시스템·미디어 작업 수행 | 완료 (YouTube Music은 검색 화면+미디어 키) |
| 06 | gui | PySide6 GUI에서 대화 및 작업 확인 | 완료 (실제 화면 조작은 사용자 확인 대기) |
| 07 | memory | 설정·기억·이력 조회 | 완료 (실제 화면 조작은 사용자 확인 대기) |
| 08 | release | 보안·최적화·통합 테스트·패키징 | 완료 (exe 2.3GB, 실제 마이크·화면은 사용자 확인 대기) |

## Rules

1. 세션 시작 시 `CONTEXT.md`를 읽고, 각 스테이지의 `output/check.md`로 진행 상태를 파악한다.
2. 스테이지 작업은 그 스테이지 `CONTEXT.md`의 Inputs만 로드하고, Outputs에 적힌 경로에만 쓴다.
3. 앞 스테이지 check.md 첫 줄이 `pass`일 때만 다음 스테이지로 넘어간다.
4. 한 번에 한 스테이지만. 현재 스테이지 범위 밖 기능을 미리 구현하지 않는다.
5. 파일 수정 전 변경 파일과 설계를 짧게 설명하고, 의존성 추가 시 이유와 대안을 말한다.
6. 테스트하지 않은 기능을 완료라고 말하지 않는다. 성능 수치는 실측값만 기록한다.
7. LLM이 만든 코드·셸 명령을 실행하는 기능을 만들지 않는다. Tool Registry + 검증만.
8. 비밀키·개인정보를 코드·로그·git에 넣지 않는다. `.env`는 커밋 금지.
9. 명세서에 없는 기능·기술은 확정하지 말고 먼저 제안한다. 명세와 코드가 충돌하면 차이를 설명한다.
10. `_config/`는 사람이 명시적으로 요청할 때만 수정한다.

## Agents & Hooks

- 스테이지 NN은 서브에이전트 `icm-NN-<name>`(예: `icm-01-env-llm`)에 위임하거나,
  라우터가 직접 할 때는 `python _tools/icm_stage.py set 01_env_llm` 후 작업하고 끝나면 `clear`.
- 활성 스테이지가 있으면 `_tools/icm_guard.py`(PreToolUse 훅)가 계약 위반 읽기/쓰기를 거부한다.
- 활성 스테이지가 없으면 가드는 아무것도 막지 않는다.
- Python 실행은 항상 `.venv\Scripts\python` (3.11). 시스템 기본 `py`는 3.14이므로 쓰지 않는다.
