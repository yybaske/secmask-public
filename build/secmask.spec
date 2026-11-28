# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 定義ファイル（Windows向け onedir 形式）
#   使い方: build\build_windows.bat  または  pyinstaller build\secmask.spec --noconfirm
# onedir を採用する理由:
#   - PySide6(LGPL) を動的リンクのまま同梱でき、利用者による差し替えが可能
#   - onefile は起動のたびに %TEMP% へ展開するため、一時ファイル最小化の方針に反する
import os
from pathlib import Path

ROOT = Path(SPECPATH).parent
block_cipher = None

# バージョン情報（エクスプローラーの「プロパティ」→「詳細」に表示される）
_ns = {}
exec((ROOT / "secmask" / "__init__.py").read_text(encoding="utf-8"), _ns)
VERSION = _ns["__version__"]
_v = tuple(int(x) for x in (VERSION.split(".") + ["0"] * 4)[:4])
VERSION_FILE = ROOT / "build" / "work" / "version_info.txt"
VERSION_FILE.parent.mkdir(parents=True, exist_ok=True)
VERSION_FILE.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={_v}, prodvers={_v}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('041104B0', [
    StringStruct('CompanyName', 'SecMask Project'),
    StringStruct('FileDescription', 'SecMask 機密情報マスキングツール'),
    StringStruct('FileVersion', '{VERSION}'),
    StringStruct('InternalName', 'SecMask'),
    StringStruct('OriginalFilename', 'SecMask.exe'),
    StringStruct('ProductName', 'SecMask'),
    StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [0x0411, 1200])])]
)
""", encoding="utf-8")
ICON = str(ROOT / "assets" / "secmask.ico")

datas = [(str(ROOT / "assets" / "secmask.png"), "assets")]
# 任意: Tesseract OCR を同梱する場合は vendor\tesseract に tesseract.exe と tessdata を置く
tess = ROOT / "vendor" / "tesseract"
if tess.exists():
    datas.append((str(tess), "tesseract"))

a = Analysis(
    [str(ROOT / "run_secmask.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=["secmask.gui.app", "secmask.cli", "pymupdf", "lxml.etree", "openpyxl", "docx", "pptx",
                   "cryptography.hazmat.primitives.kdf.scrypt",
                   # v1.4.0: Amazon Bedrock 連携（botocore のサービス定義データは PyInstaller のフックで同梱）
                   "boto3", "botocore", "secmask.core.detectors.bedrock", "secmask.gui.ai_dialogs",
                   # v1.5.0: ダッシュボード
                   "sqlite3", "secmask.core.history", "secmask.core.dashboard_data", "secmask.gui.dashboard",
                   "secmask.gui.charts"],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        # 不要な大型モジュール・通信系Qtモジュールを除外（外部通信機能を同梱しない）
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
        "PySide6.QtNetworkAuth", "PySide6.QtWebSockets", "PySide6.QtMultimedia", "PySide6.Qt3DCore",
        "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtCharts", "PySide6.QtDataVisualization",
        "PySide6.QtPdf", "PySide6.QtVirtualKeyboard", "PySide6.QtQuickWidgets", "PySide6.QtOpenGL",
        "tkinter", "matplotlib", "numpy", "pandas", "scipy", "IPython", "pytest", "spacy", "torch",
    ],
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="SecMask", console=False,
          upx=False, icon=ICON, version=str(VERSION_FILE))
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="secmask-cli", console=True, upx=False,
          icon=ICON, version=str(VERSION_FILE))

coll = COLLECT(gui, cli, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="SecMask")
