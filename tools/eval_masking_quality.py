"""マスキング品質の評価（架空データ・正解付き）。

使い方:
    python tools/eval_masking_quality.py [出力フォルダ]

evaluation/corpus.py の同じ内容を TXT / DOCX / XLSX / PPTX / PDF の 5 形式で作り、
SecMask で 検出 → マスキング → 再検証 を行って、形式ごとに次を集計する。

  - 検出率（recall）       : マスキングされるべき値のうち、出力から消えた割合
  - 誤検出率（false pos.） : マスキングされてはいけない値のうち、出力から消えてしまった割合
  - 残存                   : 出力に残ったマスキング対象の値（0 件であるべき）
  - 出力の健全性           : 出力ファイルを各形式のライブラリで開けるか
  - 状態                   : SecMask の判定（自動検証完了 / 要確認 / 処理失敗）

結果は <出力フォルダ>/evaluation.json と evaluation.md に保存する（値そのものは架空データのみ）。
外部への通信は行わない（AI は使わない設定で実行する）。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SECMASK_DISABLE_NLP", "1")

from evaluation.corpus import LINES, NEGATIVES, POSITIVES  # noqa: E402


# ------------------------------------------------------------------ 評価用文書の作成
def make_docs(d: Path) -> dict[str, Path]:
    d.mkdir(parents=True, exist_ok=True)
    out = {}
    p = d / "評価用_設計書.txt"
    p.write_text("\n".join(LINES) + "\n", encoding="utf-8")
    out["txt"] = p

    import docx
    doc = docx.Document()
    doc.add_heading(LINES[0], 1)
    for line in LINES[1:8]:
        doc.add_paragraph(line)
    t = doc.add_table(rows=1, cols=1)
    t.rows[0].cells[0].text = "設定内容"          # 見出し行（実際の設計書と同じ形）
    for line in LINES[8:]:
        t.add_row().cells[0].text = line
    p = d / "評価用_設計書.docx"
    doc.save(p)
    out["docx"] = p

    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "設計"
    ws.append(["No", "内容"])
    for i, line in enumerate(LINES, 1):
        ws.append([i, line])
    p = d / "評価用_設計書.xlsx"
    wb.save(p)
    out["xlsx"] = p

    from pptx import Presentation
    from pptx.util import Inches, Pt
    prs = Presentation()
    for chunk in (LINES[:5], LINES[5:10], LINES[10:]):
        s = prs.slides.add_slide(prs.slide_layouts[6])
        tb = s.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(9), Inches(6)).text_frame
        tb.word_wrap = True
        for j, line in enumerate(chunk):
            para = tb.paragraphs[0] if j == 0 else tb.add_paragraph()
            para.text = line
            para.font.size = Pt(14)
    p = d / "評価用_設計書.pptx"
    prs.save(p)
    out["pptx"] = p

    import pymupdf
    pdf = pymupdf.open()
    page = pdf.new_page()
    y = 60
    for line in LINES:
        page.insert_text((30, y), line, fontname="japan", fontsize=7)  # A4 幅に収まる大きさ
        y += 18
    p = d / "評価用_設計書.pdf"
    pdf.save(p)
    out["pdf"] = p
    return out


# ------------------------------------------------------------------ 出力の読み取り
def text_of(path: Path, fmt: str) -> tuple[str, bool]:
    """出力ファイルの全文と、各形式のライブラリで正常に開けたか。"""
    try:
        if fmt == "txt":
            return path.read_text(encoding="utf-8"), True
        if fmt == "pdf":
            import pymupdf
            with pymupdf.open(path) as doc:
                return "\n".join(pg.get_text() for pg in doc), True
        ok = True
        if fmt == "docx":
            import docx
            docx.Document(path)
        elif fmt == "xlsx":
            import openpyxl
            openpyxl.load_workbook(path)
        elif fmt == "pptx":
            from pptx import Presentation
            Presentation(path)
        import re
        parts = []
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.endswith(".xml"):
                    parts.append(re.sub(r"<[^>]+>", "", z.read(n).decode("utf-8", "replace")))
        return "\n".join(parts), ok
    except Exception as e:  # noqa: BLE001 — 開けないこと自体が評価結果
        return f"<open error: {type(e).__name__}>", False


def norm(s: str) -> str:
    return "".join(s.split())


# ------------------------------------------------------------------ 評価
def evaluate(work: Path) -> dict:
    from secmask.core.config import ConfigStore
    from secmask.pipeline import MaskJob

    docs = make_docs(work / "input")
    store = ConfigStore(work / "cfg")
    results = {}
    for fmt, src in docs.items():
        job = MaskJob(store, "external", ocr=False)
        job.add_paths([str(src)])
        job.scan()
        job.apply(str(work / "out"))
        job.verify()
        fj = job.files[0]
        text, opened = text_of(Path(fj.output_path), fmt) if fj.output_path else ("", False)
        flat = norm(text)
        remaining = [v for v, _ in POSITIVES if norm(v) in flat]
        lost_neg = [v for v in NEGATIVES if norm(v) not in flat]
        results[fmt] = {
            "status": fj.status.value,
            "opened": opened,
            "positives": len(POSITIVES),
            "masked": len(POSITIVES) - len(remaining),
            "recall": round((len(POSITIVES) - len(remaining)) / len(POSITIVES), 3),
            "residual": remaining,
            "negatives": len(NEGATIVES),
            "false_positive": lost_neg,
            "false_positive_rate": round(len(lost_neg) / len(NEGATIVES), 3),
            "issues": [i.message for i in fj.issues if i.level in ("要確認", "エラー")][:10],
            # 再検証で「残存の可能性」として挙がった候補（架空データのみ）
            "verify_candidates": [f"{getattr(f, 'text', '')}（{getattr(f, 'note', '')}）" for f in (fj.residual or [])][:10],
        }
    total_pos = sum(r["positives"] for r in results.values())
    total_masked = sum(r["masked"] for r in results.values())
    total_neg = sum(r["negatives"] for r in results.values())
    total_fp = sum(len(r["false_positive"]) for r in results.values())
    return {"formats": results,
            "summary": {"recall": round(total_masked / total_pos, 3),
                        "false_positive_rate": round(total_fp / total_neg, 3),
                        "residual_total": total_pos - total_masked,
                        "all_opened": all(r["opened"] for r in results.values())}}


def to_markdown(res: dict) -> str:
    rows = ["| 形式 | 状態 | 開けるか | 検出率 | 残存 | 誤検出率 | 誤ってマスクした語 |", "|---|---|---|---|---|---|---|"]
    for fmt, r in res["formats"].items():
        rows.append(f"| {fmt} | {r['status']} | {'○' if r['opened'] else '×'} | {r['recall']:.1%} | "
                    f"{', '.join(r['residual']) or 'なし'} | {r['false_positive_rate']:.1%} | {', '.join(r['false_positive']) or 'なし'} |")
    s = res["summary"]
    rows += ["", f"全体: 検出率 {s['recall']:.1%} ／ 誤検出率 {s['false_positive_rate']:.1%} ／ 残存 {s['residual_total']} 件 ／ "
             f"出力の健全性 {'すべて正常' if s['all_opened'] else '開けないファイルあり'}"]
    return "\n".join(rows) + "\n"


def main(argv: list[str]) -> int:
    out = Path(argv[0]) if argv else Path(tempfile.mkdtemp(prefix="secmask_eval_"))
    res = evaluate(out)
    (out / "evaluation.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    md = to_markdown(res)
    (out / "evaluation.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"結果: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
