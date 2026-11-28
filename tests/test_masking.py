"""マスキング方式・仮名の一貫性・認証情報の方式制約・対応表暗号化のテスト。"""
import pytest

from secmask.core.masking import Masker, PseudonymMap, apply_to_text, partial_mask
from secmask.core.models import DetectMethod, Finding, Method, Risk


def F(text, cat, start=0, method=None):
    f = Finding(segment_id=1, start=start, end=start + len(text), text=text, category=cat, rule_id="t",
                detect_method=DetectMethod.REGEX, confidence=0.9, risk=Risk.HIGH)
    if method:
        f.method, f.method_overridden = method, True
    return f


def test_pseudonym_consistency(store):
    m = Masker(store.profile("external"), PseudonymMap())
    a, b, c = F("山田 太郎", "PERSON"), F("山田太郎", "PERSON"), F("佐藤 花子", "PERSON")
    m.assign([a, b, c])
    assert a.replacement == b.replacement == "利用者001"
    assert c.replacement == "利用者002"


def test_company_core_same_pseudonym(store):
    m = Masker(store.profile("external"), PseudonymMap())
    a, b = F("架空商事株式会社", "COMPANY"), F("架空商事", "COMPANY")
    m.assign([a, b])
    assert a.replacement == b.replacement


def test_format_preserving(store):
    m = Masker(store.profile("external"), PseudonymMap())
    fs = [F("taro@kakuu.example", "EMAIL"), F("10.1.2.3", "IP_ADDRESS"), F("00:1A:2B:3C:4D:5E", "MAC_ADDRESS"),
          F("https://a.kakuu.example/x", "URL")]
    m.assign(fs)
    assert fs[0].replacement.endswith("@example.invalid")
    assert fs[1].replacement.startswith("192.0.2.")
    assert fs[2].replacement.startswith("00:00:5E:00:53")
    assert fs[3].replacement.startswith("https://") and "example.invalid" in fs[3].replacement


def test_methods(store):
    m = Masker(store.profile("external"), PseudonymMap())
    fs = [F("山田", "PERSON", method=Method.FIXED), F("山田", "PERSON", method=Method.DELETE),
          F("山田", "PERSON", method=Method.PARTIAL), F("山田", "PERSON", method=Method.CUSTOM)]
    fs[3].custom_text = "[氏名]"
    m.assign(fs)
    assert fs[0].replacement == "********"
    assert fs[1].replacement == ""
    assert fs[2].replacement == "山*"
    assert fs[3].replacement == "[氏名]"
    assert partial_mask("090-1234-5678", 0, 4) == "***-****-5678"


def test_credentials_never_pseudonymized(store):
    p = store.profile("external")
    cs = p.cat("PASSWORD")
    cs.method = Method.PSEUDONYM.value
    p.set_cat("PASSWORD", cs)
    assert p.cat("PASSWORD").method == Method.FIXED.value
    m = Masker(p, PseudonymMap())
    f = F("Secr3t!", "PASSWORD", method=Method.PSEUDONYM)
    m.assign([f])
    assert f.method == Method.FIXED and f.replacement == "********"


def test_apply_to_text_reverse_order():
    t = "A山田B佐藤C"
    f1, f2 = F("山田", "PERSON", 1), F("佐藤", "PERSON", 4)
    f1.replacement, f2.replacement = "X", "YYYY"
    assert apply_to_text(t, [f1, f2]) == "AXBYYYYC"


def test_mapping_encryption_roundtrip(tmp_path, store, samples):
    from secmask.pipeline import MaskJob
    from secmask.report import decrypt_mapping, export_mapping_encrypted
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(samples / "打合せメモ_架空商事.txt")])
    job.scan()
    p = tmp_path / "m.secmask"
    export_mapping_encrypted(job, str(p), "correct horse battery")
    raw = p.read_text(encoding="utf-8")
    assert "山田" not in raw and "taro.yamada" not in raw  # 平文が含まれない
    entries = decrypt_mapping(str(p), "correct horse battery")
    assert any(e["original"].startswith("taro.yamada") for e in entries)
    with pytest.raises(Exception):
        decrypt_mapping(str(p), "wrong password!!")
    with pytest.raises(ValueError):
        export_mapping_encrypted(job, str(p), "short")


def test_mapping_not_persisted_by_default(tmp_path, store, samples):
    from secmask.pipeline import MaskJob
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(samples / "打合せメモ_架空商事.txt")])
    job.scan()
    job.apply(str(tmp_path / "out"))
    store.save()
    cfg = (store.dir / "settings.json").read_text(encoding="utf-8")
    assert "taro.yamada" not in cfg and "利用者001" not in cfg
