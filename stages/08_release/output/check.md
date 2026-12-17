pass: spec §15 MVP 14개 항목 충족, 보안 테스트·통합(§11.4)·12분 장시간 실행·exe 실행 확인 (단위 252, 통합 24). 실제 마이크·화면 조작은 사용자 확인 대기 (2026-12-10)

# 08_release 점검

2026-12-10

## Check 항목

| 항목 | 결과 | 근거 |
|---|---|---|
| 보안 점검 | 통과 | `tests/test_security.py` 10개. 점검 중 SAPI 음성 이름 검증·PowerShell 절대 경로 2건 수정 |
| 통합 테스트 (§11.4) | 통과 | `tests/test_e2e.py` 5개: 음성 프로그램 실행, 음성 음악 검색, 멀티턴 후속 명령, 인터넷 없음, Ollama 재시작 복구 |
| 장시간 메모리·발열 | 통과 | 12분 574턴, 오류 0, 앱 RSS 1228→1229MB, GPU 최고 84°C (`soak.csv`) |
| 패키징 | 통과 | `build/build.ps1` → `dist\Gora\Gora.exe` 2.3GB, 실행·GPU STT·TTS 로드 확인 |
| README | 통과 | 설치·실행·빌드·테스트·장시간 측정 |
| spec §15 | 14/14 | release-report.md 6절 |

## 출시 점검에서 고친 버그

- 대화 기록에 도구 호출 과정이 없어 후속 명령("조금 더 올려줘")에서 도구 없이 "했다"고 답함 0/15 → 도구 기록 저장·복원 후 15/15.

## 알려진 문제 (release-report.md 7절)

- GPU 음성 인식을 쓴 프로세스의 종료 코드 0xC0000409 (작업·저장 이후, 영향 없음)
- 4B 모델 검색어 변형 3/15
- 검색어 없는 "음악 틀어줘" 도구 미호출 (Phase 5부터)

## 사용자 확인 대기

- 실제 마이크·스피커, GUI 실제 조작, exe 창 닫기, 콘솔 Ctrl+C

## exe 다시 빌드할 때 데이터가 지워지던 문제 (2026-12-14)
- 원인: exe가 데이터를 exe 옆 dist\Gora\data 에 두었는데, PyInstaller가 빌드마다 dist\Gora 를 지우고 새로 만듦 → 대화·기억·설정·로그가 사라짐.
- 수정: exe 실행 시 기본 데이터 폴더 %LOCALAPPDATA%\Gora\data (소스 실행은 그대로 저장소/data). .env는 %LOCALAPPDATA%\Gora\.env 다음 exe 옆 .env(우선).
  예전 exe 옆 data 는 새 위치에 DB가 없을 때 한 번 복사해 옴 (adopt_legacy_data). 로그에 데이터 폴더 표시.
- build.ps1: 빌드 동안 exe 옆 data\·.env 를 build\_work\keep 으로 보관했다가 되돌림 (빌드가 실패해도 먼저 되돌림).
  지난 빌드가 끊겨 보관 폴더가 남아 있으면 지우지 않고 멈춤.
- 실측: ① 빌드 → '보관: data / 되돌림: data', exe 옆 data 유지 ② 새 exe 실행 → '데이터 폴더: …\AppData\Local\Gora\data (예전 exe 옆 data에서 옮겨 옴)'
  ③ 대화 1개 만든 뒤 다시 빌드 → 대화 1·메시지 3 그대로.
- 테스트 4개 추가 (test_config.py), 전체 365 통과.

## exe 크기 줄이기 (2026-12-14)
- 실측: whisper large-v3-turbo GPU 인식(짧은·긴 문장 + 0.5/8/28초 소리) 중 프로세스에 올라온 nvidia DLL은
  cublas64_12·cublasLt64_12·cudnn64_9·cudnn_cnn64_9·cudnn_graph64_9·cudnn_ops64_9 6개뿐.
  안 쓰는 것: cudnn_engines_precompiled(500MB)·cudnn_adv(219MB)·nvrtc(179MB)·cudnn_engines_runtime_compiled(39MB) 등.
- gora.spec: 6개 + 안전용 cudnn_heuristic만 넣음. 다른 GPU에서 더 필요하면 STT 준비(warm-up)가 실패해 CPU(small)로 자동 전환.
- 결과: exe 폴더 2.3GB → 1.36GB (nvidia 1.95GB → 1.01GB), 빌드 72초. 새 exe에서 'STT GPU 준비 (large-v3-turbo, 8.8s)' 확인.
- PDF 지원 포함 다시 빌드 (gora.spec hiddenimports에 pypdf): 새 exe에서 '문서 색인: indexed 18, skipped 3, files 535, embedded 52 (24.4s)',
  STT GPU 준비 6.7s.

## 실사용 점검 준비 (2026-12-15, 완성 기준 ⑤)
- 로그에 남기는 것 추가 (숫자만, 말·답·문서 내용 없음): `고라 시작: pid, exe/소스`(app/main.py), `고라 종료: 정상 (실행 N분)`(창 종료·콘솔 종료),
  `턴 끝: text|voice ok|cancelled|error 1.20s 도구 N개`(core/assistant.py), `음성 턴: 인식 0.31s, 첫 소리 1.40s`(gui/main_window.py),
  처리되지 않은 예외(메인·작업 스레드, CRITICAL).
- 점검 보고서 `tests/usage_check.py`: 실행·비정상 종료(시작 뒤 종료 기록 없음), 경고·오류 종류, 턴 시간(가운데·느린 5%·20초 넘는 턴),
  도구 이름·결과·승인, DB 무결성·개수 감소. DB는 읽기 전용, 인자·내용 출력 안 함. 테스트 7개 (`tests/test_usage_check.py`).
- 실제 exe 데이터로 실행 확인: DB 무결성 ok, 스키마 6, 도구 30건 (시작·턴 기록은 새 빌드부터).
- 전체 406 통과, 24 건너뜀.
- (12-16) 실사용 점검 보고서: 턴이 적을 때 '느린 5%'가 최대보다 크게 나오던 문제(5턴에서 21.4초 > 최대 17.5초) → inclusive 분위수. 테스트 추가.

## 사용자 직접 확인 (2026-12-17, 완성 기준 ②)
- 음성 없이 되는 14개 통과 (바탕화면 `고라_직접확인_테스트.xlsx`, 고라 작업 기록과 대조). 문제 2개는 고치고 다시 확인해 통과:
  '오늘 주요 뉴스' 검색어(6c9b3ee), 파일 이름이 조금 틀릴 때 가장 비슷한 파일로 진행(c4a42d2). 두 번 다시 빌드, 전체 427 passed.
- 남음: 음성 7개 (F9·호출어·이어 말하기·끼어들기·잘못된 반응·목소리·파형).
