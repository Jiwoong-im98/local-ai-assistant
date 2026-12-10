# 고라 AI 음성 비서 — 패키지 빌드 (Windows PowerShell)
#   .\build\build.ps1
# 결과: dist\Gora\Gora.exe (폴더째 복사해서 쓴다)
# PyInstaller는 정상 로그도 stderr로 쓴다. PowerShell 5.1에서 ErrorActionPreference=Stop이면 그걸 오류로 보고
# 멈추므로, 실패 여부는 종료 코드로 판단하고 PyInstaller 로그는 cmd로 파일에 남긴다.
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$Work = Join-Path $Root "build\_work"
New-Item -ItemType Directory -Force $Work | Out-Null

function Assert-Step($what) {
    if ($LASTEXITCODE -ne 0) { Write-Host "실패: $what (종료 코드 $LASTEXITCODE)"; exit 1 }
}

& $Py -m pip install -q --disable-pip-version-check -r (Join-Path $Root "build\requirements-build.txt")
Assert-Step "빌드 도구 설치"

# 앱 아이콘 (PNG → ICO, Qt로 변환)
& $Py -c "import sys; from PySide6.QtGui import QGuiApplication, QImage; a=QGuiApplication([]); img=QImage(sys.argv[1]).scaled(256,256); sys.exit(0 if img.save(sys.argv[2], 'ICO') else 1)" `
    (Join-Path $Root "gui\assets\gora\app_icon.png") (Join-Path $Work "gora.ico")
Assert-Step "아이콘 변환"

$Log = Join-Path $Work "pyinstaller.log"
cmd /c "`"$Py`" -m PyInstaller --noconfirm --clean --distpath `"$Root\dist`" --workpath `"$Work`" `"$Root\build\gora.spec`" > `"$Log`" 2>&1"
Assert-Step "PyInstaller (로그: $Log)"

$Out = Join-Path $Root "dist\Gora"
Copy-Item (Join-Path $Root ".env.example") (Join-Path $Out ".env.example") -Force
Write-Host "완료: $Out\Gora.exe"
