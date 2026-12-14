"""화면 글자 읽기 (OCR): Windows 내장 OCR(Windows.Media.Ocr, 한국어)로 주 모니터 화면의 글자를 읽는다.

안전 규칙
- 매번 승인 (RiskLevel.MEDIUM): 화면에는 메신저·메일·은행 화면 같은 개인정보가 있을 수 있다.
- 화면 그림은 **파일로 저장하지 않는다** (PowerShell 메모리 안에서 캡처 → OCR → 글자만 돌려받음).
- 읽은 글은 개인정보를 가린 뒤(security/redact.py) LLM에 넘긴다. 글 내용은 로그에 남기지 않는다.
- 실행하는 PowerShell 스크립트는 아래에 고정된 것뿐이다 (LLM이 만든 명령이 아님, 규칙 7). 인자도 받지 않는다.
- 새 패키지 없이 Windows 10/11에 들어 있는 OCR을 쓴다 (한국어 인식기 설치 필요, 없으면 안내).
"""
from __future__ import annotations

import base64
import logging
import subprocess
from pathlib import Path
from typing import Callable

from agent.schemas import NoArgs, RiskLevel, ToolResult, ToolSpec
from security.redact import redact

log = logging.getLogger(__name__)

MAX_CHARS = 4000

# $Source 가 비어 있으면 주 모니터를 캡처, 경로가 있으면 그 그림 파일을 읽는다 (테스트용)
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Runtime.WindowsRuntime, System.Drawing, System.Windows.Forms
[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
[void][Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait-Op($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); [void]$task.Wait(-1); $task.Result }
$lang = New-Object Windows.Globalization.Language 'ko'
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $engine) { Write-Output 'NO_KOREAN'; exit 3 }
if ($Source) { $bmp = [System.Drawing.Bitmap]::FromFile($Source) }
else {
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); $g.Dispose()
}
$ms = New-Object System.IO.MemoryStream
$bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose(); [void]$ms.Seek(0, 'Begin')
$ras = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
$dec = Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
$sb = Wait-Op ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$res = Wait-Op ($engine.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
$text = ($res.Lines | ForEach-Object { $_.Text }) -join "`n"
Write-Output ('OK:' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($text)))
"""


def run_ocr(source: Path | None = None, timeout: float = 25.0) -> str:
    """OCR 결과 글자. 실패하면 RuntimeError (한국어 인식기 없음 포함)."""
    src = str(source).replace("'", "''") if source else ""
    script = f"$Source = '{src}'\n" + _SCRIPT
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-EncodedCommand", enc], capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out = p.stdout.decode("ascii", "ignore").strip().splitlines()
    last = out[-1] if out else ""
    if last == "NO_KOREAN":
        raise RuntimeError("Windows 한국어 OCR이 없어요. 설정 > 시간 및 언어 > 언어에서 한국어를 추가해 주세요.")
    if not last.startswith("OK:"):
        raise RuntimeError(f"화면 글자를 읽지 못했어요 (코드 {p.returncode}).")
    return base64.b64decode(last[3:]).decode("utf-8")


REVIEW_CHARS = 1500


def make_specs(ocr: Callable[[], str] | None = None,
               review: Callable[[str], bool] | None = None) -> list[ToolSpec]:
    """review(가린 글) → True면 LLM에 넘긴다. 사용자가 읽은 글을 먼저 보고 보낼지 정한다
    (이름·주소처럼 정해진 모양이 없는 개인정보는 자동으로 못 가리므로). 없으면 바로 넘김(테스트·콘솔)."""
    reader = ocr or run_ocr

    def read_screen_text(_: NoArgs) -> ToolResult:
        try:
            text = reader()
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            return ToolResult(False, True, str(e) if isinstance(e, RuntimeError) else f"화면 글자를 읽지 못했어요 ({type(e).__name__}).")
        if not text.strip():
            return ToolResult(False, True, "화면에서 글자를 찾지 못했어요.")
        r = redact(text[:MAX_CHARS])
        log.info("화면 글자 읽음: %d자, 가림 %d개", len(text), r.total)     # 내용은 남기지 않음
        if review is not None:
            shown = r.text if len(r.text) <= REVIEW_CHARS else r.text[:REVIEW_CHARS] + "\n…(뒷부분 생략)"
            if not review(shown):
                log.info("화면 글자: 사용자가 보내지 않기로 함")
                return ToolResult(False, True, "사용자가 화면 글자를 보내지 않기로 했어요. 화면 내용은 모릅니다.")
        note = f" 개인정보로 보이는 {r.summary()}는 가렸어요." if r.total else ""
        cut = " (앞부분만)" if len(text) > MAX_CHARS else ""
        return ToolResult(True, True, f"화면 글자{cut}:{note}\n{r.text}", {"redacted": r.counts, "chars": len(text)})

    return [ToolSpec("read_screen_text",
                     "지금 주 모니터 화면에 보이는 글자를 읽는다 (OCR). 개인정보는 가려서 준다. "
                     "'화면에 뭐라고 써 있어?', '이 화면 요약해 줘' 같은 요청에 사용. 매번 사용자 승인이 필요하다.",
                     NoArgs, RiskLevel.MEDIUM, read_screen_text, 30, summary=lambda _: "화면 글자 읽기 (화면 캡처 → 글자만, 개인정보 가림)")]
