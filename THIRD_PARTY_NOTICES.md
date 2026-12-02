# 第三者ソフトウェアに関する表示（THIRD_PARTY_NOTICES）

SecMask の Windows 版（インストーラー版・ポータブル版）には、以下のソフトウェアが含まれています。
各ソフトウェアの著作権は、それぞれの著作権者に帰属します。

- 同梱されているライセンス文書の全文は、インストール先（またはポータブル版を展開したフォルダ）の
  `licenses\` フォルダにあります。一覧は `licenses\INDEX.txt` です（ビルド時に `tools/collect_licenses.py` で自動生成）。
- 下表の版は SecMask 1.6.1 のビルド時点のものです。正確な版は `licenses\INDEX.txt` を参照してください。

## 同梱しているもの

| ソフトウェア | 版 | ライセンス | 用途 | ソースコードの入手先 |
|---|---|---|---|---|
| Python | 3.13 | PSF License 2.0 | 実行環境 | https://www.python.org/downloads/source/ |
| PySide6 / shiboken6（Qt for Python）・Qt 6 | 6.12.0 | LGPL-3.0（GPL-2.0 / GPL-3.0 との選択） | 画面（GUI） | https://code.qt.io/cgit/pyside/pyside-setup.git/ ／ https://download.qt.io/official_releases/qt/ |
| PyMuPDF / MuPDF | 2.2 | AGPL-3.0（Artifex 社の商用ライセンスとの選択） | PDF の墨消し・再生成 | https://github.com/pymupdf/PyMuPDF ／ https://mupdf.com/releases |
| lxml（libxml2・libxslt を含む） | 6.2.0 | BSD-3-Clause（libxml2・libxslt は MIT） | Office 内部 XML の解析 | https://github.com/lxml/lxml |
| Pillow（libjpeg・libpng・zlib・FreeType 等を含む） | 13.0.0 | MIT-CMU（同梱ライブラリは各ライセンス） | 画像の塗りつぶし | https://github.com/python-pillow/Pillow |
| cryptography（OpenSSL を含む） | 50.0.2 | Apache-2.0 または BSD-3-Clause（OpenSSL は Apache-2.0） | 対応表の暗号化 | https://github.com/pyca/cryptography |
| cffi / pycparser | 2.1.1 / 3.12 | MIT-0 / BSD-3-Clause | cryptography の依存 | https://github.com/python-cffi/cffi |
| PyYAML | 6.0.4 | MIT | YAML の構文検証 | https://github.com/yaml/pyyaml |
| boto3 / botocore / s3transfer | 1.44.13 / 1.44.13 / 0.19.3 | Apache-2.0（NOTICE あり） | Amazon Bedrock 連携（任意機能） | https://github.com/boto/boto3 |
| jmespath / python-dateutil / six / urllib3 | 1.1.0 / 2.9.0.post0 / 1.17.0 / 2.8.0 | MIT / Apache-2.0・BSD / MIT / MIT | boto3 の依存 | PyPI の各ページ |
| python-docx / python-pptx / openpyxl（et_xmlfile） | 1.2.0 / 1.0.2 / 3.1.5 | MIT | 出力ファイルの読込検証 | PyPI の各ページ |
| setuptools（pkg_resources・同梱の tomli 等を含む） | 84.2.1 | MIT | PyInstaller が同梱 | https://github.com/pypa/setuptools |
| certifi | 2026.11.20 | MPL-2.0 | botocore の証明書束（改変なし） | https://github.com/certifi/python-certifi |
| idna / packaging / typing_extensions / defusedxml | 3.20 / 26.4 / 4.16.0 / 0.7.1 | BSD-3-Clause / Apache-2.0 または BSD-2-Clause / PSF-2.0 / PSF | 依存ライブラリ | PyPI の各ページ |
| XlsxWriter | 3.3.4 | BSD-2-Clause | ダッシュボードの Excel 出力 | https://github.com/jmcnamara/XlsxWriter |
| OpenSSL（Python の ssl / hashlib） | 3.x | Apache-2.0 | 暗号ライブラリ | https://www.openssl.org/source/ |
| SQLite | 3.49 | パブリックドメイン | 処理履歴（ダッシュボード） | https://sqlite.org/download.html |
| libffi | 3.4 | MIT | Python の ctypes | https://github.com/libffi/libffi |
| Microsoft Visual C++ ランタイム（VCRUNTIME140.dll 等） | 14.x | Microsoft ソフトウェアライセンス条項（再頒布可能ファイル） | Python の実行に必要 | （ソース非公開・再頒布許諾の範囲で同梱） |

## 同梱していないもの（利用者が別途導入する任意機能）

| ソフトウェア | ライセンス | 用途 |
|---|---|---|
| Tesseract OCR | Apache-2.0 | 画像内文字の OCR（`vendor\tesseract` に置いてビルドした場合のみ同梱。その場合は Tesseract のライセンス文も添付すること） |
| Ollama / ローカル AI モデル | Ollama: MIT。モデルはそれぞれのライセンス | ローカル AI による検出（任意） |
| spaCy / GiNZA | MIT（モデルは各ライセンス） | 固有表現抽出（任意） |
| Amazon Bedrock（AWS のクラウドサービス） | AWS の利用規約・各モデル提供元の規約 | クラウド AI による検出（任意・初期状態は無効） |

## ビルドにだけ使うもの（配布物には含まれない）

| ソフトウェア | ライセンス | 備考 |
|---|---|---|
| PyInstaller | GPL-2.0（ブートローダー例外付き） | 例外条項により、生成した実行ファイルを任意のライセンスで配布できる |
| Inno Setup | Inno Setup License（修正 BSD 系） | インストーラーの作成 |
| pytest / bandit / pip-audit / pip-licenses | MIT / Apache-2.0 / Apache-2.0 / MIT | テスト・検査 |

## LGPL（PySide6 / Qt）に関する補足

- SecMask は PyInstaller の onedir 形式で配布しており、Qt / PySide6 のライブラリ（`_internal\PySide6\*.dll` 等）は
  独立したファイルとして動的に読み込まれます。利用者は、互換性のある別の版の Qt / PySide6 に差し替えて実行できます。
- Qt / PySide6 を改変していません。ソースコードは上表の入手先から取得できます。

## AGPL（PyMuPDF）に関する補足

- PyMuPDF は AGPL-3.0 で提供されています。SecMask はこれを組み込んで配布するため、
  **SecMask 本体も AGPL-3.0（or later）で公開し、対応するソースコードを GitHub で提供しています。**
- SecMask を改変して配布する場合は、改変後のソースコードも AGPL-3.0 で提供する必要があります。
- AGPL を受け入れられない形（ソースを公開しない改変版の配布など）で利用する場合は、
  Artifex 社の商用ライセンスを取得するか、PyMuPDF を別のライブラリに置き換える必要があります。
