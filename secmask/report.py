"""処理結果レポート（HTML / CSV / JSON）と、暗号化された対応表の出力。

レポート自体が機密情報の漏えい経路にならないよう、既定では検出原文を表示せず
先頭1文字以外を伏字にした「伏字プレビュー」のみを記載する。
"""
from __future__ import annotations

import base64
import csv
import datetime as dt
import html
import io
import json
import os
from pathlib import Path

from . import __version__
from .core.categories import get_category
from .core.models import Status
from .verify import DISCLAIMER

STATUS_ICON = {
    "未処理": "○", "検出済み": "●", "要確認": "⚠", "マスキング済み": "■", "自動検証完了": "✔", "処理失敗": "✖", "除外": "－",
}


def preview(text: str) -> str:
    t = text.replace("\n", " ")
    if len(t) <= 1:
        return "＊"
    return t[0] + "＊" * min(len(t) - 1, 12) + (f"（{len(t)}文字）" if len(t) > 13 else "")


def finding_rows(job, include_original: bool = False) -> list[dict]:
    rows = []
    for fj in job.files:
        for f in fj.findings:
            rows.append({
                "ファイル名": fj.display_name,
                "検出位置": f.location.display() if f.location else "",
                "分類": get_category(f.category).name,
                "検出された情報": f.text if include_original else preview(f.text),
                "検出方式": f.detect_method.value,
                "確信度": f"{f.confidence:.2f}",
                "リスクレベル": f.risk.value,
                "リスクの根拠": f.risk_reason,
                "マスキング方式": f.method.value if f.selected else "（対象外）",
                "変換後の文字列": f.replacement if f.selected else "（変換しない）",
                "処理ステータス": f.status.value,
                "備考": f.note,
            })
    return rows


def residual_rows(job) -> list[dict]:
    rows = []
    for fj in job.files:
        for f in fj.residual:
            rows.append({"ファイル名": fj.display_name, "検出位置": f.location.display() if f.location else "",
                         "分類": get_category(f.category).name, "内容（伏字）": preview(f.text), "理由": f.note})
    return rows


def write_csv(job, path: str, include_original: bool = False) -> None:
    rows = finding_rows(job, include_original)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        fields = list(rows[0].keys()) if rows else ["ファイル名"]
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def write_json(job, path: str, include_original: bool = False) -> None:
    data = {
        "tool": f"SecMask {__version__}",
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "profile": job.profile.name,
        "summary": job.summary(),
        "files": [{"file": f.display_name, "status": f.status.value, "output": os.path.basename(f.output_path),
                   "risk": f.risk.value if f.risk else "", "risk_reasons": f.risk_reasons,
                   "ai_assessment": f.ai_assessment, "ai_status": f.ai_status, "ai_detail": f.ai_detail,
                   "ai_usage": f.ai_usage,
                   "error": f.error, "issues": [i.__dict__ for i in f.issues]} for f in job.files],
        "ai_usage": job.ai_usage_summary() if hasattr(job, "ai_usage_summary") else None,
        "skipped": [i.__dict__ for i in job.skipped],
        "findings": finding_rows(job, include_original),
        "residual": residual_rows(job),
        "disclaimer": DISCLAIMER,
    }
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def write_html(job, path: str, include_original: bool = False) -> None:
    s = job.summary()
    e = html.escape

    def table(rows, caption):
        if not rows:
            return f"<p>{e(caption)}：該当なし</p>"
        head = "".join(f"<th scope='col'>{e(k)}</th>" for k in rows[0])
        body = ""
        for r in rows:
            cells = []
            for k, v in r.items():
                v = str(v)
                if k in ("処理ステータス", "ステータス"):
                    v = f"{STATUS_ICON.get(v, '')} {v}"
                cells.append(f"<td>{e(v)}</td>")
            body += "<tr>" + "".join(cells) + "</tr>"
        return f"<table><caption>{e(caption)}</caption><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"

    file_rows = [{"ファイル名": f.display_name, "ステータス": f.status.value,
                  "ファイルのリスク": (f.risk.value if f.risk else "-"),
                  "リスクの根拠": " ／ ".join(f.risk_reasons) + (
                      " ／ AI評価: " + f.ai_assessment["level"] + "（" + "、".join(f.ai_assessment.get("reasons", [])) + "）"
                      if f.ai_assessment else ""),
                  "検出件数": len(f.findings), "マスキング件数": sum(1 for x in f.findings if x.status == Status.MASKED),
                  "残存候補": len(f.residual), "出力ファイル": os.path.basename(f.output_path) or "（出力なし）",
                  "AI検査": (f"{f.ai_status}（{f.ai_detail}）" if f.ai_status else "-"),
                  "エラー": f.error} for f in job.files]
    issue_rows = [{"ファイル名": i.file, "区分": i.level, "内容": i.message}
                  for f in job.files for i in f.issues] + \
                 [{"ファイル名": i.file, "区分": i.level, "内容": i.message} for i in job.skipped + job.job_issues]
    cards = [("処理対象ファイル数", s["files"]), ("マスキング件数", s["masked"]), ("処理失敗ファイル", s["failed_files"]),
             ("要確認ファイル", s["review_files"]), ("自動検証完了ファイル", s["verified_files"]),
             ("残存候補", s["residual"]), ("未検査要素（要確認）", s["unverified_issues"]), ("除外した検出", s["excluded"])]
    card_html = "".join(f"<div class='card'><div class='num'>{v}</div><div>{e(k)}</div></div>" for k, v in cards)
    note = "検出原文を含みます。取り扱いに注意してください。" if include_original else "検出された情報は伏字で表示しています。"
    doc = f"""<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>マスキング処理結果レポート</title>
<style>
body{{font-family:"Yu Gothic UI","Meiryo",sans-serif;color:#1a1a1a;background:#fff;margin:24px;line-height:1.6}}
h1{{font-size:1.5rem}} h2{{font-size:1.2rem;border-left:4px solid #1f5fbf;padding-left:8px;margin-top:2rem}}
.cards{{display:flex;flex-wrap:wrap;gap:12px}} .card{{border:1px solid #c8ced6;border-radius:8px;padding:12px 16px;min-width:150px}}
.num{{font-size:1.6rem;font-weight:bold}} table{{border-collapse:collapse;width:100%;font-size:.9rem;margin-top:8px}}
caption{{text-align:left;font-weight:bold;padding:4px 0}} th,td{{border:1px solid #c8ced6;padding:4px 6px;text-align:left;vertical-align:top}}
th{{background:#eef2f7}} .warn{{border:2px solid #b35900;background:#fff7ed;padding:12px;border-radius:6px}}
</style></head><body>
<h1>マスキング処理結果レポート</h1>
<p>作成日時：{e(dt.datetime.now().strftime('%Y-%m-%d %H:%M'))} ／ プロファイル：{e(job.profile.name)} ／ SecMask {e(__version__)}</p>
<p class="warn" role="note"><strong>⚠ 注意：</strong>{e(DISCLAIMER)}</p>
<h2>集計</h2><div class="cards">{card_html}</div>
<h2>ファイル別結果</h2>{table(file_rows, "ファイル別の処理結果")}
<h2>残存情報の検出結果（再検査）</h2>{table(residual_rows(job), "再検査で残存が疑われる候補")}
<h2>要確認事項・警告</h2>{table(issue_rows, "未検査要素・警告・情報")}
<h2>検出結果一覧</h2><p>{e(note)}</p>{table(finding_rows(job, include_original), "検出結果")}
</body></html>"""
    Path(path).write_text(doc, encoding="utf-8")


# ---------------------------------------------------------------- 対応表（暗号化）
def export_mapping_encrypted(job, path: str, password: str) -> None:
    """マスキング前後の対応表を暗号化保存する（要件7: 必要な場合に限り暗号化して保存）。

    方式: scrypt(N=2^15,r=8,p=1) で鍵導出 → AES-128-CBC + HMAC-SHA256（Fernet）。
    """
    if len(password) < 12:
        raise ValueError("パスワードは12文字以上を指定してください")
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    salt = os.urandom(16)
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode("utf-8"))
    entries = []
    seen = set()
    for fj in job.files:
        for f in fj.findings:
            if f.selected and (f.text, f.replacement) not in seen:
                seen.add((f.text, f.replacement))
                entries.append({"category": get_category(f.category).name, "original": f.text,
                                "replacement": f.replacement, "file": fj.display_name})
    token = Fernet(base64.urlsafe_b64encode(key)).encrypt(json.dumps(entries, ensure_ascii=False).encode("utf-8"))
    blob = {"format": "secmask-mapping", "version": 1, "kdf": "scrypt", "n": 2 ** 15, "r": 8, "p": 1,
            "salt": base64.b64encode(salt).decode(), "token": token.decode()}
    Path(path).write_text(json.dumps(blob), encoding="utf-8")


def decrypt_mapping(path: str, password: str) -> list[dict]:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    blob = json.loads(Path(path).read_text(encoding="utf-8"))
    key = Scrypt(salt=base64.b64decode(blob["salt"]), length=32, n=blob["n"], r=blob["r"], p=blob["p"]).derive(
        password.encode("utf-8"))
    return json.loads(Fernet(base64.urlsafe_b64encode(key)).decrypt(blob["token"].encode()))
