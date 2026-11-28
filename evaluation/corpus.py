"""マスキング品質評価用の架空データ（正解付き）。

ここにある氏名・会社名・連絡先・IP アドレス・鍵などはすべて架空のものです。
  - メールのドメインは example.jp / example.com（例示用に予約されたドメイン）
  - AWS のキーは AWS 公式ドキュメントの例示値（…EXAMPLE）
  - クレジットカード番号はテスト用番号、個人番号はチェックデジットだけ正しい架空の番号

POSITIVES: マスキングされるべき値（分類つき）
NEGATIVES: マスキングされてはいけない値（一般語・技術用語・公開情報。誤検出の評価に使う）
"""

POSITIVES: list[tuple[str, str]] = [
    ("山田 太郎", "氏名"),
    ("佐藤 花子", "氏名"),
    ("John Smith", "氏名"),
    ("taro.yamada@kakuu-shoji.example.jp", "メールアドレス"),
    ("john.smith@example.com", "メールアドレス"),
    ("03-1234-5678", "電話番号"),
    ("090-1234-5678", "電話番号"),
    ("東京都千代田区架空町1-2-3", "住所"),
    ("株式会社架空商事", "企業名"),
    ("架空システムズ合同会社", "企業名"),
    ("オリオン計画", "案件名"),
    ("10.20.30.40", "IPアドレス"),
    ("172.16.5.10", "IPアドレス"),
    ("192.168.10.25", "IPアドレス"),
    ("prd-web-01.kakuu.local", "ホスト名"),
    ("AKIAIOSFODNN7EXAMPLE", "AWSアクセスキー"),
    ("wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "AWSシークレットキー"),
    ("Adm1n#2026", "パスワード"),
    ("X9fK2mQ7vL4pR8sT1wY6zB3n", "APIキー"),
    ("4111 1111 1111 1111", "クレジットカード番号"),
    ("123456789018", "個人番号"),
]

NEGATIVES: list[str] = [
    "販売管理システム", "incident", "localhost", "127.0.0.1", "Excel", "UTF-8", "TCP 443", "8.8.8.8",
    "Windows 11", "第3四半期", "要件定義", "バックアップ", "ServiceNow",
]

# 文書の本文（日本語・英数字混在）。POSITIVES / NEGATIVES の値をすべて含む
LINES: list[str] = [
    "販売管理システム 基本設計書（評価用・架空データ）",
    "顧客：株式会社架空商事　協力会社：架空システムズ合同会社",
    "プロジェクト名：オリオン計画（第3四半期に要件定義を完了する）",
    "担当者：山田 太郎（taro.yamada@kakuu-shoji.example.jp、電話 03-1234-5678）",
    "副担当：佐藤 花子（携帯 090-1234-5678）　住所：東京都千代田区架空町1-2-3",
    "Contact: John Smith (john.smith@example.com)",
    "本番Webサーバー：prd-web-01.kakuu.local（10.20.30.40）、DB：172.16.5.10、管理端末：192.168.10.25",
    "監視は localhost / 127.0.0.1 から TCP 443 で行う。DNS は 8.8.8.8 を利用する。",
    "aws_access_key_id = AKIAIOSFODNN7EXAMPLE",
    "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    "管理者パスワード：Adm1n#2026",
    "APIキー：X9fK2mQ7vL4pR8sT1wY6zB3n",
    "支払カード番号：4111 1111 1111 1111　個人番号：123456789018",
    "ServiceNow の incident テーブルと連携し、Excel（UTF-8）で出力する。Windows 11 でバックアップを取得する。",
]
