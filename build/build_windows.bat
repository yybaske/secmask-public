@echo off
rem ============================================================
rem  SecMask Windows 版のビルド（実行ファイル＋インストーラー）
rem  前提: Python 3.11〜3.13 (64bit)
rem        インストーラーも作る場合は Inno Setup 6（無料）をインストール
rem  実行: リポジトリ直下で  build\build_windows.bat
rem  成果物:
rem    dist\SecMask\SecMask.exe          … フォルダごと配布する場合
rem    dist\SecMask-Setup-<版>.exe       … 配布用インストーラー（推奨）
rem    dist\SecMask-<版>-portable.zip    … インストール不要版
rem ============================================================
setlocal
chcp 65001 > nul
cd /d %~dp0\..

for /f "usebackq delims=" %%v in (`py -3 -c "import re;print(re.search(r'__version__ = \"(.+?)\"', open('secmask/__init__.py',encoding='utf-8').read()).group(1))"`) do set VER=%%v
echo SecMask %VER% をビルドします。

if not exist .venv (
  echo [1/7] 仮想環境を作成しています...
  py -3 -m venv .venv || goto :error
)
call .venv\Scripts\activate.bat

echo [2/7] ライブラリをインストールしています...
python -m pip install --upgrade pip || goto :error
python -m pip install -r requirements-dev.txt || goto :error

echo [3/7] テストを実行しています...
python -m pytest -q || goto :error

echo [4/7] 実行ファイルを作成しています...
pyinstaller build\secmask.spec --noconfirm --clean --distpath dist --workpath build\work || goto :error

echo [5/7] 付属文書をコピーしています...
xcopy /E /I /Y docs dist\SecMask\docs > nul
python tools\make_manual_html.py dist\SecMask\docs || goto :error
copy /Y README.md dist\SecMask\ > nul
copy /Y LICENSES.md dist\SecMask\ > nul

echo [6/7] 動作確認（CLI）...
dist\SecMask\secmask-cli.exe profiles > nul || goto :error

echo [7/7] 配布物を作成しています...
powershell -NoProfile -Command "Compress-Archive -Force -Path dist\SecMask -DestinationPath dist\SecMask-%VER%-portable.zip" || goto :error
set ISCC=
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe
if defined ISCC (
  "%ISCC%" /Q /DAppVersion=%VER% installer\secmask.iss || goto :error
  echo インストーラー: dist\SecMask-Setup-%VER%.exe
) else (
  echo [情報] Inno Setup 6 が見つからないため、インストーラーは作成しませんでした。
  echo        https://jrsoftware.org/isdl.php から入手後、もう一度実行してください。
)

echo.
echo 完了しました。
echo   インストール不要版: dist\SecMask-%VER%-portable.zip
exit /b 0

:error
echo.
echo [エラー] ビルドに失敗しました。上のメッセージを確認してください。
exit /b 1
