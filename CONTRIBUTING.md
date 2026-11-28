# 開発への参加方法（CONTRIBUTING）

SecMask への不具合報告・改善提案・プルリクエストを歓迎します。

## はじめに必ずお読みください

- **実際の機密情報・個人情報・顧客の資料を、Issue・プルリクエスト・テストデータに含めないでください。**
  テストやサンプルには、架空のデータ（`example.com` / `example.jp` などの例示用ドメイン、`192.0.2.0/24` などの例示用 IP、
  AWS の例示キー `AKIAIOSFODNN7EXAMPLE` など）を使ってください。
- セキュリティ上の問題は Issue ではなく [SECURITY.md](SECURITY.md) の方法で報告してください。

## 不具合報告・要望

Issues のテンプレート（不具合報告／機能要望）に沿って記入してください。

## 開発環境

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
$env:QT_QPA_PLATFORM = "offscreen"
python -m pytest -q
```

## プルリクエストの前に

1. テストがすべて成功すること：`python -m pytest -q`
2. 機密情報の混入がないこと：`python tools/audit_public_tree.py`
3. 静的解析：`python -m bandit -c pyproject.toml -r secmask`
4. マスキング品質の評価（検出ロジックを変更した場合）：`python tools/eval_masking_quality.py` の結果を添えてください
5. 依存ライブラリを追加する場合は、ライセンスが AGPL-3.0 と両立することを確認し、`THIRD_PARTY_NOTICES.md` を更新してください

## 方針

- **安全側に倒す**：機密情報が残る可能性がある場合は「自動検証完了」と表示しない
- **外部通信を増やさない**：新しい通信を追加する場合は、初期状態で無効にし、`PRIVACY.md` に送信先と内容を記載する
- **ログ・履歴に原文を残さない**
- 大規模なリファクタリングより、分かりやすさと操作の安全性を優先する

## ライセンス

プルリクエストとして提出された変更は、本プロジェクトのライセンス（AGPL-3.0-or-later）で提供されることに同意したものとみなします。
