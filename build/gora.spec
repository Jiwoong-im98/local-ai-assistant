# -*- mode: python ; coding: utf-8 -*-
# 고라 AI 음성 비서 — PyInstaller 설정 (onedir). 빌드: build\build.ps1
#
# - onedir: onefile은 실행할 때마다 수 GB를 임시 폴더에 풀어 느리므로 쓰지 않는다.
# - 모델(Whisper·Supertonic·Ollama LLM)은 넣지 않는다. Whisper·Supertonic은 첫 실행 때 내려받아
#   사용자 캐시(%USERPROFILE%\.cache\huggingface)에 두고, LLM은 Ollama가 관리한다.
# - GPU 음성 인식용 nvidia DLL은 실제로 쓰는 것만 넣는다 (2026-12-14 실측: whisper turbo GPU 인식 중 올라온 DLL
#   cublas·cublasLt·cudnn·cudnn_cnn·cudnn_graph·cudnn_ops 6개 + 안전용 cudnn_heuristic). 2.0GB → 약 1.0GB.
#   다른 GPU에서 빠진 DLL이 필요하면 STT 준비(warm-up)가 실패해 CPU(small)로 자동 전환된다.
from pathlib import Path
import sysconfig

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).resolve().parent
SITE = Path(sysconfig.get_paths()["purelib"])

datas = [
    (str(ROOT / "gui" / "assets" / "gora"), "gui/assets/gora"),
    (str(ROOT / "database" / "migrations"), "database/migrations"),
    (str(ROOT / ".env.example"), "."),
]
datas += collect_data_files("faster_whisper")      # Silero VAD onnx

binaries = collect_dynamic_libs("ctranslate2")
GPU_DLLS = {"cublas64_12.dll", "cublasLt64_12.dll", "cudnn64_9.dll", "cudnn_cnn64_9.dll", "cudnn_graph64_9.dll",
            "cudnn_ops64_9.dll", "cudnn_heuristic64_9.dll"}
for bin_dir in sorted((SITE / "nvidia").glob("*/bin")):
    for dll in bin_dir.glob("*.dll"):
        if dll.name not in GPU_DLLS:
            continue
        # voice/stt_engine.nvidia_dll_dirs()가 sys.path 아래 nvidia/*/bin 을 찾는다
        binaries.append((str(dll), f"nvidia/{bin_dir.parent.name}/bin"))

hiddenimports = ["pycaw.pycaw", "comtypes.stream", "PySide6.QtTest", "pypdf"]   # pypdf: 문서 검색이 함수 안에서 불러옴

a = Analysis(
    [str(ROOT / "app" / "gui_main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    runtime_hooks=[str(ROOT / "build" / "rthook_streams.py")],
    excludes=["tkinter", "matplotlib", "pytest", "tests", "IPython", "notebook"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Gora",
    icon=str(ROOT / "build" / "_work" / "gora.ico"),
    console=False,          # 창 앱 (콘솔 창 없음)
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Gora", upx=False)
