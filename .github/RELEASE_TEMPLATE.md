## SecMask <版>

<!-- 下書きを公開する前に、この欄を書き換えてください（CHANGELOG.md の該当版を要約） -->

### 主な変更

- 

### ダウンロード

| ファイル | 説明 |
|---|---|
| `SecMask-Setup-<版>.exe` | **インストーラー版（おすすめ）**。管理者権限は不要です |
| `SecMask-<版>-portable.zip` | ポータブル版。展開して `SecMask.exe` を起動します（設定は同じフォルダの `data` に保存） |
| `SHA256SUMS.txt` | 改ざんがないかを確認するためのハッシュ値 |

動作環境：Windows 10 / 11（64 ビット）

### コード署名

- [ ] 署名済み（署名者：　　　　）
- [ ] 未署名 — 起動時に Windows SmartScreen の警告が表示される場合があります。README の「コード署名について」を参照してください。

### ハッシュ値の確認

```powershell
Get-FileHash .\SecMask-Setup-<版>.exe -Algorithm SHA256
```

結果が `SHA256SUMS.txt` の値と一致することを確認してください。

### ご注意

- 「自動検証完了」は機密情報の完全な除去を保証するものではありません。共有前に必ず内容を確認してください。
- クラウド AI（Amazon Bedrock）連携は初期状態で無効です。データの取り扱いは [PRIVACY.md](../blob/main/PRIVACY.md) を参照してください。
- ライセンス：AGPL-3.0-or-later。同梱ライブラリは THIRD_PARTY_NOTICES.md と配布物の `licenses\` フォルダを参照してください。
