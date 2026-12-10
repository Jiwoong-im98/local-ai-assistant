# GUI 설계 노트

2026-12-10 · 기준: spec §7·§10, PRD FR-60~65, TRD §8

실행: `.venv\Scripts\python -m app.gui_main` (콘솔은 `python -m app.main`)

## 화면

| 영역 | 내용 | FR |
|---|---|---|
| 왼쪽 | 대화 기록 목록(제목·시각·메시지 수), 새 대화, 삭제(확인 창) | FR-64 |
| 대화 탭 | 말풍선(나/비서/도구 결과/오류/안내), 스트리밍, 입력창(Enter 보내기, Shift+Enter 줄바꿈), 보내기·**중단** 버튼 | FR-60, FR-03 |
| 대화 탭 아래 | 🎙 **누르고 말하기**(F9를 누르고 있어도 됨), 상태(대기·녹음 중·인식 중·생각 중·말하는 중·오류), 마이크 이름 | FR-61 |
| 작업 이력 탭 | 현재 작업(승인 대기 포함), 도구 실행 이력 표(시각·도구·결과·승인·인자·내용) | FR-62, FR-65 |
| 설정 탭 | LLM 모델(설치된 목록), TTS 음색(F1~M5), 텍스트 응답 읽기, 음성 인식 장치, 권한 단계, 허용 폴더·프로그램 | FR-63 |
| 상태 표시줄 | AI 상태, 음성 엔진(예: `인식 cuda:large-v3-turbo · 합성 supertonic`) | |
| 승인 창 | 위험도, 작업 요약(평문 표시), 남은 시간. **기본 버튼은 '취소'**(Enter를 눌러도 취소), 60초가 지나면 자동 취소 | FR-23, FR-62 |

## 캐릭터 '고라(GORA)'

사용자가 준 캐릭터 시트(`references/gora_sheet.png`)에서 표정을 잘라 `gui/assets/gora/`에 두고, `gui/character.py`가 상태에 맞춰 바꿉니다.

| 상황 | 표정 | 고라의 말 |
|---|---|---|
| 대기 | 기본 | 무엇을 도와드릴까요? |
| 음성 모델 준비 중 | 졸려요 | 귀를 깨우는 중이에요… |
| 녹음 중 | 듣는 중 | 듣고 있어요… |
| 인식 중 · 생각 중 | 생각중 | 생각 중이에요… |
| 말하는 중 | 기뻐요 | 말하는 중! |
| 승인 대기 | 궁금해요 | 이거 해도 될까요? |
| Tool 성공 / 확인 불가 / 거부 / 시간 초과 | 응원 / 궁금 / 슬퍼요 / 놀람 (2.5초) | 해냈어요! / 확인해 주세요 / 안 할게요 |
| 오류 · 음성 사용 불가 | 슬퍼요 | 앗, 문제가 생겼어요. |
| 3분 동안 아무 일 없음 | 졸려요 | 불러 주시면 일어날게요 (입력하거나 말하면 깸) |

- 화면: 대화 탭 오른쪽에 큰 얼굴, 이름, 한 줄 말풍선. 비서 말풍선 옆에는 작은 아바타. 창 아이콘은 시트의 앱 아이콘. 색은 시트에 맞춘 크림·브라운·연두.
- 영웅 이미지(hero.png)는 시트의 배너·말풍선과 겹치는 부분을 배경색으로 덮었습니다. 지금은 쓰지 않고, 나중에 시작 화면용으로 둡니다.
- 말풍선 너비는 대화 영역 너비의 78%를 넘지 않고, 가로 스크롤은 생기지 않습니다.
- LLM 시스템 프롬프트의 이름은 아직 바꾸지 않았습니다(제안: "당신은 고라입니다"). 화면에서만 고라입니다.

## 스레드 구조 (spec §10)

```
메인 스레드 (Qt) ── 화면만 그림
   │  Bridge.run_turn(fn) / run_job(tag, fn)
   ▼
워커 스레드 (Python threading, 데몬) ── Assistant.send_text / VoiceManager.process / preload / list_models
   │  콜백에서 Signal.emit (token, tool_outcome, transcript, voice_state, approval_requested)
   ▼
메인 스레드에서 Slot 실행 → 화면 갱신
```

- **busy 처리:** `busy`는 메인 스레드에서만 바꿉니다. 처음엔 워커가 끝나는 순간 `busy=False`로 바꿨는데, 화면 정리가 끝나기 전에 다음 요청이 들어갈 수 있는 경쟁 상태가 테스트에서 드러났습니다. 지금은 내부 Signal로 메인 스레드에 넘겨서 바꿉니다.
- **승인:** 워커가 `approval_requested(PendingApproval)`를 보내고 `threading.Event`에서 기다립니다. 메인 스레드는 다이얼로그를 띄우고, 답이 나오면 Event를 세웁니다.
- **음성 Tool 결과:** `VoiceManager`는 `on_tool`을 넘기지 않습니다. 그래서 `Assistant.tool_listeners`에 등록해, 음성 턴의 Tool 결과도 화면에 바로 보이게 했습니다.
- **QRunnable 대신 Python 스레드:** core가 이미 threading 기반이고, 창을 닫은 뒤 끝난 QRunnable이 Signal을 보내면 `RuntimeError: Signal source has been deleted`가 나는 것을 확인했기 때문입니다.

## HUD 개편 1차 (2026-12-10, 화면정의서 v0.3)

사용자 요청("자비스 같은 화려한 인터페이스", 글꼴 정리). 기능·Signal 연결·안전장치는 그대로 두고 겉모습과 배치만 바꿨다. 새 의존성 없음.

| 파일 | 내용 |
|---|---|
| `gui/theme.py` (새) | 색·상태 색·글꼴 묶음, 앱 전체 스타일시트·팔레트 (`theme.apply(app)`, 대화 상자에도 적용) |
| `gui/hud.py` (새) | `HudBackground`(격자), `HudPanel`(모서리 잘림·브래킷·제목), `ReactorCore`(QPainter 고리 애니메이션 30fps, 최소화 시 멈춤), `HudHeader`(시계·CPU·RAM·GPU 계기, psutil·NVML), `Readout` |
| `gui/character.py` | CharacterPanel이 리액터 코어 안에 표정을 그림. API(set_state·flash·wake·mood·says)는 그대로 |
| `gui/main_window.py` | 헤더 + [대화 기록 | 탭 | 고라 코어] 3단. 코어 패널은 모든 탭에서 보임. 좁은 창에서 패널 숨김 |
| `chat_widget.py` · `voice_widget.py` · `approval_dialog.py` 등 | 말풍선 HUD 스타일(강조 막대), 둥근 발광 PTT 버튼, 승인 창 주황 경고 |

| 실측 | 결과 |
|---|---|
| 애니메이션 CPU (오프스크린, 1320×820) | 대기 2.5%, 생각 중 4.1% (CPU 한 코어 기준) |
| 최소 창 크기 | 약 560px 너비까지 줄어듦 (1100 미만 코어 패널·GPU 계기, 860 미만 대화 기록 숨김) |
| 테스트 | GUI 21개 통과 (CharacterPanel·레이아웃 테스트 그대로) |

![HUD 대화](screenshot_hud_chat.png)

남은 것: 실제 소리 크기에 반응하는 파형(음성 모듈에서 레벨을 받아야 함), 테두리 없는 창·트레이(FR-66 Later). 실제 화면(DPI 배율, 실제 GPU 렌더링)에서의 모양은 사용자 확인 대기.

## 실측 · 발견

| 항목 | 결과 |
|---|---|
| 생성 중 반응성 | 1.2초 생성 동안 20ms 타이머가 계속 돎 (최대 간격 < 0.3s) |
| 실제 GUI (오프스크린, 실제 Ollama·Whisper GPU·Supertonic) | 음성 준비 11.4s, 텍스트 "지금 몇 시야?" → get_current_time ✓, 음성 질문 → 인식 0.3s · 첫 소리 1.4~1.8s |
| **실험 하네스 함정** | 처음 실제 GUI 실행에서 GPU 초기화가 90초 제한을 넘겨 CPU로 전환됨. 원인은 **내 시험 스크립트의 `QTest.qWait()`가 GIL을 잡고 기다려 모델 로딩 스레드를 굶긴 것**. `app.exec()`나 `processEvents()+sleep`에서는 5초에 GPU 준비 완료. QThreadPool 때문이 아님을 단계별로 확인함 (Qt 없음 / Qt+메인 / Qt+워커+exec / Qt+워커+qWait). GUI 테스트의 대기도 `processEvents + time.sleep`으로 바꿈 |
| 말풍선 너비 | 줄바꿈 QLabel은 너비를 아주 좁게 잡는 Qt 특성이 있음 → 글 길이로 최소 너비를 정함(최대 620px). 스타일시트 글꼴 크기는 너비 계산에 안 잡혀서 코드로 글꼴을 지정 |

## 지금 범위 밖 (다음 단계)

- 설정 저장(재시작 후 유지): Phase 7, FR-50. 지금은 실행 중에만 바뀌고 `.env`가 기본값입니다.
- 허용 폴더·권한 단계 편집 화면: Phase 7. 지금은 `.env`에서만 바꿀 수 있고, 화면에는 표시만 합니다.
- 기억 관리 화면: Phase 7 (FR-52).
- 트레이 상주, 창이 비활성일 때도 동작하는 전역 단축키: FR-66 Later. F9는 창이 활성일 때만 동작합니다.
- 음성으로 승인하기: 제안 단계. 지금은 승인 창에서 클릭이나 키보드로만 승인합니다.
