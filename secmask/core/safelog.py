"""機密情報をログに出力しないためのロギング設定（要件11）。

方針:
- アプリのコードは検出文字列・セル値をログに渡さない（件数・分類・ルールIDのみ）。
- 万一の混入に備え、ログ出力直前にメール・電話・IP・トークン風文字列などを伏字化するフィルタを掛ける。
- 例外トレースバックは引数値を含み得るため、例外メッセージ本文は出力しない。
- ログはローカルファイルのみ。外部送信・テレメトリは実装しない。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

_SCRUB = [
    re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+"),
    re.compile(r"\d{2,4}[-‐]\d{2,4}[-‐]\d{3,4}"),
    re.compile(r"(?:\d{1,3}\.){3}\d{1,3}"),
    re.compile(r"[A-Za-z0-9+/_\-]{24,}"),
    re.compile(r"https?://\S+"),
]


class ScrubFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        for rx in _SCRUB:
            msg = rx.sub("[REDACTED]", msg)
        record.msg, record.args = msg, ()
        if record.exc_info:
            # トレースバックの例外メッセージに値が含まれる可能性があるため型名のみ残す
            et = record.exc_info[0]
            record.msg += f" (例外: {et.__name__ if et else 'unknown'})"
            record.exc_info = None
            record.exc_text = None
        return True


def setup_logging(log_dir: Path | None = None, level: int = logging.INFO) -> None:
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    sh.addFilter(ScrubFilter())
    root.addHandler(sh)
    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
        from logging.handlers import RotatingFileHandler
        fh = RotatingFileHandler(log_dir / "secmask.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.addFilter(ScrubFilter())
        root.addHandler(fh)
