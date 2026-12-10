# Glossary — 용어 (Layer 3)

## 프로젝트 용어
| 용어 | 뜻 |
|---|---|
| Ollama | 로컬 LLM 실행 런타임. REST API(기본 http://localhost:11434) 제공 |
| 양자화(Q4 등) | 가중치 비트 수를 줄여 메모리·속도를 개선한 모델 형식 |
| num_ctx | 모델 컨텍스트 길이. 클수록 KV Cache가 커져 VRAM을 더 씀 |
| KV Cache | 생성 중 이전 토큰의 어텐션 값을 저장하는 메모리 |
| tok/s | 초당 생성 토큰 수 |
| STT / TTS | 음성→텍스트 / 텍스트→음성 |
| VAD | 음성 구간 감지 (Voice Activity Detection) |
| PTT | Push-to-Talk. 버튼을 누르는 동안만 녹음 |
| 바지인 | 사용자 발화 시 TTS 재생을 끊는 기능 |
| Tool | 사전 등록된 Python 함수. LLM은 이름·인자만 고르고 실행은 코드가 한다 |
| Tool Registry | 등록된 Tool 목록과 스키마·위험도 |
| Allowlist | 실행·접근이 허용된 프로그램/경로 목록 |

## ICM 용어
| 용어 | 뜻 |
|---|---|
| Layer 0 | CLAUDE.md — 지도와 규칙 |
| Layer 1 | 루트 CONTEXT.md — 작업을 스테이지로 라우팅 |
| Layer 2 | 스테이지 CONTEXT.md — Inputs / Process / Outputs / Check 계약 |
| Layer 3 | _config/, references/ — 실행마다 변하지 않는 설정 |
| Layer 4 | output/ — 스테이지 문서 산출물. 코드는 Outputs의 `Code:` 경로에 쓴다 |
| check.md | 스테이지 통과 여부 기록. 첫 줄 pass/fail |
