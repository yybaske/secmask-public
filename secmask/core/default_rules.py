"""組み込み検出ルール定義（マスキングルール定義の原本）。

type:
  regex      正規表現（group で指定した捕捉グループをマスク）
  context    項目名ラベル + 値（"氏名：xxx"、JSON/YAML/XML のキー、CSV/Excel の列見出し）
  dictionary 辞書（entries）
  builtin    Python 実装の検出器（builtin で名前を指定）

docs/マスキングルール定義.md はこのファイルから tools/gen_rule_doc.py で生成する。
"""
from __future__ import annotations

PREFS = (
    "北海道|青森県|岩手県|宮城県|秋田県|山形県|福島県|茨城県|栃木県|群馬県|埼玉県|千葉県|東京都|"
    "神奈川県|新潟県|富山県|石川県|福井県|山梨県|長野県|岐阜県|静岡県|愛知県|三重県|滋賀県|京都府|"
    "大阪府|兵庫県|奈良県|和歌山県|鳥取県|島根県|岡山県|広島県|山口県|徳島県|香川県|愛媛県|高知県|"
    "福岡県|佐賀県|長崎県|熊本県|大分県|宮崎県|鹿児島県|沖縄県"
)

# 固有名に使われる文字（漢字・カタカナ・英数字・長音・中黒・&）
NAMECH = r"[一-龥々〆ヵヶァ-ヴーA-Za-z0-9０-９Ａ-Ｚａ-ｚ・&＆]"
CORP_FORMS = (
    r"株式会社|有限会社|合同会社|合資会社|合名会社|一般社団法人|一般財団法人|公益社団法人|"
    r"公益財団法人|独立行政法人|国立研究開発法人|国立大学法人|学校法人|医療法人|社会福祉法人|"
    r"特定非営利活動法人|NPO法人"
)

R = []


def rule(id, name, category, type="regex", **kw):
    d = {"id": id, "name": name, "category": category, "type": type, "builtin_rule": True,
         "enabled": kw.pop("enabled", True)}
    d.update(kw)
    R.append(d)


# =========================== 個人情報 ===========================
rule("email", "メールアドレス", "EMAIL",
     pattern=r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]+@(?:[A-Za-z0-9\-]+\.)+[A-Za-z]{2,24}(?![A-Za-z0-9\-])",
     confidence=0.97)
rule("phone_jp", "電話番号（国内・ハイフン区切り）", "PHONE",
     pattern=r"(?<![0-9A-Za-z\-])0\d{1,4}[-－‐ー(（]\d{1,4}[-－‐ー)）]\d{3,4}(?![0-9A-Za-z\-])",
     validator="not_all_same_digit", confidence=0.9)
rule("phone_intl", "電話番号（国際表記）", "PHONE",
     pattern=r"(?<![\w+])\+\d{1,3}[\s\-]?\(?\d{1,4}\)?(?:[\s\-]?\d{2,4}){2,3}(?!\d)", confidence=0.85)
rule("phone_plain", "電話番号（ハイフンなし携帯・固定）", "PHONE",
     pattern=r"(?<![0-9A-Za-z])(?:0[5789]0\d{8}|0[1-9]\d{8})(?![0-9A-Za-z])",
     validator="not_all_same_digit", confidence=0.6)
rule("postal_mark", "郵便番号（〒付き）", "POSTAL", pattern=r"〒\s?\d{3}[-－]\d{4}", confidence=0.97)
rule("postal_plain", "郵便番号（数字のみ）", "POSTAL",
     pattern=r"(?<![0-9A-Za-z\-.:/])\d{3}-\d{4}(?![0-9A-Za-z\-.:/])", confidence=0.5)
rule("address_jp", "住所（都道府県から始まる）", "ADDRESS",
     pattern=r"(?:" + PREFS + r")[^\s、。,，「」()（）\"'<>|]{2,40}"
             r"(?:[ 　][^\s、。,，「」()（）\"'<>|]{1,20}(?:ビル|ビルディング|マンション|ハイツ|コーポ|タワー|プラザ|棟|号室|[0-9０-９]+[FＦ階]))?",
     confidence=0.85)
rule("my_number", "個人番号（チェックデジット検証）", "PERSONAL_ID",
     pattern=r"(?<![0-9A-Za-z])\d{4}[ \-]?\d{4}[ \-]?\d{4}(?![0-9A-Za-z])", validator="my_number", confidence=0.7)
rule("credit_card", "クレジットカード番号（Luhn検証）", "CREDIT_CARD",
     pattern=r"(?<![0-9A-Za-z\-])(?:\d[ \-]?){12,18}\d(?![0-9A-Za-z\-])", validator="luhn", confidence=0.95)
rule("bank_account", "銀行口座（種別＋口座番号）", "BANK",
     pattern=r"(?:普通|当座|貯蓄)(?:預金)?\s*(?:口座)?\s*(?:No\.?|番号)?\s*[:：]?\s*\d{7}(?!\d)", confidence=0.9)
rule("bank_name", "銀行・支店名", "BANK",
     pattern=NAMECH + r"{1,12}(?:銀行|信用金庫|信用組合)(?:\s?" + NAMECH + r"{1,10}支店)?", confidence=0.6)
rule("person_ja", "日本語氏名（姓辞書＋敬称・文脈）", "PERSON", type="builtin", builtin="ja_person",
     confidence=0.7, detect_method="固有表現抽出")
rule("person_en", "英語氏名（敬称・名辞書）", "PERSON", type="builtin", builtin="en_person",
     confidence=0.65, detect_method="固有表現抽出")
rule("nlp_ner", "ローカルNLPモデル（GiNZA/spaCy：導入時のみ有効）", "PERSON", type="builtin",
     builtin="nlp_ner", confidence=0.6, detect_method="ローカルNLPモデル")

# 項目名（ラベル）＋値
rule("ctx_person", "氏名（項目名）", "PERSON", type="context", value="name", confidence=0.9,
     labels=["氏名", "名前", "お名前", "担当者", "担当者名", "責任者", "作成者", "承認者", "記入者", "申請者",
             "依頼者", "連絡先氏名", "代表者", "フリガナ", "ふりがな", "氏名カナ", "姓名", "社員名",
             "full name", "fullname", "name", "author", "owner", "contact", "assignee", "requester",
             "first_name", "last_name", "firstname", "lastname", "display_name", "displayname", "creator",
             "lastmodifiedby", "last_modified_by", "manager", "initials", "reviewer", "approver"])
rule("ctx_email", "メールアドレス（項目名）", "EMAIL", type="context", value="token", confidence=0.9,
     labels=["メールアドレス", "メール", "e-mail", "email", "mail", "mail_address"])
rule("ctx_phone", "電話番号（項目名）", "PHONE", type="context", value="digits", confidence=0.9,
     labels=["電話番号", "電話", "携帯番号", "携帯", "TEL", "FAX", "内線", "phone", "tel", "mobile"])
rule("ctx_address", "住所（項目名）", "ADDRESS", type="context", value="line", confidence=0.9,
     labels=["住所", "所在地", "現住所", "送付先", "お届け先", "address"])
rule("ctx_birth", "生年月日（項目名）", "BIRTHDATE", type="context", value="date", confidence=0.95,
     labels=["生年月日", "誕生日", "生誕", "DOB", "date of birth", "birthday", "birth_date", "birthdate"])
rule("ctx_employee", "社員番号（項目名）", "EMPLOYEE_ID", type="context", value="token", confidence=0.9,
     labels=["社員番号", "社員No", "社員ID", "従業員番号", "職員番号", "従業員ID", "employee id",
             "employee_id", "employee_no", "emp_no", "staff id"])
rule("ctx_personal_id", "個人識別番号（項目名）", "PERSONAL_ID", type="context", value="token",
     confidence=0.95, labels=["個人番号", "マイナンバー", "旅券番号", "パスポート番号", "免許証番号",
                              "運転免許証番号", "保険証番号", "被保険者番号", "基礎年金番号", "passport"])
rule("ctx_bank", "口座番号（項目名）", "BANK", type="context", value="token", confidence=0.9,
     labels=["口座番号", "口座No", "振込先口座", "account number", "account_no"])
rule("ctx_card", "カード番号（項目名）", "CREDIT_CARD", type="context", value="digits", confidence=0.9,
     labels=["カード番号", "クレジットカード番号", "card number", "card_no"])
rule("employee_pattern", "社員番号（EMP-12345形式の例）", "EMPLOYEE_ID",
     pattern=r"(?<![A-Za-z0-9])(?:EMP|SYA)[-_]?\d{4,8}(?![A-Za-z0-9])", confidence=0.7)

# =========================== 企業・組織 ===========================
rule("company_ja_prefix", "企業名（前株：株式会社○○）", "COMPANY",
     pattern=r"(?<![一-龥々ァ-ヴーA-Za-z0-9０-９Ａ-Ｚａ-ｚ・&＆])(?:" + CORP_FORMS + r")\s?" + NAMECH + r"{1,20}", confidence=0.85)
rule("company_ja_suffix", "企業名（後株：○○株式会社）", "COMPANY",
     pattern=r"(?<!&)" + NAMECH + r"{1,20}\s?(?:" + CORP_FORMS + r")", confidence=0.85)
rule("company_ja_abbr", "企業名（(株)○○ / ○○(株)）", "COMPANY",
     pattern=r"(?:[（(]株[)）]|㈱|[（(]有[)）]|㈲)\s?" + NAMECH + r"{1,20}|" + NAMECH + r"{1,20}(?:[（(]株[)）]|㈱|[（(]有[)）]|㈲)",
     confidence=0.85)
rule("company_en", "企業名（英語：Inc./Corp./Co., Ltd.）", "COMPANY",
     pattern=r"(?<![A-Za-z])[A-Z][A-Za-z0-9&\-]*(?:\s[A-Z][A-Za-z0-9&\-]*){0,4},?\s(?:Inc\.|Corp\.|Corporation|Co\.,\s?Ltd\.|Ltd\.|LLC|K\.K\.|GmbH|Holdings|Limited)",
     confidence=0.8)
rule("gov_org", "官公庁", "GOV_ORG",
     pattern=r"内閣府|総務省|法務省|外務省|財務省|文部科学省|厚生労働省|農林水産省|経済産業省|国土交通省|"
             r"環境省|防衛省|デジタル庁|金融庁|消費者庁|こども家庭庁|復興庁|警察庁|国税庁|気象庁|特許庁|"
             r"[一-龥]{1,6}(?:県庁|都庁|府庁|道庁|市役所|区役所|町役場|村役場|警察署|税務署|消防署)",
     confidence=0.8)
rule("department", "部署名（○○部/課/室）", "DEPARTMENT",
     pattern=r"(?<![一-龥ァ-ヴー])(?!(?:全|一|内|外|上|下|頭|幹|細|局|患|前|後|半|大|本|各|当|同|他|本社)[部課室])"
             r"[一-龥ァ-ヴー]{2,12}(?:本部|事業部|統括部|部門|部|課|室|グループ|チーム)(?![一-龥ァ-ヴー])",
     confidence=0.45)
rule("site", "拠点名（○○支店/営業所/工場 等）", "LOCATION",
     pattern=r"[一-龥ァ-ヴー]{1,10}(?:支店|支社|営業所|事業所|工場|研究所|データセンター|物流センター|本社|出張所)",
     confidence=0.55)
rule("project_suffix", "プロジェクト名（○○プロジェクト）", "PROJECT",
     pattern=r"(?<![一-龥ァ-ヴーA-Za-z0-9])(?!(?:本|当|同|新|全|各|次期|今回|前回|弊社|御社|貴社)プロジェクト)"
             # 一般公開版: 改行をまたがない（[ 　]?）・「PJ001」のような番号（仮名化後の文字列）を名称と見なさない
             r"[「『]?[A-Za-z0-9ァ-ヴー一-龥]{2,20}[」』]?[ 　]?(?:プロジェクト|PJ(?![0-9０-９]))(?![A-Za-z])",
     confidence=0.45)
rule("ctx_company", "企業名・顧客名（項目名）", "CUSTOMER", type="context", value="line", confidence=0.9,
     labels=["顧客名", "顧客", "お客様名", "取引先", "取引先名", "会社名", "企業名", "法人名", "社名", "委託元",
             "委託先", "発注者", "受注者", "ベンダー名", "customer", "client", "company", "company_name",
             "vendor"])
rule("ctx_department", "部署名（項目名）", "DEPARTMENT", type="context", value="line", confidence=0.85,
     labels=["部署", "部署名", "所属", "所属部署", "部門", "部課", "department", "dept", "division"])
rule("ctx_site", "拠点名（項目名）", "LOCATION", type="context", value="line", confidence=0.85,
     labels=["拠点", "拠点名", "事業所", "支店名", "設置場所", "site", "location"])
rule("ctx_project", "プロジェクト名（項目名）", "PROJECT", type="context", value="title", confidence=0.9,
     labels=["プロジェクト名", "案件名", "PJ名", "システム名", "業務名", "project", "project_name"])
rule("ctx_case", "案件識別子（項目名）", "CASE_ID", type="context", value="token", confidence=0.9,
     labels=["案件番号", "案件ID", "案件No", "プロジェクトコード", "PJコード", "管理番号", "チケット番号",
             "project code", "project_code", "case id"])
rule("ctx_contract", "契約情報（項目名）", "CONTRACT", type="context", value="line", confidence=0.9,
     labels=["契約番号", "契約No", "注文番号", "発注番号", "見積番号", "請求番号", "契約名", "契約期間",
             "contract", "contract_no", "po number"])
rule("case_pattern", "案件識別子（ABC-2024-001形式）", "CASE_ID",
     pattern=r"(?<![A-Za-z0-9\-])[A-Z]{2,6}-\d{4}-\d{2,6}(?![A-Za-z0-9\-])", confidence=0.55)
rule("amount", "金額（円・￥表記）", "AMOUNT",
     pattern=r"[¥￥]\s?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\d,])\d{1,3}(?:,\d{3})+\s?(?:円|万円|千円)|"
             r"(?<![\d.])\d+(?:\.\d+)?\s?(?:億円|万円|千円)",
     confidence=0.6)
rule("ctx_amount", "見積金額（項目名）", "AMOUNT", type="context", value="money", confidence=0.85,
     labels=["見積金額", "見積額", "契約金額", "受注金額", "発注金額", "請求金額", "合計金額", "総額",
             "単価", "予算", "price", "amount"])

# =========================== システム関連 ===========================
rule("ipv4", "IPv4アドレス", "IP_ADDRESS",
     # v1.4.0: 「Chrome/120.0.0.0」のような製品名/版番号（英字＋/の直後）は除く（URL の //10.0.0.1 は対象のまま）
     #         「version 2.10.0.1」「v1.2.3.4」のような版番号の表記も除く
     pattern=r"(?<![\d.])(?<![A-Za-z]/)(?<![vV])(?<![Vv]ersion )(?<!VERSION )(?<![Vv]er\. )(?<![Vv]er )"
             r"(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?(?![\d.])", validator="ipv4_cidr",
     confidence=0.9)
rule("ipv6", "IPv6アドレス", "IP_ADDRESS",
     pattern=r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Fa-f:])",
     validator="ipv6", confidence=0.85)
rule("mac", "MACアドレス", "MAC_ADDRESS",
     pattern=r"(?<![0-9A-Fa-f:\-])(?:[0-9A-Fa-f]{2}[:\-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:\-])", confidence=0.95)
rule("url", "URL", "URL",
     pattern=r"(?:https?|ftp|ftps|sftp|ssh|smb|ldap|ldaps)://[^\s<>\"'）)」』\]|`]+", confidence=0.9)
rule("fqdn", "FQDN・ドメイン名", "FQDN",
     pattern=r"(?<![\w.@\-/])(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}(?![\w\-])",
     validator="fqdn", confidence=0.75)
rule("hostname_pattern", "ホスト名（prd-web-01 形式）", "HOSTNAME",
     pattern=r"(?<![\w.\-/])[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*[-_][A-Za-z]*\d{2,3}(?![\w\-.])",
     validator="hostname", confidence=0.5)
# v1.4.0: ログ向け
rule("win_user_sid", "Windows のユーザー・グループ SID（ドメイン固有）", "USER_ID",
     # S-1-5-21-<ドメイン識別子3つ>-<RID>。S-1-5-18 等の既定の SID は対象外
     pattern=r"(?<![\w-])S-1-5-21-\d{1,10}-\d{1,10}-\d{1,10}(?:-\d{1,10})?(?![\w-])", confidence=0.9)
rule("access_log_user", "アクセスログの認証ユーザー（Apache / NCSA 形式）", "USER_ID",
     # 「IP - ユーザー名 [日時] "要求"」の3列目。「-」（未認証）は対象外
     pattern=r"(?m)^\S+ \S+ ([^\s\[\]\"\-][^\s\[\]\"]{0,63}) \[\d{1,2}/\w{3}/\d{4}:", group=1, confidence=0.85)
rule("unix_auth_user", "Linux 認証ログのユーザー名（sshd / sudo / pam）", "USER_ID",
     # 総当たりで試された一般的な名前（root・admin 等）は機密ではないため対象外（validator）
     pattern=r"(?:(?:Accepted|Failed) \w+ for (?:invalid user )?|[Ii]nvalid user |for user |sudo:\s+|su: \(to \w+\) |"
             r"session (?:opened|closed) for user )([A-Za-z_][\w.\-@]{0,63}?)(?=[\s(:]|$)",
     group=1, validator="not_generic_user", confidence=0.85)
rule("win_path", "ファイルパス（Windows / UNC）", "FILE_PATH",
     pattern=r"(?<![\w])[A-Za-z]:\\[^\s\"'<>|*?\r\n]*|\\\\[A-Za-z0-9.\-_$]+\\[^\s\"'<>|*?\r\n]*",
     confidence=0.8)
rule("unix_path", "ファイルパス（Unix）", "FILE_PATH",
     pattern=r"(?<![\w/.~])(?:~|/(?:home|Users|var|etc|opt|srv|mnt|data|usr|tmp|root|app|apps|export))(?:/[\w.\-@]+)+",
     confidence=0.7)
rule("guid", "テナント・リソース識別子（GUID）", "TENANT_ID",
     pattern=r"(?<![0-9A-Fa-f\-{])[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}(?![0-9A-Fa-f\-}])",
     confidence=0.65)
rule("jdbc", "データベース接続文字列（JDBC/URI）", "DB_CONN",
     pattern=r"jdbc:[a-z0-9]+:[^\s\"'<>`]+|(?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|mariadb|redis|sqlserver|oracle|amqp)://[^\s\"'<>`]+",
     confidence=0.95)
rule("ado_conn", "データベース接続文字列（ADO.NET/ODBC）", "DB_CONN",
     pattern=r"(?i)(?:Server|Data Source|Host|Address)\s*=\s*[^;\"'\r\n]+;(?:\s*[A-Za-z ]+\s*=\s*[^;\"'\r\n]*;?){1,12}",
     confidence=0.9)
rule("ctx_host", "ホスト名・サーバー名（項目名）", "HOSTNAME", type="context", value="token", confidence=0.85,
     labels=["ホスト名", "ホスト", "サーバー名", "サーバ名", "サーバー", "サーバ", "コンピューター名",
             "コンピュータ名", "hostname", "host", "server", "server_name", "computer name", "node",
             # v1.4.0: ログ（FortiGate・Windows イベント・Splunk 等）の項目名
             "srcname", "dstname", "devname", "workstation name", "workstation", "caller computer name",
             "computername", "src_host", "dest_host", "dvc_host", "client_name"])
rule("ctx_ip", "IPアドレス（項目名）", "IP_ADDRESS", type="context", value="token", confidence=0.85,
     labels=["IPアドレス", "IP", "ip_address", "ipaddress", "gateway", "ゲートウェイ", "サブネット"])
rule("ctx_instance", "インスタンス名（項目名）", "INSTANCE", type="context", value="token", confidence=0.85,
     labels=["インスタンス名", "インスタンス", "instance", "instance_name", "instance_id", "DBインスタンス"])
rule("ctx_tenant", "テナント識別子（項目名）", "TENANT_ID", type="context", value="token", confidence=0.9,
     labels=["テナントID", "テナント", "tenant", "tenant_id", "tenantid", "subscription id",
             "subscription_id", "サブスクリプションID", "directory id", "組織ID", "org id"])
rule("ctx_userid", "ユーザーID（項目名）", "USER_ID", type="context", value="token", confidence=0.85,
     labels=["ユーザーID", "ユーザID", "ユーザー名", "ユーザ名", "ログインID", "アカウント", "アカウント名",
             "user id", "userid", "user_id", "username", "user_name", "login", "login_id", "account", "uid",
             "user", "caller_id", "opened_by", "assigned_to", "sys_created_by", "sys_updated_by", "requested_for",
             "resolved_by", "closed_by",
             "srcuser", "dstuser", "src_user", "dest_user", "account name"])  # v1.4.0: ログの項目名
rule("ctx_domain", "ドメイン名（項目名）", "FQDN", type="context", value="token", confidence=0.85,
     labels=["ドメイン名", "domain", "domain_name", "ADドメイン"])
rule("ctx_db", "データベース接続情報（項目名）", "DB_CONN", type="context", value="line", confidence=0.9,
     labels=["接続文字列", "接続先", "connection string", "connectionstring", "connection_string", "dsn",
             "database_url", "db_url", "jdbc_url"])
rule("ctx_sysid", "システム識別子（項目名）", "SYSTEM_ID", type="context", value="token", confidence=0.8,
     labels=["システムID", "システムコード", "環境ID", "リソースID", "resource id", "resource_id", "arn",
             "account id", "account_id", "アカウントID",
             "devid", "device id", "device_id", "serial", "serialno", "serial number", "シリアル番号", "製造番号"])

# =========================== 認証・機密 ===========================
rule("private_key_block", "秘密鍵（PEMブロック）", "PRIVATE_KEY", detect_method="認証情報特徴",
     pattern=r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
     confidence=0.99)
rule("private_key_header", "秘密鍵（ヘッダー行・分割記載）", "PRIVATE_KEY", detect_method="認証情報特徴",
     pattern=r"-----(?:BEGIN|END) [A-Z ]*PRIVATE KEY-----", confidence=0.95)
rule("base64_block_line", "秘密鍵・証明書の断片（長いBase64行）", "PRIVATE_KEY", detect_method="認証情報特徴",
     pattern=r"(?m)^[A-Za-z0-9+/]{60,}={0,2}$", confidence=0.6)
rule("aws_key", "AWSアクセスキーID", "API_KEY", detect_method="認証情報特徴",
     pattern=r"(?<![A-Z0-9])(?:AKIA|ASIA|AGPA|AIDA|AROA)[A-Z0-9]{16}(?![A-Z0-9])", confidence=0.98)
rule("github_token", "GitHubトークン", "ACCESS_TOKEN", detect_method="認証情報特徴",
     pattern=r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})", confidence=0.99)
rule("slack_token", "Slackトークン", "ACCESS_TOKEN", detect_method="認証情報特徴",
     pattern=r"xox[abprs]-[A-Za-z0-9\-]{10,}", confidence=0.98)
rule("google_api_key", "Google APIキー", "API_KEY", detect_method="認証情報特徴",
     pattern=r"AIza[0-9A-Za-z\-_]{35}", confidence=0.98)
rule("stripe_key", "決済サービス秘密鍵（sk_live等）", "API_KEY", detect_method="認証情報特徴",
     pattern=r"(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,}", confidence=0.97)
rule("openai_like_key", "生成AIサービス等のAPIキー（sk-形式）", "API_KEY", detect_method="認証情報特徴",
     pattern=r"(?<![A-Za-z0-9])sk-(?:[A-Za-z0-9_\-]{2,20}-)?[A-Za-z0-9_\-]{20,}", confidence=0.9)
rule("jwt", "JWT（アクセストークン）", "ACCESS_TOKEN", detect_method="認証情報特徴",
     pattern=r"eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}", confidence=0.97)
rule("azure_key", "Azureストレージキー/SAS", "API_KEY", detect_method="認証情報特徴",
     pattern=r"(?i)(?:AccountKey|SharedAccessKey)\s*=\s*([A-Za-z0-9+/=]{20,})|[?&]sig=([A-Za-z0-9%+/=]{20,})",
     group="any", confidence=0.95)
rule("auth_header", "Authorizationヘッダー", "AUTH_HEADER", detect_method="認証情報特徴",
     pattern=r"(?i)(?:Authorization|Proxy-Authorization)\s*[:=]\s*[\"']?((?:Bearer|Basic|Digest|Token|Negotiate|NTLM|AWS4-HMAC-SHA256)\s+[^\s\"'<>]+)",
     group=1, confidence=0.98)
rule("bearer", "Bearerトークン", "ACCESS_TOKEN", detect_method="認証情報特徴",
     pattern=r"(?<![A-Za-z])Bearer\s+([A-Za-z0-9\-._~+/]{16,}=*)", group=1, confidence=0.9)
rule("uri_credential", "URL・接続文字列に含まれる認証情報", "CONN_CREDENTIAL", detect_method="認証情報特徴",
     pattern=r"[a-z][a-z0-9+.\-]*://[^\s:/@\"']+:([^\s@/\"']+)@", group=1, confidence=0.97)
rule("conn_password", "接続文字列のPassword=値", "CONN_CREDENTIAL", detect_method="認証情報特徴",
     # v1.4.0: Linux のログの「PWD=/home/…」（作業ディレクトリ）はパスワードではない（パスはファイルパスとして検出）
     pattern=r"(?i)(?:Password|Pwd)\s*=\s*(?!/(?:home|root|usr|var|etc|opt|tmp|srv|mnt|data|app|apps)(?:/|\s|;|$))([^;\"'\s]+)",
     group=1, confidence=0.95)
rule("ctx_password", "パスワード（項目名）", "PASSWORD", type="context", value="token", confidence=0.95,
     detect_method="認証情報特徴",
     labels=["パスワード", "暗証番号", "パスフレーズ", "初期パスワード", "PW", "password", "passwd", "pwd",
             "pass", "passphrase", "db_password", "admin_password"])
rule("ctx_apikey", "APIキー（項目名）", "API_KEY", type="context", value="token", confidence=0.95,
     detect_method="認証情報特徴",
     labels=["APIキー", "API key", "api_key", "apikey", "x-api-key", "subscription key", "access_key",
             "secret_key", "secret", "シークレット", "aws_secret_access_key", "aws_access_key_id"])
rule("ctx_token", "アクセストークン（項目名）", "ACCESS_TOKEN", type="context", value="token", confidence=0.95,
     detect_method="認証情報特徴",
     labels=["アクセストークン", "トークン", "access_token", "accesstoken", "token", "auth_token", "id_token",
             "session", "session_id", "cookie"])
rule("ctx_refresh", "リフレッシュトークン（項目名）", "REFRESH_TOKEN", type="context", value="token",
     confidence=0.96, detect_method="認証情報特徴",
     labels=["リフレッシュトークン", "refresh_token", "refreshtoken"])
rule("ctx_client_secret", "Client Secret（項目名）", "CLIENT_SECRET", type="context", value="token",
     confidence=0.97, detect_method="認証情報特徴",
     labels=["クライアントシークレット", "client_secret", "clientsecret", "client secret", "app_secret",
             "consumer_secret"])
rule("ctx_private_key", "秘密鍵（項目名）", "PRIVATE_KEY", type="context", value="token", confidence=0.95,
     detect_method="認証情報特徴", labels=["秘密鍵", "private_key", "privatekey", "ssh_key"])

# =========================== ServiceNow（任意） ===========================
rule("sn_instance_url", "ServiceNowインスタンス（*.service-now.com）", "SN_INSTANCE",
     pattern=r"(?<![A-Za-z0-9\-])([A-Za-z0-9\-]+)\.service-now\.com", group=1, confidence=0.95)
rule("sn_sys_id", "sys_id（32桁16進）", "SN_SYS_ID",
     pattern=r"(?<![0-9a-fA-F])[0-9a-f]{32}(?![0-9a-fA-F])", confidence=0.7)
rule("sn_scope", "Application Scope（x_会社_アプリ）", "SN_SCOPE",
     pattern=r"(?<![A-Za-z0-9_])x_[a-z0-9]{2,}_[a-z0-9_]+(?![A-Za-z0-9_])", confidence=0.8)
rule("ctx_sn_mid", "MID Server名（項目名）", "SN_MID", type="context", value="token", confidence=0.9,
     labels=["MID Server名", "MIDサーバー名", "MID Server", "MIDサーバー", "mid_server", "mid server name"])
rule("ctx_sn_domain", "ServiceNowドメイン識別子（項目名）", "SN_DOMAIN", type="context", value="token",
     confidence=0.85, labels=["sys_domain", "ドメイン識別子", "domain_id", "sys_domain_path"])
rule("ctx_sn_instance", "ServiceNowインスタンス名（項目名）", "SN_INSTANCE", type="context", value="token",
     confidence=0.85, labels=["インスタンスURL", "instance_url", "instance url"])

BUILTIN_RULES = R

# =========================== 除外辞書（初期値） ===========================
# ServiceNow 標準テーブル名・一般的な技術用語・ドキュメント用予約値は無条件にマスクしない（要件5.3）
DEFAULT_EXCLUSIONS = [
    "localhost", "127.0.0.1", "0.0.0.0", "::1", "255.255.255.0", "255.255.255.255",
    # ServiceNow 標準テーブル・用語
    "incident", "problem", "change_request", "change_task", "sc_request", "sc_req_item", "sc_task",
    "sc_cat_item", "task", "sys_user", "sys_user_group", "sys_user_role", "sys_user_has_role",
    "sys_group_has_role", "cmdb_ci", "cmdb_ci_server", "cmdb_ci_computer", "cmdb_ci_appl",
    "cmdb_ci_service", "cmdb_rel_ci", "kb_knowledge", "sys_db_object", "sys_dictionary", "sys_choice",
    "sys_properties", "sys_script", "sys_script_include", "sys_script_client", "sys_ui_policy",
    "sys_ui_action", "sys_ui_page", "sys_ui_script", "sys_security_acl", "sys_update_set",
    "sys_update_xml", "sys_audit", "sys_journal_field", "sys_attachment", "sys_email", "sysevent",
    "ecc_queue", "ecc_agent", "wf_workflow", "sys_hub_flow", "core_company", "cmn_location",
    "cmn_department", "cmn_cost_center", "alm_asset", "alm_hardware", "sys_domain", "sys_scope",
    "sys_app", "sys_id", "global", "MID Server", "Service Portal", "Flow Designer", "Business Rule",
    "Client Script", "Script Include", "UI Policy", "UI Action", "GlideRecord", "GlideAjax",
    "GlideSystem", "Update Set", "Integration Hub", "IntegrationHub", "Discovery", "Service Mapping",
    "CMDB", "ITSM", "ITOM", "HRSD", "CSM", "ServiceNow", "Now Platform",
    # 一般的技術用語・誤検出しやすい語
    "example.com", "example.jp", "example.co.jp", "example.invalid", "example.net", "example.org",
    "w3.org", "www.w3.org", "schemas.openxmlformats.org", "schemas.microsoft.com", "purl.org",
    "ns.adobe.com", "json-schema.org", "yaml.org",
    # 正規表現による除外（"re:" で始まる行）: 名前空間URI等
    r"re:^https?://(?:www\.)?(?:w3\.org|schemas\.openxmlformats\.org|schemas\.microsoft\.com|purl\.org|ns\.adobe\.com|json-schema\.org|yaml\.org)(?:/\S*)?$",
]
