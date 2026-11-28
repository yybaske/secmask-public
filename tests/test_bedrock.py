"""v1.4.0 Amazon Bedrock 連携のテスト（AWS に接続しないモック。実環境の疎通は tests/manual_bedrock_smoke.py）。

要件の試験項目:
 1 接続成功・失敗 / 2 Nova 検出 / 3 Claude 追加検査 / 4 JSON 異常 / 5 予算上限 / 6 タイムアウト・再試行
 7 認証情報なし / 8 外部送信の禁止 / 9 Ollama との切替 / 10 既存マスキングへの影響 / 11 検査未完了の管理
 12 トークン数・料金計算 / 13 GUI スレッドの非ブロッキング
"""
import json
import logging
import time

import pytest
from botocore.exceptions import ClientError, NoCredentialsError, ReadTimeoutError

from secmask.core.detectors import bedrock, llm
from secmask.core.models import DetectMethod, Status
from secmask.core.usage import BudgetExceeded, UsageMeter, estimate_tokens
from secmask.pipeline import CancelledError, MaskJob

NOVA = "jp.amazon.nova-2-lite-v1:0"
CLAUDE = "jp.anthropic.claude-sonnet-4-6"
DOC = "来期はオリオン計画でトリトン社を買収する。担当は営業部の佐々木です。連絡先 sasaki@kakuu-shoji.example\n"


def client_error(code):
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "Converse")


class FakeBedrock:
    """bedrock-runtime クライアントの代わり。モデルIDごとに応答を返し、受け取った内容を記録する。"""

    def __init__(self, by_model=None, usage=(1000, 200)):
        self.by_model = by_model or {}
        self.calls = []
        self.usage = usage

    def converse(self, **req):
        self.calls.append(req)
        h = self.by_model.get(req["modelId"], {"items": []})
        out = h(req) if callable(h) else h
        if isinstance(out, Exception):
            raise out
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
        return {"output": {"message": {"role": "assistant", "content": [{"text": text}]}}, "stopReason": "end_turn",
                "usage": {"inputTokens": self.usage[0], "outputTokens": self.usage[1], "totalTokens": sum(self.usage)}}

    def sent_texts(self):
        return [c["messages"][0]["content"][0]["text"] for c in self.calls]


def items(*xs):
    return {"items": [dict(text=t, category=c, reason="理由", confidence=conf) for t, c, conf in xs]}


def aws_store(store, mode="aws_standard", **bed):
    cfg = store.settings["llm"]
    cfg.update({"enabled": True, "mode": mode, "assess": False})
    cfg["bedrock"].update({"allow_external_send": True, "sample_rate": 0.0, **bed})
    return store


@pytest.fixture()
def fake(monkeypatch):
    f = FakeBedrock()
    monkeypatch.setattr(bedrock.BedrockBackend, "_make_client", lambda self: f)
    monkeypatch.setattr(bedrock.time, "sleep", lambda s: None)
    return f


def run(store, tmp_path, text=DOC, name="doc.txt", consent=True, apply=False):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    job.aws_consent = consent
    job.scan()
    if apply:
        job.apply(str(tmp_path / "out"))
        job.verify()
    return job, job.files[0]


# ---------------------------------------------------------------- 1 接続成功・失敗
def test_connection_success_and_failure():
    ok = bedrock.BedrockBackend(NOVA, client=FakeBedrock({NOVA: {"ok": True}}))
    assert json.loads(ok.test()) == {"ok": True}
    ng = bedrock.BedrockBackend(NOVA, client=FakeBedrock({NOVA: client_error("AccessDeniedException")}))
    with pytest.raises(llm.LLMUnavailable, match="権限"):
        ng.test()
    nf = bedrock.BedrockBackend(NOVA, client=FakeBedrock({NOVA: client_error("ResourceNotFoundException")}))
    with pytest.raises(llm.LLMUnavailable, match="モデルID"):
        nf.test()


# ---------------------------------------------------------------- 2 Nova の検出
def test_nova_detection_verified_and_review(store, tmp_path, fake):
    aws_store(store)
    fake.by_model[NOVA] = items(("オリオン計画", "PROJECT", 0.9), ("佐々木", "PERSON", 0.85),
                                ("存在しない人物", "PERSON", 0.9), ("トリトン社", "BAD_CATEGORY", 0.9))
    job, fj = run(store, tmp_path)
    ai = [f for f in fj.findings if f.detect_method == DetectMethod.CLOUD_LLM]
    assert sorted(f.text for f in ai) == ["オリオン計画", "佐々木"]           # 幻覚・不明分類は不採用
    seg = fj.segment_map()[ai[0].segment_id]
    assert all(seg.text[f.start:f.end] == f.text for f in ai)              # 位置情報が正しい
    assert all(f.status == Status.NEEDS_REVIEW and "クラウドAI" in f.note for f in ai)
    assert fj.ai_status == "完了" and "指摘 2 件" in fj.ai_detail
    assert [c["modelId"] for c in fake.calls] == [NOVA]                   # 標準モードは Nova だけ
    assert fj.ai_usage["calls"] == 1 and fj.ai_usage["input_tokens"] == 1000
    # ルール検出（メール）は残っている
    assert any(f.category == "EMAIL" for f in fj.findings)


# ---------------------------------------------------------------- 3 Claude の追加検査
def test_claude_review_on_ambiguous_and_merge(store, tmp_path, fake):
    aws_store(store, "aws_precise", escalate_high_risk=False)
    fake.by_model[NOVA] = items(("オリオン計画", "PROJECT", 0.5))           # 曖昧 → 追加検査
    fake.by_model[CLAUDE] = items(("トリトン社", "COMPANY", 0.8))
    job, fj = run(store, tmp_path)
    texts = {f.text: f for f in fj.findings if f.detect_method == DetectMethod.CLOUD_LLM}
    assert set(texts) == {"オリオン計画", "トリトン社"}                       # 追加・統合（削除しない）
    assert "追加検査" in texts["トリトン社"].note
    claude_req = [c for c in fake.calls if c["modelId"] == CLAUDE][0]
    assert "一次検出の結果" in claude_req["messages"][0]["content"][0]["text"]  # Nova の結果は参考情報として渡す
    assert "独立" in claude_req["system"][0]["text"]
    assert "一次検出に曖昧な候補" in fj.ai_detail


def test_high_confidence_does_not_skip_claude_when_high_risk(store, tmp_path, fake):
    aws_store(store, "aws_precise", escalate_ambiguous=True)
    fake.by_model[NOVA] = items(("オリオン計画", "PROJECT", 0.99))          # 確信度は高い
    fake.by_model[CLAUDE] = items()
    job, fj = run(store, tmp_path)                                         # 文書にはメール（高リスク）がある
    assert CLAUDE in [c["modelId"] for c in fake.calls]
    assert "高リスク" in fj.ai_detail


def test_no_escalation_when_no_condition_and_sampling(store, tmp_path, fake, monkeypatch):
    aws_store(store, "aws_precise", escalate_high_risk=False, escalate_ambiguous=True)
    fake.by_model[NOVA] = items(("オリオン計画", "PROJECT", 0.95))
    run(store, tmp_path, text="来期はオリオン計画を進める。\n")
    assert CLAUDE not in [c["modelId"] for c in fake.calls]
    # 抽出検査（見落とし評価）：条件に関係なく独立検査する
    fake.calls.clear()
    store.settings["llm"]["bedrock"]["sample_rate"] = 1.0
    job, fj = run(store, tmp_path, text="来期はオリオン計画を進める。\n", name="b.txt")
    assert CLAUDE in [c["modelId"] for c in fake.calls] and "抽出検査" in fj.ai_detail


def test_deep_scan_and_claude_only_mode(store, tmp_path, fake):
    aws_store(store, "aws_precise", escalate_high_risk=False, escalate_ambiguous=False)
    fake.by_model[NOVA] = items()
    p = tmp_path / "d.txt"
    p.write_text("通常の文章です。\n", encoding="utf-8")
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    job.aws_consent, job.deep_scan = True, True                           # 利用者が詳細検査を指定
    job.scan()
    assert CLAUDE in [c["modelId"] for c in fake.calls]
    fake.calls.clear()
    aws_store(store, "aws_claude")
    run(store, tmp_path, name="e.txt")
    assert {c["modelId"] for c in fake.calls} == {CLAUDE}


# ---------------------------------------------------------------- 4 応答の JSON 異常
@pytest.mark.parametrize("bad", ["了解しました。結果は以下です", '{"items": "not a list"}', "{broken json",
                                 '["items"]'])
def test_json_anomaly_marks_incomplete(store, tmp_path, fake, bad):
    aws_store(store)
    fake.by_model[NOVA] = bad
    job, fj = run(store, tmp_path)
    assert fj.ai_status == "未完了"
    assert fj.status == Status.NEEDS_REVIEW
    assert any("AI検査未完了" in i.message and i.level == "要確認" for i in fj.issues)
    assert any(f.category == "EMAIL" for f in fj.findings)               # ルール結果は残る


def test_bad_types_in_items_are_ignored_safely():
    class B:
        def chat(self, *a, **k):
            return json.dumps({"items": [None, 3, {"text": 5, "category": []}, {"text": "佐々木", "category": "PERSON",
                                                                              "confidence": "高い"}]})
    r = llm.detect_ex(B(), "担当は佐々木です")
    assert r.complete                                                      # 不正な要素は無視（区間の失敗ではない）
    assert [(it[2], it[4]) for it in r.items] == [("PERSON", 0.5)]         # 不正な確信度は「曖昧」扱い


# ---------------------------------------------------------------- 5 予算上限
def test_budget_limit_stops_before_call(store, tmp_path, fake):
    aws_store(store)
    store.settings["llm"]["budget"]["per_file_jpy"] = 0.0001
    job, fj = run(store, tmp_path)
    assert fake.calls == []                                               # 上限を超える呼び出しはしない
    assert fj.ai_status == "未完了" and "上限" in fj.ai_detail
    assert any("途中から使わず" in i.message for i in job.job_issues)


def test_monthly_budget_and_cancel_option(store, tmp_path, fake):
    aws_store(store)
    m = UsageMeter(store.settings, store.dir)
    m.record(NOVA, 10_000_000, 1_000_000)                                 # 今月すでに使用（約 1,100 円）
    store.settings["llm"]["budget"].update({"monthly_jpy": 1000.0, "on_limit": "cancel"})
    with pytest.raises(CancelledError):
        run(store, tmp_path)
    assert fake.calls == []


# ---------------------------------------------------------------- 6 タイムアウト・再試行
def test_retry_then_success_records_retries(store, tmp_path, fake):
    aws_store(store)
    seq = [client_error("ThrottlingException"), client_error("ServiceUnavailableException"), items(("佐々木", "PERSON", 0.9))]
    fake.by_model[NOVA] = lambda req: seq.pop(0)
    job, fj = run(store, tmp_path)
    assert fj.ai_status == "完了" and len(fake.calls) == 3
    assert job.meter.job.retries == 2 and fj.ai_usage["retries"] == 2


def test_timeout_exhausts_retries(store, tmp_path, fake):
    aws_store(store, max_retries=2)
    fake.by_model[NOVA] = lambda req: ReadTimeoutError(endpoint_url="https://bedrock-runtime")
    job, fj = run(store, tmp_path)
    assert len(fake.calls) == 3                                           # 初回＋再試行2回
    assert fj.ai_status == "未完了" and "秒以内" in fj.ai_detail
    assert job.meter.job.errors == 1


# ---------------------------------------------------------------- 7 認証情報がない場合
def test_missing_credentials(store, tmp_path, monkeypatch):
    import boto3

    class S:
        def __init__(self, **k):
            pass

        def get_credentials(self):
            return None
    monkeypatch.setattr(boto3, "Session", S)
    aws_store(store)
    job, fj = run(store, tmp_path)
    assert any("認証情報が見つかりません" in i.message for i in job.job_issues)
    assert fj.ai_status == "未完了" and fj.status == Status.NEEDS_REVIEW
    # 呼び出し時に認証情報が失効していた場合
    be = bedrock.BedrockBackend(NOVA, client=FakeBedrock({NOVA: NoCredentialsError()}))
    with pytest.raises(llm.LLMUnavailable, match="認証情報"):
        be.chat("s", "u")


# ---------------------------------------------------------------- 8 外部送信の禁止
def test_send_not_allowed_by_default(store, tmp_path, fake):
    assert store.settings["llm"]["bedrock"]["allow_external_send"] is False  # 初期状態は送信不可
    store.settings["llm"].update({"enabled": True, "mode": "aws_standard"})
    job, fj = run(store, tmp_path)
    assert fake.calls == [] and any("許可されていない" in i.message for i in job.job_issues)
    with pytest.raises(llm.LLMError):
        llm.make_backend(store.settings)


def test_consent_required_and_preview(store, tmp_path, fake):
    aws_store(store)
    job, fj = run(store, tmp_path, consent=False)
    assert job.ai_pending and fake.calls == []                            # 送信確認がなければ通信しない
    rows = job.aws_send_preview()
    assert rows[0]["chars"] > 0 and rows[0]["tokens"] > 0 and rows[0]["cost_jpy"] > 0
    job.decline_ai()
    assert fj.ai_status == "対象外" and fake.calls == []
    fake.by_model[NOVA] = items(("佐々木", "PERSON", 0.9))
    job.run_ai()                                                          # 許可後にだけ送信
    assert len(fake.calls) == 1 and fj.ai_status == "完了"


def test_blocked_marker_and_redaction(store, tmp_path, fake, caplog):
    aws_store(store)
    job, fj = run(store, tmp_path, text="【AWS送信禁止】佐々木の評価資料\n")
    assert fake.calls == [] and fj.ai_status == "対象外"
    caplog.set_level(logging.DEBUG)
    job, fj = run(store, tmp_path, text="DBのパスワード：Hanako!Pass2026 を佐々木に共有\n", name="p.txt")
    sent = "\n".join(fake.sent_texts())
    assert "Hanako!Pass2026" not in sent and "■■■" in sent             # 認証情報は伏せてから送る
    assert "Hanako!Pass2026" not in caplog.text and "佐々木" not in caplog.text  # 原文をログに出さない


def test_profile_blocked_uses_local_only(store, tmp_path, fake, monkeypatch):
    aws_store(store, blocked_profiles=["external"])
    store.settings["llm"].update({"backend": "ollama", "ollama_model": "m"})
    calls = []

    class Local:
        def chat(self, s, u, max_tokens=1024):
            calls.append(u)
            return json.dumps(items(("佐々木", "PERSON", 0.9)), ensure_ascii=False)
    monkeypatch.setattr(llm, "make_local_backend", lambda s: Local())
    job, fj = run(store, tmp_path)
    assert fake.calls == [] and calls                                      # AWS ではなくローカルAIで処理
    assert any(f.detect_method == DetectMethod.LLM for f in fj.findings)


# ---------------------------------------------------------------- 9 Ollama との切替
def test_switch_between_ollama_bedrock_and_off(store, fake):
    cfg = store.settings["llm"]
    cfg.update({"enabled": True, "mode": "local", "backend": "ollama", "ollama_model": "qwen3:4b"})
    assert isinstance(llm.make_backend(store.settings), llm.OllamaBackend)
    assert llm.make_backend(store.settings, "secondary") is None
    aws_store(store, "aws_precise")
    assert isinstance(llm.make_backend(store.settings), bedrock.BedrockBackend)
    assert llm.make_backend(store.settings, "secondary").model_id == CLAUDE
    cfg["enabled"] = False
    assert llm.make_backend(store.settings) is None
    # 旧版（v1.3）の設定：mode がなくても enabled＋backend でローカルAIとして動く
    old = {"llm": {"enabled": True, "backend": "ollama", "ollama_model": "m"}}
    assert llm.ai_mode(old) == "local" and isinstance(llm.make_backend(old), llm.OllamaBackend)


# ---------------------------------------------------------------- 10 既存マスキングへの影響
def test_masking_and_verify_with_cloud_ai(store, tmp_path, fake):
    aws_store(store)
    fake.by_model[NOVA] = items(("オリオン計画", "PROJECT", 0.9))
    job, fj = run(store, tmp_path, apply=True)
    out = open(fj.output_path, encoding="utf-8").read()
    assert "sasaki@kakuu-shoji.example" not in out and "オリオン計画" not in out
    assert fj.status == Status.VERIFIED


def test_rules_only_unchanged_when_ai_off(store, tmp_path, fake):
    job, fj = run(store, tmp_path, apply=True)
    assert fake.calls == [] and fj.ai_status == "" and fj.status == Status.VERIFIED


# ---------------------------------------------------------------- 11 検査未完了の管理
def test_incomplete_state_persists_through_verify(store, tmp_path, fake):
    aws_store(store)
    fake.by_model[NOVA] = client_error("ThrottlingException")
    p1, p2 = tmp_path / "1.txt", tmp_path / "2.txt"
    p1.write_text(DOC, encoding="utf-8")
    p2.write_text("別文書：山田太郎様。\n", encoding="utf-8")
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p1), str(p2)])
    job.aws_consent = True
    job.scan()
    assert [f.ai_status for f in job.files] == ["未完了", "未完了"]       # 2件目は呼び出さずに未完了
    assert len(fake.calls) == 4                                           # 1件目：初回＋再試行3回のみ
    job.apply(str(tmp_path / "o"))
    job.verify()
    assert all(f.status == Status.NEEDS_REVIEW for f in job.files)        # 「自動検証完了」と表示しない


def test_zero_findings_is_distinct_from_failure(store, tmp_path, fake):
    aws_store(store)
    fake.by_model[NOVA] = items()
    job, fj = run(store, tmp_path, text="特に問題のない文章です。\n", apply=True)
    assert fj.ai_status == "完了" and "指摘なし" in fj.ai_detail
    assert fj.status == Status.VERIFIED


# ---------------------------------------------------------------- 12 トークン数・料金計算
def test_cost_calculation_and_persistence(tmp_path):
    s = {"llm": {"pricing": {"m": {"input": 1.0, "output": 2.0}}, "budget": {"usd_jpy": 150.0, "monthly_jpy": 0}}}
    m = UsageMeter(s, tmp_path)
    assert m.cost_usd("m", 1_000_000, 500_000) == pytest.approx(2.0)
    assert m.jpy(2.0) == pytest.approx(300.0)
    m.start_job()
    m.start_file("a")
    m.record("m", 1200, 300, retries=1)
    assert m.job.input_tokens == 1200 and m.job.output_tokens == 300 and m.job.retries == 1
    assert m.summary()["job_jpy"] == pytest.approx((1200 * 1 + 300 * 2) / 1e6 * 150)
    saved = (tmp_path / "usage.json").read_text(encoding="utf-8")
    assert '"input_tokens": 1200' in saved
    m2 = UsageMeter(s, tmp_path)                                          # 再起動後も今月の累計を引き継ぐ
    assert m2.month.input_tokens == 1200
    # 未登録モデルは安全側の単価
    assert m.cost_usd("unknown-model", 1_000_000, 0) >= 5.0
    assert estimate_tokens("あいう") >= 3 and estimate_tokens("abcd" * 10) >= 10


def test_month_rollover_and_budget_check(tmp_path):
    now = {"t": __import__("datetime").datetime(2026, 11, 30, 23, 0)}
    s = {"llm": {"pricing": {"m": {"input": 1000.0, "output": 0}}, "budget": {"usd_jpy": 100.0, "monthly_jpy": 1000.0,
                                                                              "per_job_jpy": 0, "per_file_jpy": 0}}}
    m = UsageMeter(s, tmp_path, now=lambda: now["t"])
    m.record("m", 9000, 0)                                                # 900 円
    with pytest.raises(BudgetExceeded):
        m.check("m", 2000, 0)                                             # +200 円で上限超え
    now["t"] = now["t"].replace(month=12, day=1)
    assert m.check("m", 2000, 0) == pytest.approx(200.0)                  # 月が変わると新しい月で集計


def test_usage_from_response_metadata(store, tmp_path, fake):
    aws_store(store)
    fake.usage = (4321, 123)
    job, fj = run(store, tmp_path)
    assert job.meter.job.input_tokens == 4321 and job.meter.job.output_tokens == 123


# ---------------------------------------------------------------- 13 GUI スレッドの非ブロッキング
def test_gui_background_call_does_not_block(qt_app):
    from secmask.gui.workers import run_in_background
    got, ticks = [], []
    t0 = time.monotonic()
    th = run_in_background(lambda: (time.sleep(0.5), "ok")[1], got.append, got.append)
    assert time.monotonic() - t0 < 0.2                                    # すぐに制御が戻る
    while not got and time.monotonic() - t0 < 5:
        ticks.append(1)                                                   # 待っている間もイベント処理が回る
        qt_app.processEvents()
        time.sleep(0.01)
    assert got == ["ok"] and len(ticks) > 10
    th.wait(2000)


def test_send_dialog_defaults_to_not_sending(qt_app, store, tmp_path, fake):
    from secmask.gui.ai_dialogs import AwsSendDialog
    aws_store(store)
    job, fj = run(store, tmp_path, consent=False)
    d = AwsSendDialog(None, job)
    assert d.table.rowCount() == 1 and d.btn_no.isDefault() and d.btn_send.isEnabled()
    assert "sasaki@kakuu-shoji.example" in d.sample.toPlainText()        # 送信する文字列を確認できる
    assert fake.calls == []
    d.close()


def test_settings_ai_tab_roundtrip(qt_app, store):
    from secmask.gui.app import MainWindow
    w = MainWindow(store)
    w.open_settings()
    sp = w.settings
    names = [sp.tabs.nav.item(i).text() for i in range(sp.tabs.nav.count())]
    assert "AI連携設定" in names
    assert sp.ai_mode_cmb.currentData() == "off" and sp.box_aws.isHidden()   # 初期状態は AI 無効・AWS 欄は非表示
    sp.ai_mode_cmb.setCurrentIndex(sp.ai_mode_cmb.findData("aws_precise"))
    assert not sp.box_aws.isHidden()
    sp.aws_allow.blockSignals(True)
    sp.aws_allow.setChecked(True)
    sp.aws_allow.blockSignals(False)
    sp.aws_profile.setText("secmask-dev")
    sp.bud_month.setValue(5000)
    sp.aws_sample.setValue(25)
    sp.save()
    cfg = store.settings["llm"]
    assert cfg["enabled"] and cfg["mode"] == "aws_precise"
    assert cfg["bedrock"]["allow_external_send"] and cfg["bedrock"]["profile"] == "secmask-dev"
    assert cfg["budget"]["monthly_jpy"] == 5000 and cfg["bedrock"]["sample_rate"] == 0.25
    assert NOVA in cfg["pricing"] and "aws_access_key_id" not in json.dumps(store.to_dict()).lower()
    w.close_settings()
    w.close()


@pytest.fixture()
def qt_app():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- 設定の移行（v1.3 → v1.4）
def test_legacy_config_migration_does_not_modify_old(tmp_path):
    import hashlib
    from secmask.core.config import ConfigStore, migrate_legacy_config
    old, new = tmp_path / "SecMask", tmp_path / "SecMask-1.4"
    s = ConfigStore(old)
    s.settings["llm"].pop("mode")
    s.settings["llm"].pop("bedrock")
    s.settings["llm"].update({"enabled": True, "backend": "ollama", "ollama_model": "m"})
    s.save()
    (old / "logs").mkdir()
    (old / "logs" / "secmask.log").write_text("log", encoding="utf-8")
    digest = hashlib.sha256((old / "settings.json").read_bytes()).hexdigest()
    assert migrate_legacy_config(old, new)
    assert (new / "settings.v1.3-backup.json").exists() and not (new / "logs").exists()
    n = ConfigStore(new)
    assert llm.ai_mode(n.settings) == "local"                            # 旧設定のローカルAIを引き継ぐ
    assert n.settings["llm"]["bedrock"]["allow_external_send"] is False  # 新機能は既定で無効
    n.settings["ui"]["font_scale"] = 2.0
    n.save()
    assert hashlib.sha256((old / "settings.json").read_bytes()).hexdigest() == digest  # 旧版の設定は変わらない
    assert not migrate_legacy_config(old, new)                            # 2回目以降は何もしない


def test_settings_file_with_bom_is_read(tmp_path):
    from secmask.core.config import ConfigStore
    d = tmp_path / "c"
    d.mkdir()
    (d / "settings.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(
        {"settings": {"llm": {"enabled": True, "mode": "aws_standard"}}}).encode("utf-8"))
    s = ConfigStore(d)
    assert llm.ai_mode(s.settings) == "aws_standard"                     # BOM 付きでも既定値に戻らない
    assert s.settings["llm"]["bedrock"]["allow_external_send"] is False  # 欠けた項目は既定値（送信不可）
