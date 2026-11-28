"""docs の Markdown を、ダブルクリックで開ける HTML に変換する（配布物用・通信なし）。

使い方: python tools/make_manual_html.py <出力フォルダ>
"""
import sys
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
PAGES = [("はじめての方へ.html", "00_はじめての方へ_操作ガイド.md"), ("操作マニュアル.html", "10_操作マニュアル.md"), ("インストール手順書.html", "09_インストール手順書.md"),
         ("制約事項・残存リスク.html", "12_制約事項・残存リスク一覧.md")]
CSS = """body{font-family:'BIZ UDPGothic','Yu Gothic UI','Meiryo',sans-serif;max-width:920px;margin:32px auto;padding:0 20px;
line-height:1.8;color:#0f172a;font-size:16px}h1{border-bottom:3px solid #2563eb;padding-bottom:6px}h2{margin-top:2em;
border-left:6px solid #2563eb;padding-left:10px}table{border-collapse:collapse;margin:1em 0}th,td{border:1px solid #cbd5e1;
padding:6px 10px;vertical-align:top}th{background:#eef4ff}code{background:#f1f5f9;padding:1px 4px;border-radius:4px}
pre{background:#f1f5f9;padding:12px;overflow:auto}img{max-width:100%;border:1px solid #e2e8f0;border-radius:8px}
nav{background:#f7f9fc;border:1px solid #e2e8f0;border-radius:8px;padding:8px 14px}nav a{margin-right:16px}"""


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    nav = "<nav>" + "".join(f'<a href="{h}">{h[:-5]}</a>' for h, _ in PAGES) + "</nav>"
    for html_name, md_name in PAGES:
        src = ROOT / "docs" / md_name
        if not src.exists():
            continue
        body = markdown.markdown(src.read_text(encoding="utf-8"), extensions=["tables", "fenced_code", "toc"])
        title = html_name[:-5]
        (out / html_name).write_text(
            f'<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><title>SecMask {title}</title>'
            f'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src \'self\'; style-src \'unsafe-inline\'">'
            f"<style>{CSS}</style></head><body>{nav}{body}</body></html>", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "SecMask" / "docs")
