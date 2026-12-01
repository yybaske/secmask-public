"""v1.5.0 ダッシュボード（処理履歴・集計・出力・画面）のテスト。データはすべて架空。"""
import csv
import datetime as dt
import os
import sqlite3
import time

import pytest

from secmask.core import dashboard_data as DD
from secmask.core.history import HistoryStore, store_for
from secmask.core.models import Status
from secmask.core.usage import UsageMeter
from secmask.pipeline import MaskJob

TODAY = dt.date.today()


def day(n):
    return (TODAY - dt.timedelta(days=n)).isoformat()


def frow(key, d, status="自動検証完了", stage="verify", fmt="txt", cats=(("EMAIL", "rule", 2, 2),), ai=(), ai_inc=0,
         residual=0):
    return {"file_key": key, "label": f"{key}_masked.{fmt}", "fmt": fmt, "stage": stage, "status": status, "risk": "高",
            "findings": sum(c[2] for c in cats), "masked": sum(c[3] for c in cats), "residual": residual,
            "review_items": 1 if status == "要確認" else 0, "ai_status": "未完了" if ai_inc else "", "ai_incomplete": ai_inc,
            "error_kind": "出力に失敗しました（TypeError）" if status == "処理失敗" else "",
            "started_at": f"{d} 10:00:00", "finished_at": f"{d} 10:05:00", "day": d,
            "categories": [{"category": c, "method": m, "count": n, "masked": k} for c, m, n, k in cats],
            "ai": [dict(model=m, kind=k, candidates=c, added=a, approved=o, excluded=x, dict_candidates=dc, false_positives=0)
                   for m, k, c, a, o, x, dc in ai]}


def job(jid, d, n=1):
    return {"job_id": jid, "started_at": f"{d} 10:00:00", "finished_at": f"{d} 10:05:00", "profile": "external",
            "ai_mode": "aws_precise", "app_version": "1.5.0", "file_count": n}


NOVA, CLAUDE, LOCAL = "jp.amazon.nova-2-lite-v1:0", "jp.anthropic.claude-sonnet-4-6", "qwen3:4b"


@pytest.fixture()
def hist(tmp_path):
    st = HistoryStore(tmp_path / "history.db")
    st.record_job(job("j1", day(0), 3), [
        frow("a", day(0), cats=(("EMAIL", "rule", 3, 3), ("PERSON", "ai_cloud", 2, 1)),
             ai=((NOVA, "cloud", 5, 2, 1, 1, 1),)),
        frow("b", day(0), status="要確認", cats=(("PHONE", "rule", 1, 1),), residual=2),
        frow("c", day(0), status="処理失敗", fmt="pdf", cats=()),
    ], calls=[{"seq": 0, "ts": f"{day(0)} 10:01:00", "model": NOVA, "kind": "cloud", "latency_ms": 1200, "ok": True},
              {"seq": 1, "ts": f"{day(0)} 10:02:00", "model": NOVA, "kind": "cloud", "latency_ms": 800, "ok": False,
               "error_kind": "LLMUnavailable"}],
        usage=[{"time": f"{day(0)} 10:01:00", "model": NOVA, "input_tokens": 1000, "output_tokens": 200, "cost_usd": 0.01},
               {"time": f"{day(0)} 10:02:00", "model": NOVA, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0,
                "error": "ThrottlingException"}])
    st.record_job(job("j2", day(3), 2), [
        frow("d", day(3), fmt="xlsx", cats=(("EMAIL", "rule", 1, 1), ("COMPANY", "ai_local", 1, 0)),
             ai=((LOCAL, "local", 3, 1, 0, 1, 0),)),
        frow("e", day(3), status="要確認", ai_inc=1, cats=(("PERSON", "rule", 4, 4),)),
    ], calls=[{"seq": 0, "ts": f"{day(3)} 11:00:00", "model": LOCAL, "kind": "local", "latency_ms": 5000, "ok": True}])
    st.record_job(job("j3", day(40), 1), [frow("f", day(40))])  # 30日より前
    return tmp_path


def settings(monthly=3000.0):
    return {"llm": {"budget": {"usd_jpy": 150.0, "monthly_jpy": monthly, "per_job_jpy": 0, "per_file_jpy": 0}, "pricing": {}}}


# ---------------------------------------------------------------- KPI・整合性
def test_kpi_and_consistency(hist):
    d = DD.load(hist, settings(), DD.Filter.period("30d"))
    k = d.kpi
    assert k["files"] == 5 and k["review"] == 2 and k["failed"] == 1 and k["ai_incomplete"] == 1
    assert k["findings"] == 3 + 2 + 1 + 1 + 1 + 4 and k["masked"] == 3 + 1 + 1 + 1 + 0 + 4
    assert k["findings"] == sum(x[2] for x in d.by_category) == sum(x[2] for x in d.daily)  # KPI＝グラフの合計
    assert k["files"] == sum(n for _, n in d.by_status) == sum(x[1] for x in d.daily)
    assert len(d.daily) == 30 and d.daily[-1][0] == TODAY.isoformat()


def test_verified_rate_excludes_review_failed_incomplete(hist):
    d = DD.load(hist, settings(), DD.Filter.period("30d"))
    assert d.kpi["verified"] == 2 and d.kpi["saved"] == 5
    assert d.kpi["verified_rate"] == pytest.approx(0.4)  # 要確認・処理失敗・AI検査未完了は成功に数えない
    statuses = dict(d.by_status)
    assert statuses == {"自動検証完了": 2, "要確認": 2, "処理失敗": 1}
    assert {r["label"] for r in d.review} == {"b_masked.txt", "c_masked.pdf", "e_masked.txt"}


# ---------------------------------------------------------------- 絞り込み
def test_period_filters():
    t = dt.date(2026, 11, 28)
    assert DD.Filter.period("today", today=t).start == t
    assert DD.Filter.period("7d", today=t).start == dt.date(2026, 11, 22)
    assert DD.Filter.period("30d", today=t).start == dt.date(2026, 10, 30)
    assert DD.Filter.period("month", today=t).start == dt.date(2026, 11, 1)
    f = DD.Filter.period("custom", today=t, start=dt.date(2026, 11, 20), end=dt.date(2026, 11, 10))
    assert (f.start, f.end) == (dt.date(2026, 11, 10), dt.date(2026, 11, 20))  # 逆順でも補正


def test_category_model_format_status_filters(hist):
    base = DD.Filter.period("30d")
    d = DD.load(hist, settings(), DD.Filter(base.start, base.end, category="PERSON"))
    assert d.kpi["files"] == 2 and d.kpi["findings"] == 6 and [x[0] for x in d.by_category] == ["PERSON"]
    d = DD.load(hist, settings(), DD.Filter(base.start, base.end, model=NOVA))
    assert d.kpi["files"] == 1 and [m["model"] for m in d.ai_models] == [NOVA]
    d = DD.load(hist, settings(), DD.Filter(base.start, base.end, fmt="xlsx"))
    assert d.kpi["files"] == 1 and d.ai["candidates"] == 3
    d = DD.load(hist, settings(), DD.Filter(base.start, base.end, status="AI検査未完了"))
    assert d.kpi["files"] == 1
    d = DD.load(hist, settings(), DD.Filter.period("today"))
    assert d.kpi["files"] == 3
    d = DD.load(hist, settings(), DD.Filter.period("custom", start=TODAY - dt.timedelta(days=60), end=TODAY))
    assert d.kpi["files"] == 6


def test_duplicate_job_records_are_not_double_counted(hist):
    st = HistoryStore(hist / "history.db")
    for _ in range(3):  # 同じジョブ・同じファイルを何度記録しても1件（検出時→保存時の上書きを想定）
        st.record_job(job("j1", day(0), 3), [frow("a", day(0), cats=(("EMAIL", "rule", 3, 3),))],
                      usage=[{"time": f"{day(0)} 10:01:00", "model": NOVA, "input_tokens": 1000, "output_tokens": 200,
                              "cost_usd": 0.01}])
    d = DD.load(hist, settings(), DD.Filter.period("today"))
    assert d.kpi["files"] == 3 and d.cost["calls"] == 2


# ---------------------------------------------------------------- AI 分析
def test_ai_usage_by_model_and_adoption(hist):
    d = DD.load(hist, settings(), DD.Filter.period("30d"))
    a = d.ai
    assert a["candidates"] == 8 and a["added"] == 3 and a["approved"] == 1 and a["excluded"] == 2
    assert a["adoption_rate"] == pytest.approx(1 / 3) and a["dict_candidates"] == 1
    m = {x["model"]: x for x in d.ai_models}
    assert m[NOVA]["calls"] == 2 and m[NOVA]["errors"] == 1 and m[NOVA]["avg_ms"] == pytest.approx(1000)
    assert m[LOCAL]["kind"] == "ローカルAI" and m[LOCAL]["avg_ms"] == pytest.approx(5000)


def test_precision_recall_only_with_labelled_data(hist):
    d = DD.load(hist, settings(), DD.Filter.period("30d"))
    assert d.ai["evaluation"] is None                          # 正解付きデータがなければ未評価（採用率から推定しない）
    HistoryStore(hist / "history.db").record_evaluation("架空ログ評価", tp=90, fp=10, fn=30)
    ev = DD.load(hist, settings(), DD.Filter.period("30d")).ai["evaluation"]
    assert ev["precision"] == pytest.approx(0.9) and ev["recall"] == pytest.approx(0.75)
    assert ev["f1"] == pytest.approx(2 * 0.9 * 0.75 / 1.65)


def test_learning_events(hist):
    st = HistoryStore(hist / "history.db")
    st.record_learning("candidate", "ai", 3)
    st.record_learning("approved", "ai", 2)
    st.record_learning("approved", "manual", 1)
    a = DD.load(hist, settings(), DD.Filter.period("today")).ai
    assert a["dict_registered_ai"] == 2 and a["dict_registered_all"] == 3 and a["learning_candidates"] == 3


# ---------------------------------------------------------------- コスト・運用
def test_cost_and_budget(hist):
    d = DD.load(hist, settings(), DD.Filter.period("30d"))
    c = d.cost
    assert c["calls"] == 2 and c["errors"] == 1 and c["input_tokens"] == 1000
    assert c["cost_jpy"] == pytest.approx(0.01 * 150) and c["actual_jpy"] is None
    assert d.cost_models[0]["model"] == NOVA and sum(x[1] for x in d.cost_daily) == pytest.approx(c["cost_jpy"])
    s = settings()
    s["llm"]["pricing"] = {"架空モデル": {"input": 1.0, "output": 0.0}}
    UsageMeter(s, hist).record("架空モデル", 16_200_000, 0)  # 16.2 USD × 150 円 ＝ 2,430 円（上限 3,000 円の 81%）
    d = DD.load(hist, s, DD.Filter.period("30d"))
    assert 0.8 <= d.cost["budget_rate"] < 1.0 and any("80" in w or "%" in w for _, w in d.warnings)
    d = DD.load(hist, settings(monthly=1000.0), DD.Filter.period("30d"))
    assert d.cost["budget_rate"] >= 1.0 and d.cost["remaining_jpy"] < 0
    assert any("上限" in w for k, w in d.warnings if k == "danger")
    HistoryStore(hist / "history.db").set_actual_billing(TODAY.strftime("%Y-%m"), 2100.0)
    assert DD.load(hist, settings(), DD.Filter.period("30d")).cost["actual_jpy"] == 2100.0


def test_consecutive_error_warning(tmp_path):
    st = HistoryStore(tmp_path / "history.db")
    st.record_job(job("x", day(0)), [frow("z", day(0))],
                  calls=[{"seq": i, "ts": f"{day(0)} 12:00:0{i}", "model": NOVA, "kind": "cloud", "latency_ms": 10,
                          "ok": False, "error_kind": "LLMUnavailable"} for i in range(3)])
    d = DD.load(tmp_path, settings(), DD.Filter.period("today"))
    assert any("連続で失敗" in w for _, w in d.warnings)


# ---------------------------------------------------------------- 0件・大量データ・出力
def test_empty_history(tmp_path):
    d = DD.load(tmp_path, settings(), DD.Filter.period("7d"))
    assert d.empty and d.kpi["verified_rate"] is None and d.review == [] and d.ai["adoption_rate"] is None
    assert len(d.daily) == 7 and all(x[1] == 0 for x in d.daily)


def test_large_history_performance_and_paging(tmp_path):
    st = HistoryStore(tmp_path / "history.db")
    for j in range(40):
        st.record_job(job(f"big{j}", day(j % 25), 250),
                      [frow(f"k{j}_{i}", day(j % 25), status="要確認" if i % 10 == 0 else "自動検証完了",
                            cats=(("EMAIL", "rule", 2, 2), ("PERSON", "rule", 1, 1))) for i in range(250)])
    t0 = time.perf_counter()
    d = DD.load(tmp_path, settings(), DD.Filter.period("30d"), review_limit=100)
    assert time.perf_counter() - t0 < 5
    assert d.kpi["files"] == 10000 and d.kpi["findings"] == 30000
    assert len(d.review) == 100 and d.review_total == 1000      # 一覧はページ単位で取得


def test_export_csv_and_xlsx(hist, tmp_path):
    d = DD.load(hist, settings(), DD.Filter.period("30d"))
    p1, p2 = tmp_path / "o.csv", tmp_path / "o.xlsx"
    DD.export_csv(d, str(p1))
    DD.export_xlsx(d, str(p2))
    text = p1.read_text(encoding="utf-8-sig")
    assert "■利用状況_KPI" in text and "処理ファイル数,5" in text and "検出精度ではありません" in text
    import openpyxl
    wb = openpyxl.load_workbook(p2)
    assert {"利用状況_KPI", "AI分析", "コスト", "要確認一覧"} <= set(wb.sheetnames)
    rows = {r[0].value: r[1].value for r in wb["利用状況_KPI"].iter_rows(min_row=2)}
    assert rows["処理ファイル数"] == 5 and rows["機密情報検出数"] == d.kpi["findings"]


# ---------------------------------------------------------------- 履歴の記録（パイプライン）
SECRET_NAME = "架空顧客_山田太郎_連絡先"


def run_job(store, tmp_path, text="担当は山田太郎様、連絡先 taro.yamada@kakuu-shoji.example 電話 03-1234-5678\n"):
    p = tmp_path / f"{SECRET_NAME}.txt"
    p.write_text(text, encoding="utf-8")
    job_ = MaskJob(store, "external", ocr=False)
    job_.add_paths([str(p)])
    job_.scan()
    job_.apply(str(tmp_path / "out"))
    job_.verify()
    return job_


def test_pipeline_records_without_sensitive_text(store, tmp_path):
    job_ = run_job(store, tmp_path)
    assert job_.files[0].status == Status.VERIFIED and not job_.history_error
    db = store.dir / "history.db"
    raw = db.read_bytes()
    for secret in ("山田太郎", "taro.yamada", "kakuu-shoji", "03-1234-5678", SECRET_NAME, str(tmp_path)):
        assert secret.encode("utf-8") not in raw                          # 原文・元のファイル名・パスを保存しない
    con = sqlite3.connect(db)
    rows = con.execute("SELECT stage, status, label, findings FROM files").fetchall()
    assert len(rows) == 1 and rows[0][0] == "verify" and rows[0][1] == "自動検証完了"   # 検出時の記録を保存時に上書き
    assert rows[0][2] == "ファイル#1（.txt）" and rows[0][3] >= 3                     # 既定は名前を記録しない
    job_.apply(str(tmp_path / "out2"))                                     # 同じジョブを再保存しても重複しない
    job_.verify()
    assert con.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1
    con.close()


def test_history_failure_does_not_affect_masking(store, tmp_path, monkeypatch):
    import secmask.core.history as H

    def broken(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(H.HistoryStore, "record_job", broken)
    job_ = run_job(store, tmp_path)
    assert job_.files[0].status == Status.VERIFIED                         # マスキング・検証は成功
    assert "処理履歴" in job_.history_error and any("処理履歴" in i.message for i in job_.job_issues)


def test_undetected_word_in_filename_not_stored_by_default(store, tmp_path):
    p = tmp_path / "架空案件コードネーム_ブルーオーシャン.txt"            # ルールでは検出されない語を含む名前
    p.write_text("特に機密情報のない文章です。\n", encoding="utf-8")
    j = MaskJob(store, "external", ocr=False)
    j.add_paths([str(p)])
    j.scan()
    j.apply(str(tmp_path / "out"))
    j.verify()
    raw = (store.dir / "history.db").read_bytes()
    assert "ブルーオーシャン".encode("utf-8") not in raw and "架空案件".encode("utf-8") not in raw


def test_history_disabled_and_names_option(store, tmp_path):
    store.settings.setdefault("history", {})["store_names"] = "masked"
    job_ = run_job(store, tmp_path)
    con = sqlite3.connect(store.dir / "history.db")
    label = con.execute("SELECT label FROM files").fetchone()[0]
    assert label == os.path.basename(job_.files[0].output_path) and "山田太郎" not in label   # 出力名（置換済み）
    con.close()
    store.settings["history"]["enabled"] = False
    (store.dir / "history.db").unlink()
    run_job(store, tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path)
    assert not (store.dir / "history.db").exists()


def test_retention_purge(tmp_path):
    st = HistoryStore(tmp_path / "history.db")
    st.record_job(job("old", day(400)), [frow("o", day(400))])
    st.record_job(job("new", day(1)), [frow("n", day(1))])
    assert st.purge(365) == 1
    d = DD.load(tmp_path, settings(), DD.Filter.period("custom", start=TODAY - dt.timedelta(days=500), end=TODAY))
    assert d.kpi["files"] == 1
    st.clear()
    assert not (tmp_path / "history.db").exists()


def test_ai_stats_recorded_from_pipeline(store, tmp_path, monkeypatch):
    import json
    from secmask.core.detectors import llm

    class Fake:
        model = "架空ローカルモデル"

        def chat(self, system, user, max_tokens=1024):
            if "level" in system:
                return json.dumps({"level": "中", "reasons": [], "concerns": []})
            return json.dumps({"items": [{"text": "オリオン計画", "category": "PROJECT", "confidence": 0.8}]},
                              ensure_ascii=False)
    monkeypatch.setattr(llm, "make_backend", lambda s: Fake())
    job_ = run_job(store, tmp_path, "来期はオリオン計画を進める。\n")
    con = sqlite3.connect(store.dir / "history.db")
    a = con.execute("SELECT model, kind, candidates, added, approved FROM ai_stats").fetchone()
    assert a == ("架空ローカルモデル", "local", 1, 1, 1)
    calls = con.execute("SELECT model, ok FROM ai_calls").fetchall()
    assert calls and all(c == ("架空ローカルモデル", 1) for c in calls)
    con.close()


# ---------------------------------------------------------------- 画面
@pytest.fixture()
def qt_app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _wait(app, cond, limit=10):
    t0 = time.time()
    while not cond() and time.time() - t0 < limit:
        app.processEvents()
        time.sleep(0.02)
    for _ in range(5):
        app.processEvents()


def test_dashboard_gui(qt_app, store, tmp_path):
    from secmask.gui.app import MainWindow
    run_job(store, tmp_path)
    w = MainWindow(store)
    w.apply_theme()
    w.open_dashboard()
    dash = w.dashboard
    assert w.stack.currentWidget() is dash
    _wait(qt_app, lambda: dash.data is not None)
    assert dash.k_files.num.text() == "1" and dash.k_rate.num.text() == "100.0%" and "1 件" in dash.k_rate.lbl.text()
    assert [dash.tabs.tabText(i) for i in range(3)] == ["利用状況", "AI分析", "コスト・運用"]
    assert "未評価" in dash.eval_lbl.text()
    assert dash.c_cat.table.rowCount() == len(dash.data.by_category) > 0     # グラフの値を表でも確認できる
    for size in ((900, 600), (1600, 1000)):                                   # 画面サイズを変えても崩れない
        w.resize(*size)
        qt_app.processEvents()
    dash._drill_category(0)                                                    # ドリルダウン（分類で絞り込み）
    picked = dash.cmb_cat.currentData()
    assert picked is not None
    _wait(qt_app, lambda: dash.data.filter.category == picked and not dash._loading)  # 少し待ってから再集計される
    assert dash.data.filter.category == picked and [x[0] for x in dash.data.by_category] == [picked]
    dash.close_requested.emit()
    assert w.stack.currentIndex() == 0
    w.close()


def test_dashboard_gui_empty(qt_app, store):
    from secmask.gui.app import MainWindow
    w = MainWindow(store)
    w.open_dashboard()
    _wait(qt_app, lambda: w.dashboard.data is not None)
    assert "表示できるデータはありません" in w.dashboard.empty_lbl.text()
    assert w.dashboard.review_count.text() == "該当するファイルはありません"
    w.close()


def test_config_migration_from_v14(tmp_path, monkeypatch):
    from secmask.core import config as C
    monkeypatch.delenv("SECMASK_CONFIG_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    old14 = tmp_path / "SecMask-1.4"
    C.ConfigStore(old14).save()
    (old14 / "usage.json").write_text("{}", encoding="utf-8")
    before = (old14 / "settings.json").read_bytes()
    new = C.default_config_dir()
    assert new == tmp_path / "SecMask-1.6" and (new / "settings.json").exists()
    assert "SecMask-1.4" in (new / "MIGRATED_FROM.txt").read_text(encoding="utf-8")
    assert (old14 / "settings.json").read_bytes() == before                 # 旧版の設定は変更しない


def test_config_migration_prefers_v15_over_v14(tmp_path, monkeypatch):
    from secmask.core import config as C
    monkeypatch.delenv("SECMASK_CONFIG_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    old14, old15 = tmp_path / "SecMask-1.4", tmp_path / "SecMask-1.5"
    C.ConfigStore(old14).save()
    s15 = C.ConfigStore(old15)
    s15.settings["ui"]["font_scale"] = 1.25
    s15.save()
    (old15 / "history.db").write_bytes(b"dummy")
    before = (old15 / "settings.json").read_bytes()
    new = C.default_config_dir()
    assert new == tmp_path / "SecMask-1.6"
    assert "SecMask-1.5" in (new / "MIGRATED_FROM.txt").read_text(encoding="utf-8")  # 直前の版（1.5）を優先
    assert C.ConfigStore(new).settings["ui"]["font_scale"] == 1.25
    assert (new / "history.db").exists()                                    # 処理履歴も引き継ぐ
    assert (old15 / "settings.json").read_bytes() == before                 # 旧版の設定は変更しない
