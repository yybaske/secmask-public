"""機密情報の分類定義（要件5）。

priority: 検出範囲が重なった場合に優先する度合い（大きいほど優先）。
pseudo:   仮名化時の接頭辞 または 形式維持仮名の生成方式。
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import Method, Risk

GROUP_PERSONAL = "個人情報"
GROUP_ORG = "企業・組織情報"
GROUP_SYSTEM = "システム関連情報"
GROUP_SECRET = "認証・機密情報"
GROUP_CUSTOM = "任意の機密情報"
GROUP_SERVICENOW = "ServiceNow固有情報"

GROUPS = [GROUP_PERSONAL, GROUP_ORG, GROUP_SYSTEM, GROUP_SECRET, GROUP_SERVICENOW, GROUP_CUSTOM]


@dataclass(frozen=True)
class Category:
    id: str
    name: str
    group: str
    risk: Risk
    default_method: Method
    pseudo: str
    priority: int = 50

    @property
    def is_credential(self) -> bool:
        return self.group == GROUP_SECRET


_C = Category
_CATEGORIES = [
    # --- 個人情報 ---
    _C("PERSON", "氏名", GROUP_PERSONAL, Risk.HIGH, Method.PSEUDONYM, "利用者", 60),
    _C("EMAIL", "メールアドレス", GROUP_PERSONAL, Risk.HIGH, Method.PSEUDONYM, "@email", 80),
    _C("PHONE", "電話番号", GROUP_PERSONAL, Risk.HIGH, Method.PSEUDONYM, "@phone", 75),
    _C("ADDRESS", "住所", GROUP_PERSONAL, Risk.HIGH, Method.PSEUDONYM, "住所", 65),
    _C("POSTAL", "郵便番号", GROUP_PERSONAL, Risk.MEDIUM, Method.PSEUDONYM, "@postal", 70),
    _C("BIRTHDATE", "生年月日", GROUP_PERSONAL, Risk.HIGH, Method.FIXED, "生年月日", 72),
    _C("EMPLOYEE_ID", "社員番号", GROUP_PERSONAL, Risk.MEDIUM, Method.PSEUDONYM, "社員番号", 70),
    _C("PERSONAL_ID", "個人識別番号", GROUP_PERSONAL, Risk.CRITICAL, Method.FIXED, "個人番号", 85),
    _C("BANK", "銀行口座情報", GROUP_PERSONAL, Risk.CRITICAL, Method.FIXED, "口座", 85),
    _C("CREDIT_CARD", "クレジットカード番号", GROUP_PERSONAL, Risk.CRITICAL, Method.FIXED, "カード", 90),
    # --- 企業・組織情報 ---
    _C("COMPANY", "企業名", GROUP_ORG, Risk.MEDIUM, Method.PSEUDONYM, "企業", 55),
    _C("CUSTOMER", "顧客名", GROUP_ORG, Risk.HIGH, Method.PSEUDONYM, "顧客", 58),
    _C("DEPARTMENT", "部署名", GROUP_ORG, Risk.LOW, Method.PSEUDONYM, "部署", 40),
    _C("LOCATION", "拠点名", GROUP_ORG, Risk.LOW, Method.PSEUDONYM, "拠点", 40),
    _C("GOV_ORG", "官公庁・組織名", GROUP_ORG, Risk.MEDIUM, Method.PSEUDONYM, "組織", 50),
    _C("PROJECT", "プロジェクト名", GROUP_ORG, Risk.MEDIUM, Method.PSEUDONYM, "PJ", 45),
    _C("CASE_ID", "案件識別子", GROUP_ORG, Risk.MEDIUM, Method.PSEUDONYM, "案件", 56),
    _C("CONTRACT", "契約情報", GROUP_ORG, Risk.MEDIUM, Method.PSEUDONYM, "契約", 52),
    _C("AMOUNT", "見積金額", GROUP_ORG, Risk.MEDIUM, Method.FIXED, "金額", 45),
    # --- システム関連情報 ---
    _C("IP_ADDRESS", "IPアドレス", GROUP_SYSTEM, Risk.MEDIUM, Method.PSEUDONYM, "@ip", 78),
    _C("MAC_ADDRESS", "MACアドレス", GROUP_SYSTEM, Risk.MEDIUM, Method.PSEUDONYM, "@mac", 78),
    _C("HOSTNAME", "ホスト名", GROUP_SYSTEM, Risk.MEDIUM, Method.PSEUDONYM, "host", 55),
    _C("FQDN", "FQDN・ドメイン名", GROUP_SYSTEM, Risk.MEDIUM, Method.PSEUDONYM, "@fqdn", 68),
    _C("URL", "URL", GROUP_SYSTEM, Risk.MEDIUM, Method.PSEUDONYM, "@url", 70),
    _C("INSTANCE", "インスタンス名", GROUP_SYSTEM, Risk.MEDIUM, Method.PSEUDONYM, "instance", 60),
    _C("TENANT_ID", "テナント識別子", GROUP_SYSTEM, Risk.MEDIUM, Method.PSEUDONYM, "tenant", 62),
    _C("USER_ID", "ユーザーID", GROUP_SYSTEM, Risk.MEDIUM, Method.PSEUDONYM, "user", 62),
    _C("DB_CONN", "データベース接続情報", GROUP_SYSTEM, Risk.CRITICAL, Method.FIXED, "DB接続", 120),
    _C("FILE_PATH", "ファイルパス", GROUP_SYSTEM, Risk.LOW, Method.PSEUDONYM, "path", 60),
    _C("SYSTEM_ID", "顧客固有のシステム識別子", GROUP_SYSTEM, Risk.MEDIUM, Method.PSEUDONYM, "sysid", 55),
    # --- ServiceNow（任意ルール） ---
    _C("SN_INSTANCE", "ServiceNowインスタンス", GROUP_SERVICENOW, Risk.MEDIUM, Method.PSEUDONYM, "instance", 72),
    _C("SN_SYS_ID", "sys_id", GROUP_SERVICENOW, Risk.LOW, Method.PSEUDONYM, "@sysid", 50),
    _C("SN_MID", "MID Server名", GROUP_SERVICENOW, Risk.MEDIUM, Method.PSEUDONYM, "mid", 60),
    _C("SN_SCOPE", "Application Scope", GROUP_SERVICENOW, Risk.LOW, Method.PSEUDONYM, "x_scope", 55),
    _C("SN_DOMAIN", "ドメイン識別子", GROUP_SERVICENOW, Risk.MEDIUM, Method.PSEUDONYM, "domain", 58),
    # --- 認証・機密情報（原則 固定文字置換 or 完全削除） ---
    _C("PASSWORD", "パスワード", GROUP_SECRET, Risk.CRITICAL, Method.FIXED, "", 92),
    _C("API_KEY", "APIキー", GROUP_SECRET, Risk.CRITICAL, Method.FIXED, "", 100),
    _C("ACCESS_TOKEN", "アクセストークン", GROUP_SECRET, Risk.CRITICAL, Method.FIXED, "", 100),
    _C("REFRESH_TOKEN", "リフレッシュトークン", GROUP_SECRET, Risk.CRITICAL, Method.FIXED, "", 100),
    _C("CLIENT_SECRET", "Client Secret", GROUP_SECRET, Risk.CRITICAL, Method.FIXED, "", 100),
    _C("PRIVATE_KEY", "秘密鍵", GROUP_SECRET, Risk.CRITICAL, Method.DELETE, "", 110),
    _C("AUTH_HEADER", "Authorizationヘッダー", GROUP_SECRET, Risk.CRITICAL, Method.FIXED, "", 99),
    _C("CONN_CREDENTIAL", "接続文字列内の認証情報", GROUP_SECRET, Risk.CRITICAL, Method.FIXED, "", 97),
    # --- 任意 ---
    _C("CUSTOM", "任意の機密情報", GROUP_CUSTOM, Risk.HIGH, Method.PSEUDONYM, "機密", 88),
]

CATEGORIES: dict[str, Category] = {c.id: c for c in _CATEGORIES}

# 認証情報で許可するマスキング方式（要件7: 原則として完全削除または固定文字置換）
CREDENTIAL_ALLOWED_METHODS = (Method.FIXED, Method.DELETE)


def get_category(cid: str) -> Category:
    return CATEGORIES.get(cid) or CATEGORIES["CUSTOM"]


def category_name(cid: str) -> str:
    return get_category(cid).name
