# 01_env_llm — 개발 환경을 만들고 Python에서 로컬 LLM과 대화한다

## Inputs
- Reference (every run): ../00_requirements/output/prd.md, ../00_requirements/output/trd.md (이 스테이지 해당 절)
- Reference (every run): ../../_config/conventions.md
- Reference (every run): ../../_config/hardware.md
- Reference (spec): ../../_config/spec.md 의 §2, §3, §12 Phase 1
- Reference (this stage): references/

## Do NOT load
- stages/02_*, stages/03_*, stages/04_*, stages/05_*, stages/06_*, stages/07_*, stages/08_*

## Process
1. `py -3.11 -m venv .venv` → `ollama`, `pytest`, `psutil`, `nvidia-ml-py` 설치, `requirements.txt` 버전 고정.
2. `.gitignore`, `.env.example`, `app/config.py` (OLLAMA_HOST, LLM_MODEL, LLM_NUM_CTX=4096, 타임아웃).
3. `llm/ollama_client.py`: chat(스트리밍/비스트리밍), 서버 미실행·모델 없음·타임아웃을 구분한 예외.
4. `app/main.py`: 콘솔 멀티턴 대화. 최근 N턴만 유지(메모리 내). `/exit`, `/reset`. Ctrl+C로 생성 취소.
5. `tests/test_ollama_client.py`: 오류 처리 단위 테스트(모의 객체) + 멀티턴 문맥 integration 테스트.
6. 모델 받기: `qwen3:4b`, `qwen3:1.7b`.
7. `_tools/bench_llm.py`: 모델별 로딩 시간, 프롬프트 처리 속도, tok/s, VRAM/RAM, thinking on/off 비교.
   같은 한국어 프롬프트 세트로 품질도 간단히 비교한다.
8. 결과로 기본 모델을 추천하고(확정은 사람), check를 쓴다.

## Outputs
- Code: .gitignore, .env.example, requirements.txt, README.md
- Code: app/, llm/, tests/
- Code: _tools/bench_llm.py
- plan.md -> output/  (구현 설계, 의존성 선택 이유와 대안)
- benchmark.md -> output/  (실측 표, 측정 조건, 추천 모델)
- check.md -> output/

## Check
- `pytest -q` 통과, `-m integration`이 실제 Ollama에서 통과.
- 콘솔에서 3턴 이상 한국어 대화가 문맥을 유지함을 확인.
- Ollama를 끈 상태에서 사람이 읽을 수 있는 오류 메시지 출력.
- benchmark.md에 두 모델 이상의 실측값이 있으면 pass.
