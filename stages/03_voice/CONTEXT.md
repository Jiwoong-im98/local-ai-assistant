# 03_voice — Push-to-Talk 음성 왕복 (마이크 → VAD → STT → LLM → TTS → 재생)

## Inputs
- Reference (every run): ../00_requirements/output/prd.md, ../00_requirements/output/trd.md (이 스테이지 해당 절)
- Working (this run): ../02_conversation_db/output/check.md
- Working (this run): ../01_env_llm/output/benchmark.md
- Reference (every run): ../../_config/conventions.md
- Reference (every run): ../../_config/hardware.md
- Reference (spec): ../../_config/spec.md 의 §5.2, §10, §11.2
- Reference (this stage): references/

## Do NOT load
- stages/04_*, stages/05_*, stages/06_*, stages/07_*, stages/08_*

## Process
1. 엔진 후보 조사(공식 문서): faster-whisper 모델 크기, Silero VAD, 한국어 TTS 후보와 라이선스 → 사람 승인.
2. `voice/microphone.py`(sounddevice), `voice/vad_engine.py`, `voice/stt_engine.py`(CPU INT8부터), `voice/tts_engine.py`, `voice/voice_manager.py`(상태 머신).
3. 콘솔 PTT(키 누름 동안 녹음)로 왕복 동작. TTS 재생 중단 지원.
4. 마이크 없음/장치 오류 처리. 순차 실행 유지.
5. STT 처리시간·오디오 대비 비율, TTS 생성시간, 전체 지연 실측.

## Outputs
- Code: voice/, app/, tests/, requirements.txt
- engine-selection.md -> output/
- voice-benchmark.md -> output/
- check.md -> output/

## Check
- 한국어 발화 → 음성 응답 왕복 성공, 장치 오류 메시지 확인, 지연 실측 기록 시 pass.
