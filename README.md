# 치지직 탐색기 (CHZZK Explorer)

치지직(CHZZK) 실시간 방송을 시청자 수, 방송 시작 경과 시간, 채널 최초 방송일, 카테고리, 포함/제외 태그셋, 팔로우 여부 등으로 세밀하게 탐색하고, 앱 내 멀티 라이브 화면(1~3분할)으로 바로 시청할 수 있는 Windows 데스크톱 앱입니다.

---

## 주요 기능

- **세밀한 방송 탐색 필터**
  - 시청자 수 상/하한 프리셋 및 직접 입력
  - 방송 시작 경과 시간 상/하한 필터
  - 채널 최초 방송일 기준 범위 필터 (달력 일자롤오버 자동 대응)
  - 실시간 카테고리 검색 및 `talk` 빠른 필터
  - 포함/제외 태그셋(버츄얼·캠방·남성·여성·커스텀) 및 커스텀 태그 필터
  - 팔로우한 채널만 / 미팔로우 채널만 보기 필터 (로그인 시)
  - 썸네일 하트 팔로우 버튼 및 프로그램 내 채널 차단 목록
  - 시청자순 · 시청자역순 · 최신순 · 오래된순 · 랜덤 정렬 및 실시간 로컬 검색
- **멀티 라이브 모드 (1~3분할)**
  - 탐색 카드 마우스·터치 드래그 앤 드롭으로 1~3개 라이브 창에 즉시 로드
  - 창 비율에 따른 자동 좌우/상하 배치 또는 고정 배치, 설정 옆 `1` / `2` / `3` 분할 버튼(필터 접힘 시 위→아래 `1`·`2`·`3` 아이콘)으로 화면 개수 즉시 전환·종료
  - 프로그램 종료 후 재시작 시 라이브 모드 활성화 상태와 열려 있던 방송 채널 자동 복원
  - 라이브 창 헤더 스트리머명·지연시간·따라잡기·팔로우/팔로잉·방송 알림(ON/OFF) 토글 및 양방향 동기화
  - 라이브 창 진입·링크 이동·새로고침·방종 후 재방송 전환 시 자동 재생 설정(음소거 해제·넓은 화면·일반 화질 시청·채팅창 랭킹 숨기기 ON/OFF) 일괄 적용 및 짧은 채팅창에서 이모티콘·후원·프로필 팝업 높이 확장 보정
  - 실시간 지연시간 모니터링(정상/주의/경고 색상 구분) + 즉시/부드러운(`1.05x~1.5x`) 지연 보정 및 자동 보정
  - 설정에서 `채팅창 랭킹 숨기기`, `팔로우 시 자동 알림 해제`, 테마(다크/라이트), 5가지 강조색, 업데이트 확인 지원

---

## 다운로드 및 실행 방법 (일반 사용자)

1. 오른쪽 **[Releases](https://github.com/TejavaMint/chzzk-explorer/releases)** 페이지에서 최신 버전의 **`ChzzkExplorer.exe`** 를 다운로드합니다.
2. 별도 설치 없이 `ChzzkExplorer.exe`를 더블 클릭하면 바로 실행됩니다. (포터블 단일 실행 파일)
3. 처음 실행 시 Windows SmartScreen(*"Windows의 PC 보호"*) 창이 표시되면 **`추가 정보` → `실행`** 을 눌러 실행하세요.

### 요구 사항
- Windows 10 / 11 (x64; ARM64에서는 x64 에뮬레이션으로 동작)
- Microsoft Edge WebView2 Runtime (Windows 11 기본 내장, Windows 10 대부분의 환경에 기본 설치됨)

---

## 개인정보 및 보안 안내

- 본 프로그램은 치지직 / 네이버의 공식 앱이 아닌 **비공식 오픈소스 도구**입니다.
- 모든 릴리즈 바이너리는 GitHub Actions의 클라우드 빌드 워크플로([release.yml](.github/workflows/release.yml))를 통해 공개된 소스 코드에서 직접 빌드됩니다.
- 설정, 차단 채널 목록, 네이버 로그인 세션 쿠키(`NID_AUT`/`NID_SES`)는 사용자 PC의 `%APPDATA%\ChzzkExplorer` 경로에만 저장되며, 쿠키는 Windows DPAPI 사용자 암호화로 보호됩니다.

---

## 개발 및 로컬 빌드 (선택)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 실행
python -m app.main

# 오프라인 단위 테스트
python -m unittest tests.test_filter_engine.FilterEngineTests tests.test_filter_engine.NormalizeAndStorageTests -v

# 단일 EXE 빌드
pyinstaller --noconfirm --clean ChzzkExplorer.spec
```

---

## 라이선스

[MIT License](LICENSE) © 2026 TejavaMint
