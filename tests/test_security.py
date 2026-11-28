"""安全対策のテスト：未対応/旧形式/暗号化、ZIP爆弾、XXE、ログへの機密非出力、外部通信なし。"""
import io
import logging
import socket
import zipfile

import pytest

from secmask.core.models import Status
from secmask.core.safelog import ScrubFilter
from secmask.pipeline import MaskJob


def test_unsupported_and_legacy(store, samples):
    job = MaskJob(store, "external", ocr=False)
    w = job.add_paths([str(samples / "旧形式サンプル.xls")])
    assert w and ".xlsx" in w[0].message
    assert not job.files


def test_encrypted_office_fails_safely(store, tmp_path):
    p = tmp_path / "enc.docx"
    p.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 2000)  # 暗号化OOXMLはOLEコンテナ
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    job.scan()
    fj = job.files[0]
    assert fj.status == Status.FAILED and "暗号化" in fj.error
    job.apply(str(tmp_path / "out"))
    assert not fj.output_path  # 失敗ファイルは出力しない


def test_zip_bomb_rejected(store, tmp_path):
    p = tmp_path / "bomb.xlsx"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", "<workbook/>")
        z.writestr("xl/big.xml", b"\0" * (30 * 1024 * 1024))
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    job.scan()
    assert job.files[0].status == Status.FAILED
    assert "ZIP爆弾" in job.files[0].error


def test_xxe_rejected(store, tmp_path):
    p = tmp_path / "x.xml"
    p.write_text('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>', encoding="utf-8")
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    job.scan()
    fj = job.files[0]
    # テキストとして扱い実体は展開しない（警告を出す）
    assert any("DTD" in i.message for i in fj.issues)
    assert "root:" not in fj.segments[0].text


def test_xxe_in_ooxml_rejected(store, tmp_path):
    p = tmp_path / "x.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY e "x">]><d>&e;</d>')
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    job.scan()
    assert job.files[0].status == Status.FAILED


def test_broken_zip(store, tmp_path):
    p = tmp_path / "broken.pptx"
    p.write_bytes(b"PK\x03\x04garbage")
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    job.scan()
    assert job.files[0].status == Status.FAILED


def test_log_scrubbing():
    rec = logging.LogRecord("t", logging.INFO, "", 0, "user taro@kakuu.example ip 10.1.2.3 tel 03-1234-5678", (), None)
    ScrubFilter().filter(rec)
    msg = rec.getMessage()
    assert "taro@" not in msg and "10.1.2.3" not in msg and "03-1234-5678" not in msg


def test_no_secret_in_logs(store, samples, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(samples)])
    job.scan()
    job.apply(str(tmp_path / "o"))
    job.verify()
    for s in ("taro.yamada", "P@ssw0rd", "山田", "10.20.30.40"):
        assert s not in caplog.text


def test_no_network_access(store, samples, tmp_path, monkeypatch):
    def guard(*a, **k):
        raise AssertionError("外部通信が発生しました")
    monkeypatch.setattr(socket.socket, "connect", guard)
    monkeypatch.setattr(socket, "create_connection", guard)
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(samples)])
    job.scan()
    job.apply(str(tmp_path / "o"))
    job.verify()
    assert job.summary()["failed_files"] == 0


def test_output_never_overwrites_input(store, samples):
    p = samples / "deploy-config.yaml"
    before = p.read_bytes()
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    job.scan()
    job.apply(str(samples))  # 同じフォルダを出力先に指定
    assert p.read_bytes() == before
    assert job.files[0].output_path.endswith("_masked.yaml")
    import os
    os.remove(job.files[0].output_path)


def test_config_export_import(store, tmp_path):
    from secmask.core.config import ConfigStore, Rule
    store.add_rule(Rule(id="", name="r", category="CUSTOM", pattern=r"ABC\d+"))
    p = store.new_profile("テスト用")
    store.export_to(str(tmp_path / "s.json"))
    s2 = ConfigStore(tmp_path / "cfg2")
    s2.import_from(str(tmp_path / "s.json"))
    assert any(x.name == "テスト用" for x in s2.profiles)
    assert any(r.pattern == r"ABC\d+" for r in s2.custom_rules)
    (tmp_path / "bad.json").write_text('{"custom_rules":[{"name":"x","category":"CUSTOM","pattern":"("}],"profiles":[]}', encoding="utf-8")
    with pytest.raises(ValueError):
        s2.import_from(str(tmp_path / "bad.json"))


def test_builtin_profiles_exist(store):
    names = [p.name for p in store.profiles]
    for n in ("社外共有用", "生成AI投入用", "ベンダー問い合わせ用", "個人情報のみ", "カスタム設定"):
        assert n in names
    with pytest.raises(ValueError):
        store.delete_profile("external")
