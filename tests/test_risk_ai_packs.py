"""リスク判定・ローカルAI（模擬バックエンド）・ルールパック・学習候補のテスト。"""
import gzip
import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT
from secmask.core.models import DetectMethod, Risk, Status
from secmask.pipeline import MaskJob


def scan_text(store, tmp_path, text, name="t.txt", profile="external"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    job = MaskJob(store, profile, ocr=False)
    job.add_paths([str(p)])
    job.scan()
    return job, job.files[0]


# ------------------------------------------------------------------ リスク判定
def test_base_risk_levels(store, tmp_path):
    job, fj = scan_text(store, tmp_path, "個人番号：123456789018\nパスワード：Abc#12345\n部署：情報システム部\n")
    by = {f.category: f for f in fj.findings}
    assert by["PERSONAL_ID"].risk == Risk.CRITICAL and "個人識別符号" in by["PERSONAL_ID"].risk_reason
    assert by["PASSWORD"].risk == Risk.CRITICAL
    assert by["DEPARTMENT"].risk == Risk.LOW


def test_aggregation_escalates(store, tmp_path):
    job, fj = scan_text(store, tmp_path, "氏名：山田 太郎 生年月日：1985/04/01 住所：東京都千代田区千代田9-9-9\n\n山田様へ連絡\n")
    rec = [f for f in fj.findings if f.category == "PERSON" and "生年月日" in f.risk_reason]
    assert rec and rec[0].risk == Risk.CRITICAL and "引き上げ" in rec[0].risk_reason


def test_sensitive_personal_info(store, tmp_path):
    job, fj = scan_text(store, tmp_path, "山田 太郎様は通院のため休職中です。\n")
    p = next(f for f in fj.findings if f.category == "PERSON")
    assert p.risk == Risk.CRITICAL and "要配慮" in p.risk_reason
    assert fj.risk == Risk.CRITICAL


def test_prod_and_credential_context(store, tmp_path):
    job, fj = scan_text(store, tmp_path, "本番サーバー 10.20.30.40\n検証サーバー 10.20.30.41\n")
    ips = {f.text: f for f in fj.findings if f.category == "IP_ADDRESS"}
    assert ips["10.20.30.40"].risk == Risk.HIGH and ips["10.20.30.41"].risk == Risk.MEDIUM


def test_roster_file_risk(store, tmp_path):
    names = [f"{s} {g}" for s in ["佐藤", "鈴木", "高橋", "田中", "伊藤", "渡辺"] for g in ["太郎", "花子", "一郎", "次郎"]]
    rows = ["社員番号,氏名,メールアドレス"] + [f"EMP-{1000 + i},{n},u{i}@kakuu.example" for i, n in enumerate(names)]
    p = tmp_path / "roster.csv"
    p.write_text("\n".join(rows), encoding="utf-8")
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    job.scan()
    fj = job.files[0]
    assert fj.risk == Risk.CRITICAL and any("名簿" in r for r in fj.risk_reasons)


def test_risk_override_by_profile(store, tmp_path):
    store.profile("external").risk_overrides["DEPARTMENT"] = "高"
    job, fj = scan_text(store, tmp_path, "部署：情報システム部\n")
    assert next(f for f in fj.findings if f.category == "DEPARTMENT").risk == Risk.HIGH


def test_excluding_critical_warns(store, tmp_path):
    job, fj = scan_text(store, tmp_path, "パスワード：Abc#12345\n")
    job.set_selected([f.id for f in fj.findings], False)
    assert job.excluded_high_risk()


# ------------------------------------------------------------------ ローカルAI（模擬）
class FakeLLM:
    def __init__(self, items=None, level="最高"):
        self.items, self.level, self.calls = items or [], level, 0

    def chat(self, system, user, max_tokens=1024):
        self.calls += 1
        if "level" in system:
            return json.dumps({"level": self.level, "reasons": ["未公表の買収計画を含む"], "concerns": ["M&A"]},
                              ensure_ascii=False)
        return json.dumps({"items": self.items}, ensure_ascii=False)


def test_llm_candidates_are_verified_and_review(store, tmp_path, monkeypatch):
    from secmask.core.detectors import llm
    fake = FakeLLM(items=[{"text": "オリオン計画", "category": "PROJECT", "reason": "コードネーム"},
                          {"text": "存在しない文字列", "category": "PERSON"},      # 幻覚 → 不採用
                          {"text": "トリトン", "category": "UNKNOWN_CAT"}])        # 不明な分類 → 不採用
    monkeypatch.setattr(llm, "make_backend", lambda s: fake)
    job, fj = scan_text(store, tmp_path, "来期はオリオン計画でトリトン社を買収する。\n")
    ai = [f for f in fj.findings if f.detect_method == DetectMethod.LLM]
    assert [f.text for f in ai] == ["オリオン計画"]
    assert ai[0].status == Status.NEEDS_REVIEW and "ローカルAI" in ai[0].note
    assert fj.ai_assessment["level"] == "最高" and fj.risk == Risk.CRITICAL
    assert any("ローカルAI" in r for r in fj.risk_reasons)


def test_llm_cannot_lower_risk(store, tmp_path, monkeypatch):
    from secmask.core.detectors import llm
    monkeypatch.setattr(llm, "make_backend", lambda s: FakeLLM(level="低"))
    job, fj = scan_text(store, tmp_path, "パスワード：Abc#12345\n")
    assert fj.risk == Risk.CRITICAL


def test_llm_garbage_output_is_ignored():
    from secmask.core.detectors import llm

    class Bad:
        def chat(self, *a, **k):
            return "了解しました。以下が結果です（JSONではない）"
    assert llm.detect(Bad(), "山田太郎の連絡先") == []
    assert llm.assess(Bad(), "x", {}) is None


def test_ollama_loopback_only():
    from secmask.core.detectors import llm
    with pytest.raises(llm.LLMError):
        llm.OllamaBackend("http://192.168.1.10:11434", "m")
    with pytest.raises(llm.LLMError):
        llm.OllamaBackend("https://example.com", "m")
    assert llm.OllamaBackend("http://127.0.0.1:11434", "m").host == "127.0.0.1"


def test_llm_disabled_by_default(store):
    from secmask.core.detectors import llm
    assert llm.make_backend(store.settings) is None


def test_llm_unavailable_is_reported(store, tmp_path):
    store.settings["llm"].update({"enabled": True, "backend": "llama_cpp", "model_path": str(tmp_path / "none.gguf")})
    job, fj = scan_text(store, tmp_path, "パスワード：Abc#12345\n")
    assert any("ローカルAI" in i.message for i in job.job_issues)
    assert fj.findings  # ルール検出は継続


# ------------------------------------------------------------------ ルールパック
GITLEAKS_TOML = r"""
[[rules]]
id = "acme-api-key"
description = "Acme API key"
regex = '''(?i)\b(acme_[a-z0-9]{24})\b'''
keywords = ["acme_"]
entropy = 3.0

[[rules]]
id = "bad-regex"
description = "Python incompatible"
regex = '''(?P<x>a)(?P<x>b)'''

[[rules]]
id = "path-only"
path = '''\.pem$'''
"""


@pytest.fixture()
def packdir(tmp_path):
    d = tmp_path / "pk"
    d.mkdir()
    (d / "gitleaks.toml").write_text(GITLEAKS_TOML, encoding="utf-8")
    (d / "cust.csv").write_text("顧客名,担当\nトリトン海運,a\nミネルヴァ精工,b\n", encoding="utf-8")
    houjin = ['1,1234567890123,01,0,2024-01-01,2024-01-01,株式会社オリオン重工業,,301,東京都,千代田区,1-1',
              '2,1234567890124,71,0,2024-01-01,2024-01-01,閉鎖済商事株式会社,,301,東京都,港区,1-1',
              '3,1234567890125,01,0,2024-01-01,2024-01-01,株式会社サービス,,301,大阪府,北区,1-1']
    (d / "houjin.csv").write_text("\n".join(houjin), encoding="utf-8")
    jm = ('<JMnedict><entry><k_ele><keb>勅使河原</keb></k_ele><trans><name_type>&surname;</name_type></trans></entry>'
          '<entry><k_ele><keb>東京</keb></k_ele><trans><name_type>&place;</name_type></trans></entry></JMnedict>')
    (d / "jm.xml.gz").write_bytes(gzip.compress(jm.encode("utf-8")))
    return d


def build(packdir, *args):
    cmd = [sys.executable, str(ROOT / "tools" / "build_rulepack.py"), *args]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(packdir))
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_build_and_install_signed_pack(store, packdir, tmp_path):
    from secmask.core.rulepack import read_pack, verify
    out = build(packdir, "keygen", "--out", str(packdir / "key"))
    pub = (packdir / "key.pub.txt").read_text().strip()
    build(packdir, "build", "--pack-id", "public", "--name", "公開", "--gitleaks", "gitleaks.toml",
          "--houjin", "houjin.csv", "--jmnedict", "jm.xml.gz", "--org-csv", "cust.csv:顧客名:CUSTOMER",
          "--exclude", "トリトン海運", "--sign-key", str(packdir / "key.pem"), "--version", "2026.01", "--out", str(packdir / "inbox") + "/")
    path = next((packdir / "inbox").glob("*.smpack"))
    pack = read_pack(str(path))
    assert {r["id"] for r in pack["rules"]} == {"pk:public:gitleaks:acme-api-key"}  # 非互換・パスのみは除外
    houjin = next(d for d in pack["dictionaries"] if d["id"].endswith("houjin"))
    assert "オリオン重工業" in houjin["entries"] and "閉鎖済商事" not in " ".join(houjin["entries"])
    assert pack["surnames"] == ["勅使河原"]
    chk = verify(pack, [pub])
    assert chk.ok and chk.trusted
    store.settings["trusted_pack_keys"] = [pub]
    store.packs.install(pack, chk, approved_exclusions=[], approved_disables=[])  # 除外は承認しない
    job, fj = scan_text(store, tmp_path, "トリトン海運とオリオン重工業へ acme_abcdefghij0123456789klmn を送付。勅使河原様\n")
    got = {(f.category, f.text) for f in fj.findings}
    assert ("CUSTOMER", "トリトン海運") in got                    # 未承認の除外語は効かない
    assert ("COMPANY", "オリオン重工業") in got
    assert any(f.text == "acme_abcdefghij0123456789klmn" for f in fj.findings)
    assert ("PERSON", "勅使河原") in got
    co = next(f for f in fj.findings if f.text == "オリオン重工業")
    assert co.status == Status.NEEDS_REVIEW  # 公開法人名辞書は低確信度


def test_tampered_or_unsigned_pack(store, packdir):
    from secmask.core.rulepack import read_pack, verify
    build(packdir, "build", "--pack-id", "org", "--org-csv", "cust.csv:顧客名:CUSTOMER", "--out", str(packdir / "o.smpack"))
    pack = read_pack(str(packdir / "o.smpack"))
    chk = verify(pack, [])
    assert chk.ok and chk.signature == "署名なし" and not chk.trusted
    pack["exclusions"] = ["re:.*"]  # 改ざん
    assert not verify(pack, []).ok
    from secmask.core.rulepack import PackError
    with pytest.raises(PackError):
        store.packs.install(pack, verify(pack, []), [], [])


def test_redos_rule_rejected(store):
    from secmask.core.rulepack import FORMAT, seal, verify
    pack = seal({"format": FORMAT, "pack_id": "x", "pack_version": "1", "rules": [
        {"id": "pk:x:evil", "name": "evil", "category": "CUSTOM", "type": "regex", "pattern": r"(a+)+$"}]})
    assert verify(pack, []).rejected_rules


def test_pack_diff_rollback_and_manual_priority(store, packdir, tmp_path):
    from secmask.core.rulepack import diff, read_pack, verify
    build(packdir, "build", "--pack-id", "org", "--org-csv", "cust.csv:顧客名:CUSTOMER", "--version", "1", "--out", str(packdir / "v1.smpack"))
    (packdir / "cust.csv").write_text("顧客名\nトリトン海運\nアトラス電機\n", encoding="utf-8")
    build(packdir, "build", "--pack-id", "org", "--org-csv", "cust.csv:顧客名:CUSTOMER", "--version", "2", "--out", str(packdir / "v2.smpack"))
    p1, p2 = read_pack(str(packdir / "v1.smpack")), read_pack(str(packdir / "v2.smpack"))
    store.packs.install(p1, verify(p1, []), [], [])
    d = diff(store.packs.installed("org"), p2)
    assert d["dictionaries"][0]["added_sample"] == ["アトラス電機"] and d["dictionaries"][0]["removed_sample"] == ["ミネルヴァ精工"]
    store.packs.install(p2, verify(p2, []), [], [])
    assert store.packs.rollback("org") == "1"
    # 手動の除外語はパックより優先
    store.profile("external").exclusions.append("トリトン海運")
    job, fj = scan_text(store, tmp_path, "トリトン海運 ミネルヴァ精工\n")
    assert {f.text for f in fj.findings if f.category == "CUSTOMER"} == {"ミネルヴァ精工"}


def test_inbox_detects_new_versions(store, packdir):
    build(packdir, "build", "--pack-id", "org", "--org-csv", "cust.csv:顧客名:CUSTOMER", "--version", "1", "--out", str(packdir / "inbox") + "/")
    store.settings["pack_inbox"] = str(packdir / "inbox")
    assert len(store.packs.inbox_new()) == 1


def test_large_dictionary_performance(store, tmp_path):
    import time
    from secmask.core.rulepack import FORMAT, seal, verify
    words = [f"テスト法人{i:06d}" for i in range(200000)] + ["オリオン重工業"]
    pack = seal({"format": FORMAT, "pack_id": "big", "pack_version": "1", "dictionaries": [
        {"id": "pk:big:d", "name": "大", "category": "COMPANY", "confidence": 0.5, "entries": words}]})
    store.packs.install(pack, verify(pack, []), [], [])
    text = ("本文の文章です。" * 2000) + "オリオン重工業"
    t = time.time()
    job, fj = scan_text(store, tmp_path, text)
    assert any(f.text == "オリオン重工業" for f in fj.findings)
    assert time.time() - t < 20


# ------------------------------------------------------------------ 学習候補
def test_feedback_cycle(store, tmp_path):
    job, fj = scan_text(store, tmp_path, "定例会議の担当は情報システム部。合言葉はブルーバード。パスワード：Abc#12345\n")
    job.add_manual("ブルーバード", "CUSTOM")
    dept = [f for f in fj.findings if f.category == "DEPARTMENT"]
    pw = [f for f in fj.findings if f.category == "PASSWORD"]
    job.set_selected([f.id for f in dept + pw], False)
    cands = job.feedback_candidates()
    kinds = {(c["kind"], c["text"]) for c in cands}
    assert ("dictionary", "ブルーバード") in kinds
    assert ("exclusion", dept[0].text) in kinds
    assert not any(c["text"] == "Abc#12345" for c in cands)  # 認証情報は除外候補にしない
    assert store.add_feedback(cands, "external") == len(cands)
    assert store.add_feedback(cands, "external") == 0  # 重複は回数加算のみ
    store.approve_feedback(list(range(len(store.settings["feedback"]))))
    p = store.profile("external")
    assert any(e["text"] == "ブルーバード" for e in p.dictionary) and dept[0].text in p.exclusions
    job2, fj2 = scan_text(store, tmp_path, "合言葉はブルーバード。担当は情報システム部。\n", name="t2.txt")
    texts = {f.text for f in fj2.findings}
    assert "ブルーバード" in texts and dept[0].text not in texts


# ------------------------------------------------------------------ ローカルAI：まとめて問い合わせ・中止・上限時間
def _many_lines(tmp_path, n=300):
    import docx
    d = docx.Document()
    for i in range(n):  # 段落（要素）が多い文書
        d.add_paragraph("150行目：来期はオリオン計画を進める。" if i == 150 else f"{i}行目：特に問題のない通常の文章です。")
    p = tmp_path / "多数.docx"
    d.save(p)
    return p


def _job(store, path, monkeypatch, backend):
    from secmask.core.detectors import llm
    from secmask.pipeline import MaskJob
    store.settings["llm"] = {"enabled": True, "backend": "ollama", "ollama_model": "x"}
    monkeypatch.setattr(llm, "make_backend", lambda s: backend)
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(path)])
    return job


def test_llm_batches_requests_and_maps_positions(store, tmp_path, monkeypatch):
    fake = FakeLLM(items=[{"text": "オリオン計画", "category": "PROJECT", "reason": "コードネーム"}])
    job = _job(store, _many_lines(tmp_path), monkeypatch, fake)
    msgs = []
    job.scan(progress=lambda i, n, m: msgs.append(m))
    fj = job.files[0]
    nseg = len([s for s in fj.segments if s.kind != "filename"])
    assert fake.calls <= 10 < nseg  # 要素ごとではなく、まとめて問い合わせる
    ai = [f for f in fj.findings if f.detect_method == DetectMethod.LLM]
    seg = fj.segment_map()[ai[0].segment_id]
    assert seg.text[ai[0].start:ai[0].end] == "オリオン計画"  # まとまり内の位置を要素内の位置に正しく戻す
    assert any("ローカルAIで確認中：1/" in m for m in msgs)  # 進み具合を表示


def test_llm_cancel_between_batches(store, tmp_path, monkeypatch):
    import pytest
    from secmask.pipeline import CancelledError
    fake = FakeLLM()
    job = _job(store, _many_lines(tmp_path), monkeypatch, fake)
    flag = {"c": False}
    orig = fake.chat

    def chat(*a, **k):
        flag["c"] = True  # 1回目の問い合わせ中に「中止する」が押された
        return orig(*a, **k)
    fake.chat = chat
    with pytest.raises(CancelledError):
        job.scan(cancel=lambda: flag["c"])
    assert fake.calls == 1


def test_llm_time_budget_and_unavailable(store, tmp_path, monkeypatch):
    from secmask.core.detectors import llm
    # 上限時間：0秒にすると最初の区間の前で打ち切り、ルールの結果は残る
    job = _job(store, _many_lines(tmp_path), monkeypatch, FakeLLM())
    store.settings["llm"]["max_seconds_per_file"] = 0
    job.scan()
    fj = job.files[0]
    assert any("途中で終了" in i.message for i in fj.issues)

    # 応答なし（時間切れ）：残りの問い合わせをせず、以降のファイルでも AI を使わない
    class Dead:
        calls = 0

        def chat(self, *a, **k):
            Dead.calls += 1
            raise llm.LLMUnavailable("ローカルAIの応答が 120 秒以内に返りませんでした")
    p2 = tmp_path / "2.md"
    p2.write_text("別の文書です。山田太郎様。", encoding="utf-8")
    job = _job(store, _many_lines(tmp_path), monkeypatch, Dead())
    store.settings["llm"].pop("max_seconds_per_file", None)
    job.add_paths([str(p2)])
    job.scan()
    assert Dead.calls == 1
    assert any("途中から使わず" in i.message for i in job.job_issues)
    assert all(f.status != Status.FAILED for f in job.files)
