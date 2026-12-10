pass: 단위·통합 테스트 통과, 콘솔 3턴 문맥 유지, Ollama 미실행 안내, 3개 모델 실측 기록 (2026-12-10)

## 실행한 검증
- `.venv\Scripts\python -m pytest -q` → 35 passed, 4 skipped(integration)
- `pytest -m integration` (LLM_MODEL=qwen3:4b-instruct-2507-q4_K_M) → 4 passed
  - 서버 미실행 → LLMUnavailableError / 없는 모델 → ModelNotFoundError
  - 실제 모델 3턴 문맥 유지 (이름·과일 기억) / thinking 전용 모델 본문에 `</think>` 없음
- 콘솔 수동 확인 (파이프 입력):
  - instruct 모델 3턴: 이름·색 기억, 응답 0.3초
  - qwen3:4b: "(생각 중…) 2" — 생각 과정이 본문에 섞이지 않음, 7.3초
  - OLLAMA_HOST=닫힌 포트: 시작·입력 시 한국어 안내 후 계속 실행
  - 없는 모델: 설치 명령과 설치된 모델 목록 안내
- 벤치마크: benchmark.md (qwen3:4b-instruct-2507, qwen3:4b, qwen3:1.7b × think on/off)

## 확인하지 못한 것
- Ctrl+C 생성 취소: 단위 테스트(cancel 이벤트)로만 확인. 실제 콘솔에서 키 입력으로는 미확인 → 사람이 한 번 확인 필요.
- Ollama 프로세스를 실제로 껐다 켜는 복구(NFR-11): 닫힌 포트로만 시뮬레이션.
- 장시간(30분) 실행·발열 (NFR-07): Phase 8 범위.

## 사람 결정 대기
1. 기본 모델 `qwen3:4b-instruct-2507-q4_K_M` 확정 여부 (코드 기본값은 이미 변경, plan.md 참고)
2. TRD §2·§12 갱신 (00_requirements 스테이지)
