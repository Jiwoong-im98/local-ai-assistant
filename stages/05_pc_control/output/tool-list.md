# PC 제어 Tool 목록과 안전장치

2026-12-10 · 기준: spec §5.4·§5.5·§6.3·§11.3, PRD FR-30~42, TRD §7

## 권한 단계 ("권한의 깊이")

사용자 요청(2026-12-10): 음성 명령으로 권한을 일부 넘기는 만큼, 중요한 파일·프로그램·시스템을 건드려 PC가 고장 나지 않도록 깊이를 제한한다.

`.env`의 `PERMISSION_LEVEL`(기본 2)보다 깊은 Tool은 **등록 자체를 하지 않습니다.** LLM에게 보이지 않고, 이름을 맞혀 호출해도 "미등록"으로 거부됩니다. `security/policy.py`의 `TOOL_LEVEL` 표에 없는 Tool은 3단계로 취급해 기본적으로 막힙니다.

| 단계 | 이름 | Tool | 승인 |
|---|---|---|---|
| 0 | 조회만 | get_current_time, get_volume, search_files | 없음 |
| 1 | 일상 제어 | + open_application, set_volume, change_volume, set_mute, media_control, open_url, open_youtube_music | 없음 |
| **2** | **파일·종료 (기본)** | + copy_file, move_file, close_application | **매번** |
| 3 | 고위험 | (현재 해당 Tool 없음. 삭제를 만든다면 휴지통 이동만, 승인 필수) | 매번 |

### 어느 단계에서도 하지 않는 일 (코드로 막음)

| 막는 것 | 위치 | 테스트 |
|---|---|---|
| 임의 명령·코드·셸 실행 | Tool Registry만 존재 (spec §6.2) | Phase 4 미등록 거부 |
| 허용 목록 밖 프로그램 실행, 프로그램에 인자 전달 | `open_application`의 `name`이 Literal(설치된 허용 앱)뿐, 인자 없음 | `cmd`·`powershell`·경로·`notepad.exe /c del` 거부 |
| PATH 검색으로 실행 | 절대 경로만 사용. 개발 PC에서 `where notepad`가 Git의 notepad 셸 스크립트를 먼저 찾는 것을 확인함 | 기본 앱 경로가 절대 경로이고 System32인지 확인 |
| 시스템 폴더 접근: Windows, Program Files(x86), ProgramData, AppData(Roaming/Local), $Recycle.Bin, System Volume Information, Recovery | `Allowlist.protected` — 허용 루트를 `C:\`로 잘못 넓혀도 거부 | `test_default_protected_covers_system_dirs` |
| 드라이브 전체, UNC(`\\server`), 장치 경로(`\\?\`), 대체 데이터 스트림(`a.txt:x`) | `Allowlist.resolve` | 매개변수 테스트 10가지 |
| `..`·정션·심볼릭 링크로 루트 밖으로 나가기 | `resolve()` 후 루트 하위 검사, 검색은 링크를 따라가지 않음 | `test_junction_escape_rejected`(실제 정션) |
| 실행 파일·시스템 파일 복사·이동 (.exe .dll .sys .msi .bat .cmd .ps1 .vbs .js .reg .inf .lnk 등 25종) | `security/policy.py BLOCKED_EXTENSIONS` | `.exe` 복사, `.bat`로 이름 바꾸기 거부 |
| 덮어쓰기, 폴더 통째 이동(대량 작업) | `file_manager._plan` | 기존 파일 내용 유지 확인 |
| 파일 탐색기 종료 (작업 표시줄·바탕화면이 사라짐) | `closable=False` → `close_application` 선택지에 없음 | `test_explorer_cannot_be_closed` |
| 강제 종료 | 종료는 WM_CLOSE(창 닫기 요청)만 함 → 앱이 저장 확인을 할 수 있음 | — |
| `javascript:`, `file:`, `ms-settings:`, 계정 정보가 든 주소 | `open_url`은 http/https만 | 6가지 거부 |

여기에 Phase 4의 장치가 더해집니다. medium 이상은 매번 승인을 받고, 기본은 거부입니다(60초 무응답 → 취소). 실행 이력은 거부된 호출까지 전부 남고, 한 응답에서 최대 4라운드까지만 돕니다. 대량 작업은 파일 하나마다 승인을 따로 받아야 해서 자연스럽게 제한됩니다.

## Tool 목록

| Tool | 단계 | 위험도 | 구현 | 결과 확인 |
|---|---|---|---|---|
| get_current_time | 0 | low | 시계 | verified |
| get_volume | 0 | low | pycaw | verified |
| search_files(query, root, limit≤30) | 0 | low | `os.scandir`, 깊이 6, 항목 2만 개, 5초 제한 | verified (결과 수) |
| open_application(name) | 1 | low | 절대 경로 `Popen(shell=False)` | **새 프로세스의 창이 보여야** verified. 창이 없거나 이미 실행 중이면 unverified |
| set_volume(level 0~100) / change_volume(delta) / set_mute(mute) | 1 | low | pycaw (기본 출력 장치, 호출마다 다시 얻음) | 설정 후 **다시 읽어 일치**해야 성공 (FR-32). 다르면 failed |
| media_control(action) | 1 | low | SendInput 가상 미디어 키 | **unverified** "보냈어요" (FR-33) |
| open_url(url) | 1 | low | `webbrowser` (기본 브라우저) | unverified |
| open_youtube_music(query?) | 1 | low | `music.youtube.com/search?q=` 열기 | unverified |
| copy_file / move_file(source, destination, root?) | 2 | medium | `shutil.copy2` / `shutil.move` | 대상 존재·크기 일치, 이동이면 원본이 없어졌는지까지 확인 |
| close_application(name) | 2 | medium | WM_CLOSE | 프로세스가 끝나야 성공. 남아 있으면 failed ("저장 확인 창이 떠 있을 수 있어요") |

### 허용 목록 (PRD 미결 3·4 → 예시값을 기본으로)

- 프로그램: 메모장 `C:\WINDOWS\System32\notepad.exe`, 계산기 `calc.exe`, 파일 탐색기(닫기 불가), 크롬, VS Code. 설치된 것만 등록합니다.
- 파일 루트: 문서, 다운로드, 바탕화면. OneDrive로 옮겨진 폴더도 찾습니다. 이 PC의 바탕화면은 `OneDrive\Desktop`입니다. `EXTRA_FILE_ROOTS`(;로 구분)에 폴더를 추가할 수 있지만, 시스템 폴더는 추가해도 막힙니다.

## 실측

### 실제 시스템 (`-m integration`)

| 테스트 | 결과 |
|---|---|
| 볼륨 37로 설정 → 다시 읽기 → 원래 값(0, 음소거)으로 복원 | 통과. 복원 확인 |
| 메모장 열기 → 닫기 (메모장이 이미 열려 있으면 건너뜀) | 통과 |
| 다운로드 폴더 검색 | 통과 |
| 실제 LLM: 검색 → 승인 → 복사 (임시 폴더) | 3/3 통과. 승인 문구 `다운로드\report.txt → 문서\report.txt 복사` |

### 실제 LLM의 Tool 선택 (실제 Phase 5 스키마, 실행 안 함, temperature 0)

13/14를 맞혔습니다. 틀린 1건("report.txt를 문서로 복사해 줘")은 search_files를 먼저 부른 경우입니다. 위 E2E에서 보듯 이어서 copy_file까지 진행하므로 실제 동작은 정상입니다.

### 실측으로 고친 것

| 발견 | 조치 |
|---|---|
| 메모장 테스트에서 프로세스가 생긴 직후(10ms) 닫으려 하니 창이 아직 없어 실패. **Windows 11 메모장은 시작할 때 이전 세션 탭(사용자 문서)을 복원함** | "열었어요"는 창이 보일 때만 verified, 닫기는 창이 뜰 때까지 최대 2초 대기. 테스트가 연 메모장은 WM_CLOSE로 정상 종료(세션 유지)했고, 원래 실행 중이 아니었으므로 상태가 원래대로 돌아감 |
| "다음 곡", "다음 노래", "노래 넘겨", "다시 재생해 줘"에 도구를 안 쓰고 "재생 중인지 확인해 드릴게요"라고 답함 (4B 모델) | media_control 설명에 예시 표현과 "되묻지 말고 바로 호출"을 넣음 → 변형 8가지 모두 성공 |
| LLM이 경로를 `downloads\report.txt`처럼 루트 이름을 붙여 보내 "어느 폴더 기준인지 모름"으로 3/3 실패 | 맨 앞이 루트 이름(영어·한글)이면 그 루트 기준으로 해석 (`..` 우회 테스트 추가) → 3/3 성공 |

## 결정 필요: YouTube Music 방식 (Process 3)

| | A. 지금 구현 (URL + 미디어 키) | B. Playwright 브라우저 제어 | C. ytmusicapi 검색 + 기본 브라우저 |
|---|---|---|---|
| 동작 | 검색 결과 화면을 연다. **곡은 사용자가 직접 클릭**. 일시정지·다음 곡은 미디어 키 | 전용 Chromium을 띄워 첫 결과를 클릭하고 재생 상태(`video.paused`)를 읽음 | 비공식 API로 첫 결과의 영상 ID를 찾아 `music.youtube.com/watch?v=…`를 기본 브라우저로 열기 → 보통 바로 재생 |
| "아이유 노래 틀어 줘" | 검색 화면까지 | 재생, **재생 확인 가능** | 재생 (확인 불가 → unverified) |
| 추가 의존성 | 없음 | playwright + Chromium 약 150MB+ | ytmusicapi (pip, MIT, 순수 Python) |
| 로그인 | 평소 브라우저 그대로 | 전용 프로필에 따로 로그인. 자동화 브라우저는 Google 로그인이 막히는 경우가 있음 | 평소 브라우저 그대로 |
| 깨질 위험 | 낮음 | **높음** (웹 UI 선택자가 바뀌면 실패) | 중간 (비공식 API가 바뀌면 실패 → A로 대체) |
| 기타 | — | 브라우저 창이 하나 더 생김 | 비공식 API라 약관상 회색 지대. 검색어가 인터넷으로 나감 (A도 마찬가지) |

**추천: C, 실패하면 A로 대체.** 의존성이 작고 평소 쓰는 브라우저와 로그인을 그대로 씁니다. 재생 확인은 안 되므로 "틀었어요"가 아니라 "재생 화면을 열었어요"라고 보고합니다. B는 재생을 확인할 수 있지만 무겁고 깨지기 쉬워서, 재생 확인이 꼭 필요해질 때 검토하는 것이 좋습니다.

### 결정 결과와 C 검증 (2026-12-10)

사용자가 C를 승인해서 ytmusicapi 1.12.4를 설치하고 실제로 검색해 봤습니다. **현재는 쓸 수 없는 상태**였습니다.

| 검색 | 결과 |
|---|---|
| `filter="songs"` (곡) | 4개 검색어 모두 0건 (응답 형식이 바뀐 것으로 보임) |
| 필터 없음 "아이유 밤편지" | 1위 TJ 노래방 MR, 이어서 앨범·재생목록·기타 강좌 |
| `filter="videos"` | 아이유: 기타 강좌·노래방 / 뉴진스: 리믹스·다른 가수 커버 / 잔나비: 직캠·기타 강좌 / Coldplay: 0건 |

공식 음원이 첫 결과로 나온 경우가 4개 중 0개였습니다. "틀어 줘"라고 하면 엉뚱한 곡을 재생하게 되므로 C는 넣지 않고 ytmusicapi를 지웠습니다(requests 포함). **A(검색 화면 + 미디어 키)를 유지합니다.** 자동 재생이 꼭 필요하면 B(Playwright)를 다시 검토하거나, ytmusicapi가 고쳐진 뒤 C를 다시 확인합니다.

## 한계

- 덮어쓰기와 삭제는 지원하지 않습니다. PRD상 덮어쓰기는 high, 삭제는 Later입니다. 현재 Tool 위험도는 인자와 상관없이 고정이라 "덮어쓰기일 때만 high"를 표현할 수 없어서 기능 자체를 두지 않았습니다.
- 미디어 키·브라우저 결과는 확인할 수 없습니다. Windows 미디어 세션 API(winsdk)를 쓰면 재생 상태를 읽을 수 있지만 의존성이 추가되므로 제안만 해 둡니다.
- 대상 파일이 없어 실패할 복사·이동도 승인 질문은 먼저 나옵니다. 질문 문구에 "(확인 필요: …)"로 미리 알려 주지만, 승인 전에 막는 기능은 agent/ 변경이 필요해 다음 기회로 넘깁니다.
