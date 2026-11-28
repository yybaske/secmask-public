"""処理履歴（ダッシュボード用・v1.5.0）。

保存先：設定フォルダの history.db（SQLite・標準ライブラリのみ）。

方針（機密情報を保存しない）:
  - 保存するのは件数・状態・分類・検出方式・モデルID・トークン数・推定料金・日時・処理時間・エラーの種類だけ。
  - 機密情報の原文・文書本文・認証情報・AI のプロンプト/応答は保存しない。
  - ファイルのパスは保存しない。ファイルの識別子はインストールごとの秘密値つきハッシュ（元のパスに戻せない）。
    一覧に出す名前は既定で「ファイル#番号（形式）」。設定で「マスキング後の出力ファイル名」も選べる
    （ルールで検出されない語がファイル名にあると残るため、既定にはしない）。
  - 同じジョブ・同じファイルは上書き（重複して集計しない）。
  - 保存に失敗してもマスキング処理には影響させない（呼び出し側で利用者に通知する）。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import os
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Optional

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY, started_at TEXT, finished_at TEXT, profile TEXT, ai_mode TEXT,
    app_version TEXT, file_count INTEGER
);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
    file_key TEXT NOT NULL, label TEXT, fmt TEXT, stage TEXT, status TEXT, risk TEXT,
    findings INTEGER, masked INTEGER, residual INTEGER, review_items INTEGER,
    ai_status TEXT, ai_incomplete INTEGER, error_kind TEXT,
    started_at TEXT, finished_at TEXT, day TEXT,
    UNIQUE(job_id, file_key)
);
CREATE INDEX IF NOT EXISTS ix_files_day ON files(day);
CREATE INDEX IF NOT EXISTS ix_files_status ON files(status);
CREATE TABLE IF NOT EXISTS file_categories (
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    category TEXT, method TEXT, count INTEGER, masked INTEGER
);
CREATE INDEX IF NOT EXISTS ix_fc_file ON file_categories(file_id);
CREATE TABLE IF NOT EXISTS ai_stats (
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    model TEXT, kind TEXT, candidates INTEGER, added INTEGER, approved INTEGER, excluded INTEGER,
    dict_candidates INTEGER, false_positives INTEGER
);
CREATE INDEX IF NOT EXISTS ix_ai_file ON ai_stats(file_id);
CREATE TABLE IF NOT EXISTS ai_calls (
    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
    seq INTEGER, ts TEXT, day TEXT, model TEXT, kind TEXT, latency_ms INTEGER, ok INTEGER, error_kind TEXT,
    PRIMARY KEY(job_id, seq)
);
CREATE INDEX IF NOT EXISTS ix_calls_day ON ai_calls(day);
CREATE TABLE IF NOT EXISTS api_usage (
    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
    seq INTEGER, ts TEXT, day TEXT, model TEXT, input_tokens INTEGER, output_tokens INTEGER,
    cost_usd REAL, retries INTEGER, error_kind TEXT,
    PRIMARY KEY(job_id, seq)
);
CREATE INDEX IF NOT EXISTS ix_usage_day ON api_usage(day);
CREATE TABLE IF NOT EXISTS learning_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, kind TEXT, source TEXT, count INTEGER
);
CREATE TABLE IF NOT EXISTS evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, name TEXT, tp INTEGER, fp INTEGER, fn INTEGER
);
CREATE TABLE IF NOT EXISTS billing (month TEXT PRIMARY KEY, actual_jpy REAL, note TEXT);
"""

_LOCK = threading.Lock()


def _now() -> _dt.datetime:
    return _dt.datetime.now()


def _ts(t: Optional[_dt.datetime] = None) -> str:
    return (t or _now()).strftime("%Y-%m-%d %H:%M:%S")


def method_group(dm) -> str:
    """検出方式を集計用の区分にまとめる。"""
    v = getattr(dm, "name", str(dm))
    if v == "LLM":
        return "ai_local"
    if v == "CLOUD_LLM":
        return "ai_cloud"
    if v == "PROPAGATION":
        return "propagation"
    if v == "MANUAL":
        return "manual"
    return "rule"


class HistoryStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            con = sqlite3.connect(str(self.path), timeout=10)
            try:
                con.execute("PRAGMA foreign_keys = ON")
                con.executescript(SCHEMA)
                con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema', ?)", (str(SCHEMA_VERSION),))
                yield con
                con.commit()
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()

    # ------------------------------------------------------------ 記録
    def record_job(self, job: dict, files: list[dict], calls: Iterable[dict] = (), usage: Iterable[dict] = ()) -> None:
        """ジョブ1件分を記録（同じジョブID・ファイル識別子は上書き。API 記録は同じ番号を二重に入れない）。"""
        with self.connect() as con:
            con.execute("INSERT INTO jobs(job_id, started_at, finished_at, profile, ai_mode, app_version, file_count) "
                        "VALUES (:job_id, :started_at, :finished_at, :profile, :ai_mode, :app_version, :file_count) "
                        "ON CONFLICT(job_id) DO UPDATE SET finished_at=excluded.finished_at, ai_mode=excluded.ai_mode, "
                        "file_count=excluded.file_count", job)
            for f in files:
                old = con.execute("SELECT id FROM files WHERE job_id=? AND file_key=?", (job["job_id"], f["file_key"])).fetchone()
                if old:
                    con.execute("DELETE FROM files WHERE id=?", (old[0],))  # 子テーブルは CASCADE で消える
                cur = con.execute(
                    "INSERT INTO files(job_id, file_key, label, fmt, stage, status, risk, findings, masked, residual, "
                    "review_items, ai_status, ai_incomplete, error_kind, started_at, finished_at, day) VALUES "
                    "(:job_id, :file_key, :label, :fmt, :stage, :status, :risk, :findings, :masked, :residual, "
                    ":review_items, :ai_status, :ai_incomplete, :error_kind, :started_at, :finished_at, :day)",
                    {**f, "job_id": job["job_id"]})
                fid = cur.lastrowid
                con.executemany("INSERT INTO file_categories(file_id, category, method, count, masked) VALUES (?,?,?,?,?)",
                                [(fid, c["category"], c["method"], c["count"], c["masked"]) for c in f.get("categories", [])])
                con.executemany("INSERT INTO ai_stats(file_id, model, kind, candidates, added, approved, excluded, "
                                "dict_candidates, false_positives) VALUES (?,?,?,?,?,?,?,?,?)",
                                [(fid, a["model"], a["kind"], a["candidates"], a["added"], a["approved"], a["excluded"],
                                  a.get("dict_candidates", 0), a.get("false_positives", 0)) for a in f.get("ai", [])])
            con.executemany("INSERT OR IGNORE INTO ai_calls(job_id, seq, ts, day, model, kind, latency_ms, ok, error_kind) "
                            "VALUES (?,?,?,?,?,?,?,?,?)",
                            [(job["job_id"], c["seq"], c["ts"], c["ts"][:10], c["model"], c["kind"], c["latency_ms"],
                              1 if c["ok"] else 0, c.get("error_kind", "")) for c in calls])
            con.executemany("INSERT OR IGNORE INTO api_usage(job_id, seq, ts, day, model, input_tokens, output_tokens, "
                            "cost_usd, retries, error_kind) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            [(job["job_id"], i, u["time"], u["time"][:10], u["model"], u["input_tokens"],
                              u["output_tokens"], u["cost_usd"], u.get("retries", 0), u.get("error", ""))
                             for i, u in enumerate(usage)])

    def record_learning(self, kind: str, source: str, count: int) -> None:
        if count <= 0:
            return
        t = _now()
        with self.connect() as con:
            con.execute("INSERT INTO learning_events(ts, day, kind, source, count) VALUES (?,?,?,?,?)",
                        (_ts(t), t.strftime("%Y-%m-%d"), kind, source, int(count)))

    def record_evaluation(self, name: str, tp: int, fp: int, fn: int) -> None:
        t = _now()
        with self.connect() as con:
            con.execute("INSERT INTO evaluations(ts, day, name, tp, fp, fn) VALUES (?,?,?,?,?,?)",
                        (_ts(t), t.strftime("%Y-%m-%d"), name[:80], int(tp), int(fp), int(fn)))

    def set_actual_billing(self, month: str, actual_jpy: Optional[float], note: str = "") -> None:
        with self.connect() as con:
            if actual_jpy is None:
                con.execute("DELETE FROM billing WHERE month=?", (month,))
            else:
                con.execute("INSERT INTO billing(month, actual_jpy, note) VALUES (?,?,?) ON CONFLICT(month) DO UPDATE "
                            "SET actual_jpy=excluded.actual_jpy, note=excluded.note", (month, float(actual_jpy), note[:100]))

    # ------------------------------------------------------------ 保持期間・削除
    def purge(self, retention_days: int) -> int:
        """保持期間（日）より古いジョブを削除。0 以下なら何もしない。"""
        if retention_days <= 0 or not self.path.exists():
            return 0
        limit = (_now() - _dt.timedelta(days=retention_days)).strftime("%Y-%m-%d")
        with self.connect() as con:
            n = con.execute("DELETE FROM jobs WHERE substr(COALESCE(finished_at, started_at),1,10) < ?", (limit,)).rowcount
            con.execute("DELETE FROM learning_events WHERE day < ?", (limit,))
            con.execute("DELETE FROM evaluations WHERE day < ?", (limit,))
        return n

    def clear(self) -> None:
        """履歴をすべて削除する（ファイルごと作り直す）。"""
        with _LOCK:
            for suffix in ("", "-wal", "-shm", "-journal"):
                p = Path(str(self.path) + suffix)
                if p.exists():
                    p.unlink()


def history_settings(settings: dict) -> dict:
    h = settings.setdefault("history", {})
    h.setdefault("enabled", True)
    # none（既定）: 「ファイル#番号」だけを記録 / masked: マスキング後の出力ファイル名を記録
    # ファイル名に検出されない機密語（顧客名・案件名など）が含まれる場合に履歴へ残らないよう、既定は名前を記録しない
    h.setdefault("store_names", "none")
    h.setdefault("retention_days", 365)
    if not h.get("salt"):
        h["salt"] = secrets.token_hex(16)     # ファイル識別子のハッシュ用（インストールごと）
    return h


def file_key(settings: dict, path: str) -> str:
    salt = history_settings(settings)["salt"]
    return hashlib.sha256((salt + "|" + os.path.normcase(os.path.abspath(path))).encode("utf-8")).hexdigest()[:32]


def store_for(config_dir: Path) -> HistoryStore:
    return HistoryStore(Path(config_dir) / "history.db")
