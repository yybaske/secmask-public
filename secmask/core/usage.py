"""クラウドAI（Amazon Bedrock）の使用量記録・推定料金・利用上限（v1.4.0）。

方針:
  - 記録するのは「モデルID・トークン数・回数・推定料金・日時・エラー/再試行回数」だけ。
    プロンプト・原文・AIの応答・認証情報は一切保存しない。
  - 料金は設定の単価（USD / 100万トークン）と為替レートから計算する「推定値」。
    実際の AWS 請求額とは異なる場合がある（税・為替・割引・料金改定・端数処理など）。
  - 呼び出し前は最大出力トークン数を含めた見積もりで上限を判定し、超える場合は呼び出さない。
    呼び出し後は Bedrock 応答の usage（inputTokens / outputTokens）で実績を記録する。
  - 月間の累計は設定フォルダの usage.json に保存し、月が変わると新しい月として集計する。
    （AWS Budgets / CloudWatch 等と連携する場合は、export_month() の値を外部に渡す想定）
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# 既定単価（USD / 100万トークン）。AWS Price List API（ap-northeast-1）で 2026-11-28 に確認した値。
# 料金は改定されるため、設定画面または settings.json の llm.pricing で必ず最新値に更新すること。
DEFAULT_PRICING = {
    "jp.amazon.nova-2-lite-v1:0": {"input": 0.396, "output": 3.311},
    "global.amazon.nova-2-lite-v1:0": {"input": 0.33, "output": 2.75},
    "amazon.nova-lite-v1:0": {"input": 0.072, "output": 0.288},
    "apac.amazon.nova-lite-v1:0": {"input": 0.072, "output": 0.288},
    "amazon.nova-micro-v1:0": {"input": 0.042, "output": 0.168},
    "jp.anthropic.claude-sonnet-4-6": {"input": 3.30, "output": 16.50},
    "global.anthropic.claude-sonnet-4-6": {"input": 3.00, "output": 15.00},
    "jp.anthropic.claude-haiku-4-5-20251001-v1:0": {"input": 1.10, "output": 5.50},
}
# 単価が未登録のモデルは、安全側（高め）の単価で見積もる
FALLBACK_PRICE = {"input": 5.0, "output": 25.0}

DEFAULT_BUDGET = {
    "usd_jpy": 155.0,          # 為替レート（1ドル＝円）
    "per_file_jpy": 100.0,     # 1ファイルあたりの推定料金上限
    "per_job_jpy": 500.0,      # 1回の検出（ジョブ）あたりの推定料金上限
    "monthly_jpy": 3000.0,     # 月間の推定料金上限（このアプリでの利用分）
    "on_limit": "stop_ai",     # stop_ai: AI確認だけ止めてルール結果で続行 / cancel: 検出を中止
}

DISCLAIMER = ("表示の料金は、トークン数と設定した単価・為替レートから計算した推定値です。"
              "実際の AWS の請求額（税・為替・割引・料金改定を含む）とは異なる場合があります。"
              "正確な金額は AWS の請求ダッシュボードで確認してください。")


class BudgetExceeded(Exception):
    """推定料金が上限に達したため、AI の呼び出しを行わなかった。"""

    def __init__(self, scope: str, limit_jpy: float, would_be_jpy: float):
        self.scope, self.limit_jpy, self.would_be_jpy = scope, limit_jpy, would_be_jpy
        names = {"file": "1ファイルあたり", "job": "1回の検出あたり", "month": "今月"}
        super().__init__(f"{names.get(scope, scope)}の推定料金の上限（{limit_jpy:,.0f}円）に達するため、"
                         f"クラウドAIの呼び出しを停止しました（呼び出した場合の推定累計 {would_be_jpy:,.1f}円）")


def estimate_tokens(text: str) -> int:
    """送信前の概算トークン数。日本語は1文字≒1トークン強、英数字は約4文字≒1トークンとして安全側に見積もる。"""
    if not text:
        return 0
    ascii_n = sum(1 for c in text if ord(c) < 128)
    return int((len(text) - ascii_n) * 1.2 + ascii_n / 3.5) + 8


@dataclass
class Tally:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    errors: int = 0
    retries: int = 0
    by_model: dict = field(default_factory=dict)

    def add(self, model: str, inp: int, out: int, cost: float, errors: int = 0, retries: int = 0, calls: int = 1):
        self.calls += calls
        self.input_tokens += inp
        self.output_tokens += out
        self.cost_usd += cost
        self.errors += errors
        self.retries += retries
        m = self.by_model.setdefault(model, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
        m["calls"] += calls
        m["input_tokens"] += inp
        m["output_tokens"] += out
        m["cost_usd"] += cost

    def to_dict(self) -> dict:
        return {"calls": self.calls, "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cost_usd": round(self.cost_usd, 6), "errors": self.errors, "retries": self.retries,
                "by_model": self.by_model}

    @classmethod
    def from_dict(cls, d: dict) -> "Tally":
        t = cls()
        for k in ("calls", "input_tokens", "output_tokens", "errors", "retries"):
            setattr(t, k, int(d.get(k, 0)))
        t.cost_usd = float(d.get("cost_usd", 0.0))
        t.by_model = dict(d.get("by_model", {}))
        return t


class UsageMeter:
    """使用量の集計と上限判定。スレッドから呼ばれても安全なようにロックする。"""

    def __init__(self, settings: dict, store_dir: Optional[Path] = None, now=None):
        cfg = settings.get("llm", {}) if isinstance(settings, dict) else {}
        self.pricing = {**DEFAULT_PRICING, **(cfg.get("pricing") or {})}
        self.budget = {**DEFAULT_BUDGET, **(cfg.get("budget") or {})}
        self.path = Path(store_dir) / "usage.json" if store_dir else None
        self._now = now or _dt.datetime.now
        self._lock = threading.Lock()
        self.job = Tally()
        self.file = Tally()
        self.file_name = ""
        self.records: list[dict] = []   # 今回のジョブの呼び出し記録（内容は含まない）
        self._month_key, self.month = self._load_month()

    # ---------------- 料金 ----------------
    def price(self, model: str) -> dict:
        return self.pricing.get(model) or FALLBACK_PRICE

    def cost_usd(self, model: str, inp: int, out: int) -> float:
        p = self.price(model)
        return inp / 1_000_000 * float(p["input"]) + out / 1_000_000 * float(p["output"])

    def jpy(self, usd: float) -> float:
        return usd * float(self.budget.get("usd_jpy", 155.0))

    # ---------------- 期間 ----------------
    def start_job(self) -> None:
        with self._lock:
            self.job = Tally()
            self.records = []
            self._roll_month()

    def start_file(self, name: str) -> None:
        with self._lock:
            self.file = Tally()
            self.file_name = name

    # ---------------- 上限判定 ----------------
    def check(self, model: str, est_input: int, est_output: int) -> float:
        """呼び出し前の見積もり。上限を超える場合は BudgetExceeded。戻り値は見積額（円）。"""
        est = self.jpy(self.cost_usd(model, est_input, est_output))
        with self._lock:
            self._roll_month()
            for scope, cur, key in (("file", self.file, "per_file_jpy"), ("job", self.job, "per_job_jpy"),
                                    ("month", self.month, "monthly_jpy")):
                limit = float(self.budget.get(key) or 0)
                if limit > 0 and self.jpy(cur.cost_usd) + est > limit:
                    raise BudgetExceeded(scope, limit, self.jpy(cur.cost_usd) + est)
        return est

    # ---------------- 記録 ----------------
    def record(self, model: str, input_tokens: int, output_tokens: int, retries: int = 0, error: str = "") -> None:
        cost = self.cost_usd(model, input_tokens, output_tokens)
        rec = {"time": self._now().strftime("%Y-%m-%d %H:%M:%S"), "model": model, "input_tokens": input_tokens,
               "output_tokens": output_tokens, "cost_usd": round(cost, 6), "retries": retries,
               "error": error[:80]}  # エラーは種別名のみ（内容は含めない）
        with self._lock:
            self._roll_month()
            for t in (self.file, self.job, self.month):
                t.add(model, input_tokens, output_tokens, cost, errors=1 if error else 0, retries=retries)
            self.records.append(rec)
            self._save_month()

    # ---------------- 表示用 ----------------
    def summary(self) -> dict:
        return {"job_jpy": self.jpy(self.job.cost_usd), "month_jpy": self.jpy(self.month.cost_usd),
                "job": self.job.to_dict(), "month": self.month.to_dict(), "month_key": self._month_key,
                "monthly_limit_jpy": float(self.budget.get("monthly_jpy") or 0)}

    def export_month(self) -> dict:
        """外部の予算管理（AWS Budgets 等）と突き合わせるための当月集計。"""
        return {"month": self._month_key, **self.month.to_dict(), "cost_jpy": round(self.jpy(self.month.cost_usd), 2)}

    # ---------------- 永続化（当月の集計のみ） ----------------
    def _key(self) -> str:
        return self._now().strftime("%Y-%m")

    def _load_month(self):
        key = self._key()
        if self.path and self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if data.get("month") == key:
                    return key, Tally.from_dict(data.get("tally", {}))
            except (OSError, ValueError):
                pass
        return key, Tally()

    def _roll_month(self) -> None:
        if self._key() != self._month_key:
            self._month_key, self.month = self._key(), Tally()

    def _save_month(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            hist = {}
            if self.path.exists():
                try:
                    old = json.loads(self.path.read_text(encoding="utf-8"))
                    hist = old.get("history", {})
                    if old.get("month") and old.get("month") != self._month_key:
                        hist[old["month"]] = old.get("tally", {})
                except (OSError, ValueError):
                    pass
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"month": self._month_key, "tally": self.month.to_dict(), "history": hist},
                                      ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


def load_month_summary(settings: dict, store_dir: Path) -> dict:
    """設定画面用：今月の累計（ファイルから読むだけ）。"""
    return UsageMeter(settings, store_dir).summary()
