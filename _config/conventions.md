# Conventions — 형식 규칙 (Layer 3)

## 코드
- Python 3.11, 가상환경 `.venv`. 실행: `.venv\Scripts\python`.
- 패키지 구조는 spec §9를 따르되, 필요한 모듈만 만든다 (빈 파일 선생성 금지).
- 타입 힌트 사용. 공개 함수에는 한 줄 docstring.
- 설정값은 `app/config.py` 한 곳에서 읽는다 (환경변수 / `.env`). 하드코딩 금지.
- 로깅은 `logging` 모듈. `print`는 콘솔 UI 출력에만. 비밀값·개인정보는 로그 금지.
- 외부 호출(Ollama, 오디오 장치, 브라우저)은 타임아웃과 예외 처리를 둔다.
  실패는 구체적 예외 타입으로 올리고, 사용자에게는 이해하기 쉬운 한국어 메시지로 보여준다.
- 무거운 작업은 UI 스레드에서 실행하지 않는다 (spec §10).
- 의존성은 `requirements.txt`에 버전 고정. 추가 시 이유와 대안을 스테이지 output 문서에 남긴다.

## 테스트
- pytest, `tests/` 아래 `test_<모듈>.py`.
- 실제 Ollama/마이크가 필요한 테스트는 `@pytest.mark.integration`으로 분리. 기본 실행은 단위 테스트만.
- 실행: `.venv\Scripts\python -m pytest -q` / 통합: `-m integration`.

## 문서 산출물 (stages/*/output/)
- Markdown. 파일명은 소문자, 하이픈 또는 밑줄.
- 첫 줄 `# 제목`, 둘째 줄 작성일 `YYYY-MM-DD`.
- 측정값은 실측만. 측정 조건(모델 태그, num_ctx, 전원 모드, 날짜)을 같이 적는다.

## check.md
- 각 스테이지 `output/check.md` 첫 줄: `pass: <근거> (YYYY-MM-DD)` 또는 `fail: <이유> (YYYY-MM-DD)`.
- 둘째 줄부터: 실행한 테스트 명령과 결과 요약, 남은 이슈.

## Git
- 스테이지 완료(check pass) 단위로 커밋. 메시지 접두어 `[NN_stage]`.
- `.env`, `.venv/`, `data/`, `models/`, `.icm/`는 커밋하지 않는다.
