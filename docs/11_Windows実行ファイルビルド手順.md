# Windows 実行ファイルのビルド手順

## 1. 前提

| 項目 | 内容 |
|---|---|
| OS | Windows 10/11 64bit |
| Python | 3.11〜3.13 64bit（python.org 版。Microsoft Store 版は非推奨） |
| ディスク | 約2GB（仮想環境・ビルド作業領域） |
| 形式 | PyInstaller **onedir**（フォルダ配布）。onefile は起動のたびに %TEMP% へ展開されるため不採用 |

## 2. 方法A：GitHub Actions でビルド・リリース（推奨）

### ワークフロー

| ファイル | 起動 | 内容 | 権限 |
|---|---|---|---|
| `.github/workflows/ci.yml` | push・プルリクエスト・手動 | gitleaks（全履歴）・`tools/audit_public_tree.py`・bandit・pip-audit・テスト（Windows）・品質評価 | `contents: read` |
| `.github/workflows/release.yml` | `v*` タグの push・手動 | ① ci.yml（検査）→ ② `build/build_release.ps1` でビルド・成果物保存 → ③（タグのときだけ）環境 `release` の承認後に Release の**下書き**を作成 | ①② `contents: read`、③だけ `contents: write` |

- 外部 Action はすべてコミット SHA で固定しています（Dependabot が更新 PR を作成）。
- 依存ライブラリは `requirements-lock.txt` の固定版で導入します（再現可能なビルド）。
- 検査・テストのどれかが失敗すると、ビルド・Release 作成へ進みません。
- Release は下書きで作られます。**公開（Publish release）はメンテナーが内容を確認してから手動で行います。**

### 初回の設定（公開リポジトリで一度だけ）

1. Settings → Environments → `release` を作成し、**Required reviewers** に承認者を設定する。
2. Settings → Code security → **Secret scanning** と **Push protection**、**Private vulnerability reporting**、**Dependabot alerts** を有効にする。
3. （任意）Settings → Secrets and variables → Actions に次を登録する。
   - `SECMASK_AUDIT_DENY`：公開してはいけない語（顧客名・社内システム名など）を `|` 区切りで。混入するとビルドが止まる
   - `SIGN_PFX_BASE64` / `SIGN_PFX_PASSWORD`：コード署名用の証明書（.pfx を Base64 にしたもの）とパスワード。**未設定でもビルドできます（未署名）**

### リリース手順

1. `secmask/__init__.py`・`pyproject.toml`・`installer/secmask.iss` の版番号と `CHANGELOG.md` を更新してコミットする。
2. `git tag v<版>` → `git push origin v<版>`（タグと `secmask.__version__` が一致しないとビルドは失敗します）。
3. Actions の `release` 実行で、`publish` ジョブの承認を求められたら内容を確認して承認する。
4. Releases に下書きが作られるので、`.github/RELEASE_TEMPLATE.md` をもとに本文（署名の有無を含む）を書き、「Publish release」を押す。

手動実行（Run workflow）の場合は Release を作らず、「Artifacts」に `SecMask-<版>-windows`（インストーラー・ポータブル ZIP・SHA256SUMS.txt）が保存されます。

## 2-2. 方法B：手元の Windows PC でビルド

**一般公開版の推奨手順**（GitHub Actions と同じ処理）:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-lock.txt
powershell -ExecutionPolicy Bypass -File build\build_release.ps1
```

`dist\release` に `SecMask-Setup-<版>.exe`・`SecMask-<版>-portable.zip`・`SHA256SUMS.txt` が作られます。
コード署名する場合は、実行前に環境変数 `SIGN_PFX_PATH` と `SIGN_PFX_PASSWORD`（または `SIGN_CERT_THUMBPRINT`）を設定します。
証明書やパスワードをファイルに書いてコミットしないでください。

以下は従来のバッチファイルによる手順です。

1. Python 3.13（64bit、python.org 版）と、インストーラーも作る場合は Inno Setup 6（無料、https://jrsoftware.org/isdl.php ）をインストールします。
2. リポジトリ直下でコマンドプロンプトを開き、次を実行します。

```bat
build\build_windows.bat
```

スクリプトは以下を順に行います。
1. `.venv` 仮想環境の作成
2. `requirements-dev.txt` のインストール
3. `pytest` の実行（失敗したらビルドを中止）
4. `pyinstaller build\secmask.spec` で `dist\SecMask\` を作成（アイコン・バージョン情報付き）
5. `docs`・HTML 版マニュアル・`README.md`・`LICENSES.md` を同梱
6. CLI の起動確認
7. インストール不要版 ZIP と、Inno Setup があればインストーラーを作成

成果物：

```
dist\SecMask-Setup-1.6.0.exe      インストーラー（Inno Setup がある場合）
dist\SecMask-1.6.0-portable.zip   インストール不要版
dist\SecMask\SecMask.exe          GUI（コンソールなし）
dist\SecMask\secmask-cli.exe      CLI
```

### インストーラーの仕様（installer/secmask.iss）

| 項目 | 内容 |
|---|---|
| 権限 | 管理者不要（ユーザーごと。`%LOCALAPPDATA%\Programs\SecMask`）。管理者が全ユーザー向けに入れることも可能 |
| 言語 | 日本語 |
| ショートカット | スタートメニュー（本体・HTML 版マニュアル）、デスクトップ（任意）、「送る」メニュー（任意） |
| 起動前の説明 | できること・安全性・「【要確認】」ファイルの注意（installer_info.txt） |
| アンインストール | 「設定」→「アプリ」から。設定フォルダは確認のうえ削除（既定は残す） |
| 通信 | なし |

## 3. 手動ビルド

```bat
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest -q
pyinstaller build\secmask.spec --noconfirm --clean
```

## 4-0. ローカルAI（llama.cpp）を同梱する場合（任意）

ビルド前に `pip install llama-cpp-python` を実行すると、PyInstaller が自動で同梱します（Windows 用の事前ビルド版が無い場合は Visual Studio Build Tools が必要）。モデルファイル（.gguf）は数GBあるため exe には含めず、利用者のPCに配置して設定画面で指定する運用を推奨します。

## 4. Tesseract OCR を同梱する場合（任意）

1. Tesseract をインストールしたフォルダ（例 `C:\Program Files\Tesseract-OCR`）から、`tesseract.exe`・同じフォルダの DLL 一式・`tessdata\jpn.traineddata`・`tessdata\eng.traineddata`（と `osd.traineddata`）を `vendor\tesseract\` にコピーします。
2. ビルドすると `dist\SecMask\_internal\tesseract\` に配置され、自動検出されます。
3. Tesseract のライセンス文（Apache-2.0）を同梱してください。

## 5. 動作確認

```bat
dist\SecMask\secmask-cli.exe mask samples\input --out %TEMP%\exe_test
dist\SecMask\SecMask.exe
```

## 6. 配布時の注意

- **PyMuPDF は AGPL-3.0**：社内利用に限る場合でも、社外へ配布・提供する場合はソースコード開示義務を満たすか、Artifex 社の商用ライセンスを取得してください。
- PySide6（LGPL-3.0）は onedir で動的リンクのまま同梱しています。`LICENSES.md` を同梱し、Qt のソース入手先を案内してください。
- コード署名（Authenticode）を行うと SmartScreen 警告を抑止できます。`signtool sign /fd SHA256 /a dist\SecMask\SecMask.exe dist\SecMask\secmask-cli.exe`
- サイズの目安：PySide6・PyMuPDF を含むため約250〜400MB。不要な Qt モジュールは spec の `excludes` で除外済みです。
- ウイルス対策ソフトが PyInstaller 製 exe を誤検知することがあります。社内の除外申請またはコード署名で対応してください。

## 7. 検証状況

- ビルド定義（spec）は Linux 上の PyInstaller 6 でビルドし、GUI の起動と CLI の動作を確認済みです。
- GitHub Actions のワークフロー・Inno Setup 定義・build_windows.bat は**Windows 実機では未実行**です（開発環境が Linux のため）。初回は方法Aで実行し、できたインストーラーを Windows 10/11 の検証用PCで「インストール → 起動 → サンプル処理 → アンインストール」まで確認してから配布してください。
