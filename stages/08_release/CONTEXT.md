# 08_release — 보안 점검, 최적화, 통합 테스트, 패키징

## Inputs
- Reference (every run): ../00_requirements/output/prd.md, ../00_requirements/output/trd.md (이 스테이지 해당 절)
- Working (this run): ../07_memory/output/check.md
- Working (this run): ../01_env_llm/output/benchmark.md
- Working (this run): ../03_voice/output/voice-benchmark.md
- Reference (every run): ../../_config/conventions.md
- Reference (spec): ../../_config/spec.md 의 §6.2, §11.4, §15
- Reference (this stage): references/

## Do NOT load
- (없음)

## Process
1. 보안 점검: 임의 코드 실행 경로 없음, 로그 내 민감정보 없음, allowlist 확인.
2. 통합 테스트(spec §11.4) 실행, 장시간 실행 메모리·발열 기록.
3. PyInstaller 패키징, README 설치·실행 방법.
4. spec §15 MVP 체크리스트 점검.

## Outputs
- Code: security/, tests/, README.md, requirements.txt, build/, .gitignore (빌드 설정은 추적·결과물만 제외), voice/tts_engine.py (보안 점검: SAPI 호출 경로·음성 이름 검증), core/assistant.py · memory/conversation.py · database/repositories.py · gui/main_window.py · app/main.py (출시 점검에서 찾은 버그: 대화 기록에 도구 호출 과정 저장), app/config.py (패키지 실행 시 .env·data를 exe 옆에)
- release-report.md -> output/
- check.md -> output/

## Check
- spec §15 체크리스트 전 항목 충족 시 pass.
