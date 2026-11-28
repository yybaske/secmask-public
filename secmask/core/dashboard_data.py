"""ダッシュボードの集計（v1.5.0）。処理履歴（history.db）と使用量（usage.json）から集計する。

- KPI・グラフ・一覧は同じ絞り込み条件（期間・ファイル形式・処理状態・分類・モデル）から求める。
  例：KPI「機密情報検出数」＝ 分類別グラフの合計 ＝ 日別検出数グラフの合計。
- 「要確認」「処理失敗」「AI検査未完了」は成功（自動検証完了）として数えない。
- AI 候補の「採用率」は利用者が対象として残した割合であり、検出精度ではない。
  Precision / Recall / F1 は正解付き評価データ（evaluations）がある場合だけ計算する。
- 推定料金はアプリ内の推定値。実請求額は利用者が入力した場合だけ表示する（AWS からは取得しない）。
"""
from __future__ import annotations

import csv
import datetime as _dt
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .categories import get_category
from .history import HistoryStore
from .usage import UsageMeter

STATUS_ORDER = ["自動検証完了", "マスキング済み", "要確認", "処理失敗", "検出済み", "未処理"]
PERIODS = [("today", "今日"), ("7d", "過去7日間"), ("30d", "過去30日間"), ("month", "今月"), ("custom", "任意期間")]
MODEL_KIND = {"local": "ローカルAI", "cloud": "クラウドAI"}


@dataclass
class Filter:
    start: _dt.date
    end: _dt.date
    fmt: Optional[str] = None
    status: Optional[str] = None
    category: Optional[str] = None
    model: Optional[str] = None

    @classmethod
    def period(cls, kind: str, today: Optional[_dt.date] = None, start=None, end=None, **kw) -> "Filter":
        t = today or _dt.date.today()
        if kind == "today":
            s = e = t
        elif kind == "7d":
            s, e = t - _dt.timedelta(days=6), t
        elif kind == "30d":
            s, e = t - _dt.timedelta(days=29), t
        elif kind == "month":
            s, e = t.replace(day=1), t
        else:
            s, e = start or t, end or t
            if s > e:
                s, e = e, s
        return cls(s, e, **kw)

    def describe(self) -> str:
        parts = [f"期間 {self.start:%Y-%m-%d}〜{self.end:%Y-%m-%d}"]
        if self.fmt:
            parts.append(f"形式 .{self.fmt}")
        if self.status:
            parts.append(f"状態 {self.status}")
        if self.category:
            parts.append(f"分類 {get_category(self.category).name}")
        if self.model:
            parts.append(f"モデル {self.model}")
        return "・".join(parts)


@dataclass
class DashboardData:
    filter: Filter
    kpi: dict = field(default_factory=dict)
    daily: list = field(default_factory=list)          # (日付, ファイル数, 検出数)
    by_category: list = field(default_factory=list)    # (分類ID, 分類名, 件数, マスキング件数)
    by_status: list = field(default_factory=list)      # (状態, ファイル数)
    review: list = field(default_factory=list)         # 要確認・失敗・AI検査未完了の一覧
    review_total: int = 0
    ai: dict = field(default_factory=dict)
    ai_models: list = field(default_factory=list)
    cost: dict = field(default_factory=dict)
    cost_daily: list = field(default_factory=list)
    cost_models: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    options: dict = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not self.kpi.get("files")


def _where(f: Filter, alias: str = "f") -> tuple[str, list]:
    w = [f"{alias}.day BETWEEN ? AND ?"]
    p: list = [f.start.isoformat(), f.end.isoformat()]
    if f.fmt:
        w.append(f"{alias}.fmt = ?")
        p.append(f.fmt)
    if f.status:
        if f.status == "AI検査未完了":
            w.append(f"{alias}.ai_incomplete = 1")
        else:
            w.append(f"{alias}.status = ?")
            p.append(f.status)
    if f.category:
        w.append(f"EXISTS (SELECT 1 FROM file_categories c WHERE c.file_id = {alias}.id AND c.category = ?)")
        p.append(f.category)
    if f.model:
        w.append(f"EXISTS (SELECT 1 FROM ai_stats a WHERE a.file_id = {alias}.id AND a.model = ?)")
        p.append(f.model)
    return " AND ".join(w), p


def _rate(num, den) -> Optional[float]:
    return (num / den) if den else None


def load(config_dir: Path, settings: dict, flt: Filter, review_limit: int = 500, review_offset: int = 0,
         review_search: str = "", review_sort: str = "finished_at DESC") -> DashboardData:
    """集計する（GUI では別スレッドで呼ぶ）。履歴がなくても空の結果を返す。"""
    d = DashboardData(flt)
    store = HistoryStore(Path(config_dir) / "history.db")
    usd_jpy = float((settings.get("llm", {}).get("budget") or {}).get("usd_jpy", 155.0))
    with store.connect() as con:
        con.row_factory = sqlite3.Row
        w, p = _where(flt)
        cat_cond = " AND c.category = ?" if flt.category else ""
        cat_p = [flt.category] if flt.category else []
        files_sql = f"SELECT f.id FROM files f WHERE {w}"
        # ---------------- KPI
        r = con.execute(f"""SELECT COUNT(*) n, SUM(f.status='自動検証完了') ok, SUM(f.stage='verify') saved,
                SUM(f.status='要確認') review, SUM(f.status='処理失敗') failed, SUM(f.ai_incomplete) ai_inc,
                SUM(f.residual) residual FROM files f WHERE {w}""", p).fetchone()
        c = con.execute(f"SELECT COALESCE(SUM(c.count),0) n, COALESCE(SUM(c.masked),0) m FROM file_categories c "
                        f"WHERE c.file_id IN ({files_sql}){cat_cond}", p + cat_p).fetchone()
        d.kpi = {"files": r["n"] or 0, "verified": r["ok"] or 0, "saved": r["saved"] or 0,
                 "review": r["review"] or 0, "failed": r["failed"] or 0, "ai_incomplete": r["ai_inc"] or 0,
                 "residual": r["residual"] or 0, "findings": c["n"], "masked": c["m"]}
        d.kpi["verified_rate"] = _rate(d.kpi["verified"], d.kpi["saved"])  # 保存まで進んだファイルに対する割合
        # ---------------- 日別・分類別・状態別
        days = {row["day"]: [row["n"], 0] for row in con.execute(
            f"SELECT f.day day, COUNT(*) n FROM files f WHERE {w} GROUP BY f.day", p)}
        for row in con.execute(f"SELECT f.day day, SUM(c.count) n FROM files f JOIN file_categories c ON c.file_id=f.id "
                               f"WHERE {w}{cat_cond} GROUP BY f.day", p + cat_p):
            days.setdefault(row["day"], [0, 0])[1] = row["n"] or 0
        if (flt.end - flt.start).days <= 400:  # 0件の日も並べる
            cur = flt.start
            while cur <= flt.end:
                k = cur.isoformat()
                d.daily.append((k, *days.get(k, [0, 0])))
                cur += _dt.timedelta(days=1)
        else:  # 長い期間はデータのある日だけ（合計は KPI と一致）
            d.daily = [(k, *v) for k, v in sorted(days.items())]
        d.by_category = [(row["category"], get_category(row["category"]).name, row["n"], row["m"]) for row in con.execute(
            f"SELECT c.category category, SUM(c.count) n, SUM(c.masked) m FROM file_categories c "
            f"WHERE c.file_id IN ({files_sql}){cat_cond} GROUP BY c.category ORDER BY n DESC", p + cat_p)]
        st = {row["status"]: row["n"] for row in con.execute(
            f"SELECT f.status status, COUNT(*) n FROM files f WHERE {w} GROUP BY f.status", p)}
        d.by_status = [(s, st.pop(s)) for s in STATUS_ORDER if s in st] + sorted(st.items())
        # ---------------- 要確認一覧（要確認・処理失敗・AI検査未完了）
        rw = f"({w}) AND (f.status IN ('要確認','処理失敗') OR f.ai_incomplete = 1)"
        rp = list(p)
        if review_search:
            rw += " AND (f.label LIKE ? OR f.fmt LIKE ? OR f.status LIKE ?)"
            rp += [f"%{review_search}%"] * 3
        sort = review_sort if review_sort in _SORTS else "finished_at DESC"
        d.review_total = con.execute(f"SELECT COUNT(*) FROM files f WHERE {rw}", rp).fetchone()[0]
        d.review = [dict(row) for row in con.execute(
            f"SELECT f.id, f.finished_at, f.label, f.fmt, f.status, f.residual, f.review_items, f.ai_status, "
            f"f.ai_incomplete, f.error_kind, f.findings, f.job_id FROM files f WHERE {rw} ORDER BY f.{sort} "
            f"LIMIT ? OFFSET ?", rp + [review_limit, review_offset])]
        # ---------------- AI 分析
        mcond = " AND a.model = ?" if flt.model else ""
        mp = [flt.model] if flt.model else []
        a = con.execute(f"""SELECT COALESCE(SUM(candidates),0) cand, COALESCE(SUM(added),0) added,
                COALESCE(SUM(approved),0) ok, COALESCE(SUM(excluded),0) ng, COALESCE(SUM(dict_candidates),0) dc,
                COALESCE(SUM(false_positives),0) fp FROM ai_stats a WHERE a.file_id IN ({files_sql}){mcond}""",
                        p + mp).fetchone()
        jobs_sql = f"SELECT DISTINCT f.job_id FROM files f WHERE {w}"
        lev = {(row["kind"], row["source"]): row["n"] for row in con.execute(
            "SELECT kind, source, SUM(count) n FROM learning_events WHERE day BETWEEN ? AND ? GROUP BY kind, source",
            [flt.start.isoformat(), flt.end.isoformat()])}
        d.ai = {"candidates": a["cand"], "added": a["added"], "approved": a["ok"], "excluded": a["ng"],
                "adoption_rate": _rate(a["ok"], a["ok"] + a["ng"]), "dict_candidates": a["dc"],
                "false_positives": a["fp"],
                "dict_registered_ai": sum(v for (k, s), v in lev.items() if k == "approved" and s == "ai"),
                "dict_registered_all": sum(v for (k, s), v in lev.items() if k == "approved"),
                "learning_candidates": sum(v for (k, s), v in lev.items() if k == "candidate"),
                "learning_rejected": sum(v for (k, s), v in lev.items() if k == "rejected")}
        ev = con.execute("SELECT COUNT(*) n, SUM(tp) tp, SUM(fp) fp, SUM(fn) fn FROM evaluations WHERE day BETWEEN ? AND ?",
                         [flt.start.isoformat(), flt.end.isoformat()]).fetchone()
        if ev["n"]:
            tp, fpv, fn = ev["tp"] or 0, ev["fp"] or 0, ev["fn"] or 0
            prec, rec = _rate(tp, tp + fpv), _rate(tp, tp + fn)
            f1 = (2 * prec * rec / (prec + rec)) if prec and rec else None
            d.ai["evaluation"] = {"runs": ev["n"], "tp": tp, "fp": fpv, "fn": fn, "precision": prec, "recall": rec, "f1": f1}
        else:
            d.ai["evaluation"] = None
        models: dict[str, dict] = {}
        for row in con.execute(f"""SELECT a.model model, a.kind kind, COUNT(DISTINCT a.file_id) files,
                SUM(candidates) cand, SUM(added) added, SUM(approved) ok, SUM(excluded) ng FROM ai_stats a
                WHERE a.file_id IN ({files_sql}){mcond} GROUP BY a.model, a.kind""", p + mp):
            models[row["model"]] = {"model": row["model"], "kind": MODEL_KIND.get(row["kind"], row["kind"]),
                                    "files": row["files"], "candidates": row["cand"] or 0, "added": row["added"] or 0,
                                    "approved": row["ok"] or 0, "excluded": row["ng"] or 0,
                                    "calls": 0, "errors": 0, "avg_ms": None}
        ccond = " AND model = ?" if flt.model else ""
        for row in con.execute(f"""SELECT model, kind, COUNT(*) n, SUM(ok=0) err, AVG(latency_ms) ms FROM ai_calls
                WHERE job_id IN ({jobs_sql}){ccond} GROUP BY model, kind""", p + mp):
            m = models.setdefault(row["model"], {"model": row["model"], "kind": MODEL_KIND.get(row["kind"], row["kind"]),
                                                 "files": 0, "candidates": 0, "added": 0, "approved": 0, "excluded": 0})
            m.update({"calls": row["n"], "errors": row["err"] or 0, "avg_ms": row["ms"]})
        d.ai_models = sorted(models.values(), key=lambda m: -(m.get("calls") or 0))
        # ---------------- コスト・運用
        u = con.execute(f"""SELECT COUNT(*) n, COALESCE(SUM(input_tokens),0) it, COALESCE(SUM(output_tokens),0) ot,
                COALESCE(SUM(cost_usd),0) usd, SUM(error_kind != '') err FROM api_usage
                WHERE job_id IN ({jobs_sql}){ccond}""", p + mp).fetchone()
        lat = con.execute(f"SELECT AVG(latency_ms) ms FROM ai_calls WHERE kind='cloud' AND job_id IN ({jobs_sql}){ccond}",
                          p + mp).fetchone()
        d.cost_daily = [(row["day"], (row["usd"] or 0) * usd_jpy, row["n"]) for row in con.execute(
            f"SELECT day, SUM(cost_usd) usd, COUNT(*) n FROM api_usage WHERE job_id IN ({jobs_sql}){ccond} "
            f"GROUP BY day ORDER BY day", p + mp)]
        d.cost_models = [{"model": row["model"], "calls": row["n"], "input_tokens": row["it"] or 0,
                          "output_tokens": row["ot"] or 0, "cost_jpy": (row["usd"] or 0) * usd_jpy, "errors": row["err"] or 0}
                         for row in con.execute(
            f"SELECT model, COUNT(*) n, SUM(input_tokens) it, SUM(output_tokens) ot, SUM(cost_usd) usd, "
            f"SUM(error_kind != '') err FROM api_usage WHERE job_id IN ({jobs_sql}){ccond} GROUP BY model "
            f"ORDER BY usd DESC", p + mp)]
        month_key = _dt.date.today().strftime("%Y-%m")
        bill = con.execute("SELECT actual_jpy, note FROM billing WHERE month=?", (month_key,)).fetchone()
        recent = [row["ok"] for row in con.execute("SELECT ok FROM ai_calls ORDER BY ts DESC, seq DESC LIMIT 10")]
        # ---------------- 絞り込みの選択肢
        d.options = {
            "fmt": [row[0] for row in con.execute("SELECT DISTINCT fmt FROM files ORDER BY fmt") if row[0]],
            "status": [row[0] for row in con.execute("SELECT DISTINCT status FROM files") if row[0]],
            "category": [row[0] for row in con.execute("SELECT DISTINCT category FROM file_categories ORDER BY category")],
            "model": sorted({row[0] for row in con.execute("SELECT DISTINCT model FROM ai_stats UNION SELECT DISTINCT model FROM ai_calls") if row[0]}),
        }
    # 当月の推定料金は既存の料金管理（usage.json）を利用する
    month = UsageMeter(settings, Path(config_dir)).summary()
    limit = month["monthly_limit_jpy"]
    d.cost = {"calls": u["n"], "input_tokens": u["it"], "output_tokens": u["ot"], "cost_jpy": u["usd"] * usd_jpy,
              "errors": u["err"] or 0, "avg_ms": lat["ms"], "month_key": month["month_key"],
              "month_jpy": month["month_jpy"], "monthly_limit_jpy": limit,
              "budget_rate": _rate(month["month_jpy"], limit), "remaining_jpy": (limit - month["month_jpy"]) if limit else None,
              "actual_jpy": bill["actual_jpy"] if bill else None, "actual_note": bill["note"] if bill else "",
              "usd_jpy": usd_jpy}
    # ---------------- 警告
    br = d.cost["budget_rate"]
    if br is not None and br >= 1.0:
        d.warnings.append(("danger", f"今月の推定利用料金が予算上限（{limit:,.0f}円）に達しています。クラウドAIの呼び出しは停止されます。"))
    elif br is not None and br >= 0.8:
        d.warnings.append(("warn", f"今月の推定利用料金が予算上限の {br * 100:.0f}% に達しました（残り {d.cost['remaining_jpy']:,.0f}円）。"))
    streak = 0
    for ok in recent:
        if ok:
            break
        streak += 1
    if streak >= 3:
        d.warnings.append(("danger", f"直近の AI 呼び出しが {streak} 回連続で失敗しています（接続・認証・利用制限を確認してください）。"))
    if d.kpi["ai_incomplete"]:
        d.warnings.append(("warn", f"AI検査が完了していないファイルが {d.kpi['ai_incomplete']} 件あります（成功として数えていません）。"))
    return d


_SORTS = {"finished_at DESC", "finished_at ASC", "residual DESC", "status ASC", "label ASC", "fmt ASC"}


# ------------------------------------------------------------ 出力
def sections(d: DashboardData) -> list[tuple[str, list[str], list[list]]]:
    """CSV・Excel 出力用の表（集計値のみ。原文・パスは含まない）。"""
    k, a, c = d.kpi, d.ai, d.cost
    pct = lambda v: "" if v is None else f"{v * 100:.1f}%"
    out = [
        ("条件", ["項目", "値"], [["絞り込み", d.filter.describe()],
                              ["出力日時", _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")]]),
        ("利用状況_KPI", ["指標", "値"], [["処理ファイル数", k.get("files", 0)], ["機密情報検出数", k.get("findings", 0)],
                                     ["マスキング実施数", k.get("masked", 0)], ["検証完了率", pct(k.get("verified_rate"))],
                                     ["自動検証完了", k.get("verified", 0)], ["保存まで進んだファイル", k.get("saved", 0)],
                                     ["要確認ファイル数", k.get("review", 0)], ["処理失敗数", k.get("failed", 0)],
                                     ["AI検査未完了", k.get("ai_incomplete", 0)]]),
        ("日別", ["日付", "処理ファイル数", "機密情報検出数"], [list(x) for x in d.daily]),
        ("分類別", ["分類ID", "分類", "検出件数", "マスキング件数"], [list(x) for x in d.by_category]),
        ("状態別", ["処理状態", "ファイル数"], [list(x) for x in d.by_status]),
        ("要確認一覧", ["処理日時", "ファイル（マスキング後の名前）", "形式", "状態", "残存候補", "要確認事項", "AI検査", "エラー"],
         [[r["finished_at"], r["label"], r["fmt"], r["status"], r["residual"], r["review_items"],
           r["ai_status"] or "-", r["error_kind"]] for r in d.review]),
        ("AI分析", ["指標", "値"], [["AIの検出候補数", a.get("candidates", 0)], ["ルールで未検出の追加候補数", a.get("added", 0)],
                                ["採用（対象として残した）", a.get("approved", 0)], ["除外", a.get("excluded", 0)],
                                ["採用率（※検出精度ではありません）", pct(a.get("adoption_rate"))],
                                ["辞書登録候補数", a.get("dict_candidates", 0)], ["誤検出の報告", a.get("false_positives", 0)],
                                ["辞書登録済み（AI由来・期間内に承認）", a.get("dict_registered_ai", 0)],
                                ["辞書登録済み（全体・期間内に承認）", a.get("dict_registered_all", 0)]]
         + ([["Precision", pct(a["evaluation"]["precision"])], ["Recall", pct(a["evaluation"]["recall"])],
             ["F1", pct(a["evaluation"]["f1"])]] if a.get("evaluation") else [["Precision / Recall / F1", "正解付き評価データなし（未評価）"]])),
        ("AI_モデル別", ["モデル", "種類", "ファイル数", "呼び出し回数", "平均処理時間(ms)", "エラー", "候補数", "追加候補", "採用", "除外"],
         [[m["model"], m["kind"], m["files"], m.get("calls", 0), "" if m.get("avg_ms") is None else round(m["avg_ms"]),
           m.get("errors", 0), m["candidates"], m["added"], m["approved"], m["excluded"]] for m in d.ai_models]),
        ("コスト", ["指標", "値"], [["当月の推定利用料金（円）", round(c.get("month_jpy", 0), 1)],
                                ["予算上限（円）", c.get("monthly_limit_jpy", 0)], ["予算消化率", pct(c.get("budget_rate"))],
                                ["残予算（円）", "" if c.get("remaining_jpy") is None else round(c["remaining_jpy"], 1)],
                                ["実請求額（円・手入力）", "未入力" if c.get("actual_jpy") is None else c["actual_jpy"]],
                                ["期間内の推定料金（円）", round(c.get("cost_jpy", 0), 2)], ["API呼び出し回数", c.get("calls", 0)],
                                ["入力トークン", c.get("input_tokens", 0)], ["出力トークン", c.get("output_tokens", 0)],
                                ["APIエラー件数", c.get("errors", 0)],
                                ["平均応答時間(ms)", "" if c.get("avg_ms") is None else round(c["avg_ms"])],
                                ["注記", "推定料金はトークン数×設定の単価×為替による推定値です。実際の請求額とは異なる場合があります。"]]),
        ("コスト_日別", ["日付", "推定料金（円）", "呼び出し回数"], [[x[0], round(x[1], 2), x[2]] for x in d.cost_daily]),
        ("コスト_モデル別", ["モデル", "呼び出し回数", "入力トークン", "出力トークン", "推定料金（円）", "エラー"],
         [[m["model"], m["calls"], m["input_tokens"], m["output_tokens"], round(m["cost_jpy"], 2), m["errors"]]
          for m in d.cost_models]),
    ]
    return out


def export_csv(d: DashboardData, path: str) -> None:
    """1つの CSV に表を順に書き出す（Excel で開けるよう BOM 付き UTF-8）。"""
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        for title, head, rows in sections(d):
            w.writerow([f"■{title}"])
            w.writerow(head)
            w.writerows(rows)
            w.writerow([])


def export_xlsx(d: DashboardData, path: str) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    wb.remove(wb.active)
    for title, head, rows in sections(d):
        ws = wb.create_sheet(title[:31])
        ws.append(head)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for r in rows:
            ws.append(r)
        for col in ws.columns:
            width = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(60, max(10, width * 1.6))
    wb.save(path)
