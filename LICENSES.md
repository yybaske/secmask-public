# ライセンスについて

## SecMask 本体

SecMask は **GNU Affero General Public License v3.0 or later（AGPL-3.0-or-later）** で公開しています。
全文は [LICENSE](LICENSE) を参照してください。

```
SecMask - 機密情報マスキングツール
Copyright (C) 2026 SecMask contributors

This program is free software: you can redistribute it and/or modify it under the terms of the
GNU Affero General Public License as published by the Free Software Foundation, either version 3
of the License, or (at your option) any later version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without
even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
```

### 利用者にとっての意味（わかりやすい説明・法的助言ではありません）

- **無料で使えます。** 個人・会社・官公庁を問わず、業務での利用も自由です。
- **配布・改変もできます。** ただし、改変版を配布する（ネットワーク越しに使わせる場合を含む）ときは、
  改変後のソースコードを同じ AGPL-3.0 で公開する必要があります。
- **無保証です。** マスキング結果は必ず目視で確認してから共有してください。

### AGPL-3.0 を選んだ理由

SecMask は PDF の処理に PyMuPDF（AGPL-3.0 または Artifex 社の商用ライセンス）を組み込んでいます。
商用ライセンスを取得せずに配布するには、SecMask 全体を AGPL と両立するライセンスで公開する必要があるため、
AGPL-3.0-or-later を採用しています。その他の同梱ライブラリ（LGPL-3.0・Apache-2.0・BSD・MIT・PSF 等）は
いずれも AGPL-3.0 と両立します。

## 同梱しているライブラリ

一覧・版・ソースコードの入手先は [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) を、
ライセンス文書の全文は配布物の `licenses\` フォルダ（`licenses\INDEX.txt`）を参照してください。

| ライブラリ | ライセンス | 配布時の対応 |
|---|---|---|
| PyMuPDF / MuPDF | AGPL-3.0 / 商用 | SecMask 本体を AGPL-3.0 で公開し、ソースコードを提供 |
| PySide6 / Qt | LGPL-3.0 | onedir 形式（動的リンク・差し替え可能）で配布。LGPL-3.0 / GPL-3.0 全文を同梱 |
| boto3 / botocore | Apache-2.0 | LICENSE・NOTICE を同梱 |
| cryptography | Apache-2.0 / BSD-3-Clause | LICENSE を同梱 |
| lxml / Pillow / PyYAML / openpyxl / python-docx / python-pptx 等 | BSD / MIT 系 | 著作権表示・ライセンス文を同梱 |
| Python | PSF | LICENSE.txt を同梱 |
| Tesseract OCR（任意・既定では同梱しない） | Apache-2.0 | 同梱してビルドする場合はライセンス文を添付 |
