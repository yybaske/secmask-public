"""検出エンジンの単体テスト（正規表現・辞書・文脈・認証情報・除外・重なり解消）。"""
import pytest

from conftest import detect
from secmask.core.validators import luhn, my_number


def cats(fs):
    return {(f.category, f.text) for f in fs}


@pytest.mark.parametrize("text,cat,val", [
    ("連絡先 taro.yamada@kakuu-shoji.example まで", "EMAIL", "taro.yamada@kakuu-shoji.example"),
    ("TEL 03-1234-5678", "PHONE", "03-1234-5678"),
    ("携帯09011112222です", "PHONE", "09011112222"),
    ("〒100-0001 東京都", "POSTAL", "〒100-0001"),
    ("住所は東京都千代田区千代田9-9-9 架空ビル12F です", "ADDRESS", "東京都千代田区千代田9-9-9 架空ビル12F"),
    ("カード 4111 1111 1111 1111", "CREDIT_CARD", "4111 1111 1111 1111"),
    ("サーバー 10.20.30.40 へ", "IP_ADDRESS", "10.20.30.40"),
    ("v6は fd12:3456:789a::10 です", "IP_ADDRESS", "fd12:3456:789a::10"),
    ("MAC 00:1A:2B:3C:4D:5E", "MAC_ADDRESS", "00:1A:2B:3C:4D:5E"),
    ("https://admin.kakuu-shoji.example/login を参照", "URL", "https://admin.kakuu-shoji.example/login"),
    ("DBは db-sv02.kakuu-shoji.example です", "FQDN", "db-sv02.kakuu-shoji.example"),
    ("ログ C:\\Users\\yamada\\app.log を確認", "FILE_PATH", "C:\\Users\\yamada\\app.log"),
    ("key=AKIAIOSFODNN7EXAMPLE", "API_KEY", "AKIAIOSFODNN7EXAMPLE"),
    ("架空商事株式会社の案件", "COMPANY", "架空商事株式会社"),
    ("株式会社ダミー工業 御中", "COMPANY", "株式会社ダミー工業"),
    ("Sample Holdings Inc. との契約", "COMPANY", "Sample Holdings Inc."),
    ("山田 太郎様より", "PERSON", "山田 太郎"),
    ("佐藤様に連絡", "PERSON", "佐藤"),
    ("Mr. John Smith said", "PERSON", "John Smith"),
    ("見積金額：￥12,800,000（税抜）", "AMOUNT", "￥12,800,000"),
    ("案件番号 KKS-2026-0042", "CASE_ID", "KKS-2026-0042"),
])
def test_patterns(engine, text, cat, val):
    assert (cat, val) in cats(detect(engine, text))


@pytest.mark.parametrize("text,cat,val", [
    ("パスワード：P@ssw0rd!2026", "PASSWORD", "P@ssw0rd!2026"),
    ('"password": "Db#Pass-7788"', "PASSWORD", "Db#Pass-7788"),
    ("client_secret: q8Zr2Lm4Vx9Tb7Ny1Kc5Hd3Fp6Gs0Ja", "CLIENT_SECRET", "q8Zr2Lm4Vx9Tb7Ny1Kc5Hd3Fp6Gs0Ja"),
    ("<password>abc123XYZ</password>", "PASSWORD", "abc123XYZ"),
    ("db_password=Secr3t!", "PASSWORD", "Secr3t!"),
    ("Server=db01;Database=s;User Id=sa;Password=Sa#Pass99;", "DB_CONN",
     "Server=db01;Database=s;User Id=sa;Password=Sa#Pass99;"),
    ("生年月日：1985/04/01", "BIRTHDATE", "1985/04/01"),
    ("社員番号: EMP-10021", "EMPLOYEE_ID", "EMP-10021"),
])
def test_context_and_credentials(engine, text, cat, val):
    found = cats(detect(engine, text))
    if cat == "PASSWORD":  # 認証情報グループ内の分類差は許容（いずれも固定文字置換）
        assert any(v == val and c in ("PASSWORD", "CONN_CREDENTIAL") for c, v in found), found
    else:
        assert (cat, val) in found


def test_private_key_block(engine):
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----"
    fs = detect(engine, f"鍵:\n{pem}\n以上")
    assert ("PRIVATE_KEY", pem) in cats(fs)


def test_jwt_and_bearer(engine):
    t = "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0YXJvIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r"
    fs = detect(engine, t)
    assert any(f.category in ("ACCESS_TOKEN", "AUTH_HEADER") and "eyJ" in f.text for f in fs)


def test_header_context(engine):
    fs = detect(engine, "ヤマダ タロウ", context=["フリガナ"])
    assert fs and fs[0].category == "PERSON"
    fs = detect(engine, "Adm1n#2026", context=["パスワード"])
    assert fs and fs[0].category == "PASSWORD"


def test_name_label_not_identifier(engine):
    # "name: kks-order-system" のような識別子は氏名として扱わない
    assert not any(f.category == "PERSON" for f in detect(engine, "name: kks-order-system"))
    assert any(f.category == "PERSON" for f in detect(engine, "name: John Smith"))


def test_no_false_positive_common(engine):
    for text in ["本プロジェクトの一部を全部見直す", "UTF-8 で保存", "バージョン 1.2.3", "2026年11月10日に実施",
                 "Python 3.13 を使う", "incident テーブルと cmdb_ci", "report.xlsx を添付"]:
        fs = [f for f in detect(engine, text) if f.confidence >= 0.6]
        assert not fs, (text, [(f.category, f.text) for f in fs])


def test_exclusions(engine):
    assert not detect(engine, "localhost と 127.0.0.1")
    assert not any(f.text == "incident" for f in detect(engine, "テーブル incident を参照"))


def test_servicenow_rules(engine):
    fs = cats(detect(engine, "https://kakuu-dev.service-now.com で x_kks_asset_mgmt の sys_id 0123456789abcdef0123456789abcdef"))
    assert ("SN_INSTANCE", "kakuu-dev") in fs
    assert ("SN_SCOPE", "x_kks_asset_mgmt") in fs
    assert ("SN_SYS_ID", "0123456789abcdef0123456789abcdef") in fs


def test_servicenow_rules_can_be_disabled(store):
    from secmask.core.engine import DetectionEngine
    p = store.profile("external")
    p.rule_overrides["sn_sys_id"] = False
    eng = DetectionEngine(store, p)
    assert not any(f.category == "SN_SYS_ID" for f in detect(eng, "sys_id 0123456789abcdef0123456789abcdef"))


def test_validators():
    assert luhn("4111111111111111")
    assert not luhn("4111111111111112")
    assert my_number("123456789018")
    assert not my_number("123456789012")


def test_overlap_prefers_container(engine):
    fs = detect(engine, "jdbc:postgresql://db.kakuu.example:5432/x?user=a&password=Secr3t!")
    assert len(fs) == 1 and fs[0].category == "DB_CONN"


def test_custom_regex_and_dictionary(store):
    from secmask.core.config import Rule
    from secmask.core.engine import DetectionEngine
    store.add_rule(Rule(id="", name="製品コード", category="CUSTOM", type="regex", pattern=r"PRD-\d{4}"))
    p = store.profile("external")
    p.dictionary.append({"text": "プロジェクトX", "category": "PROJECT"})
    eng = DetectionEngine(store, p)
    c = cats(detect(eng, "PRD-1234 と プロジェクトX"))
    assert ("CUSTOM", "PRD-1234") in c and ("PROJECT", "プロジェクトX") in c


def test_invalid_rule_rejected(store):
    from secmask.core.config import Rule
    with pytest.raises(ValueError):
        store.add_rule(Rule(id="", name="bad", category="CUSTOM", type="regex", pattern="(unclosed"))
    with pytest.raises(ValueError):
        store.add_rule(Rule(id="", name="empty", category="CUSTOM", type="regex", pattern=".*"))
