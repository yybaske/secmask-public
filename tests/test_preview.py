"""プレビュー（表示モデル）のテスト：形式ごとの構造と、選択状態の反映、PDF の実墨消しプレビュー。"""
import pytest

from secmask import preview as pv
from secmask.pipeline import MaskJob


@pytest.fixture()
def job(store, samples):
    j = MaskJob(store, "external", ocr=False)
    j.add_paths([str(samples)])
    j.scan()
    return j


def file_of(job, name):
    return next(f for f in job.files if f.display_name == name)


def all_text(doc, after=True):
    out = []
    for sec in doc.sections:
        for b in sec.blocks:
            pcs = list(b.pieces)
            for row in b.rows:
                for cell in row:
                    pcs += cell
            for p in pcs:
                if p.finding is not None and p.finding.selected and after:
                    out.append(p.finding.replacement)
                else:
                    out.append(p.text)
    return "".join(out)


def test_text_preview_lines(job):
    fj = file_of(job, "deploy-config.yaml")
    d = pv.build(job, fj)
    body = next(s for s in d.sections if s.title == "本文")
    assert body.blocks[0].kind == "code" and body.blocks[0].label == "1"
    assert "hanako.sato@kakuu-shoji.example" not in all_text(d)
    assert "hanako.sato@kakuu-shoji.example" in all_text(d, after=False)


def test_xlsx_preview_is_grid(job):
    d = pv.build(job, file_of(job, "顧客一覧_架空商事.xlsx"))
    sheets = [s for s in d.sections if s.title.startswith("シート「")]
    assert len(sheets) == 3  # 非表示・Very Hidden シートも表示
    tbl = sheets[0].blocks[0]
    assert tbl.kind == "table" and tbl.label.startswith("A,B,C")
    header = "".join(p.text for c in tbl.rows[0] for p in c)
    assert "顧客名" in header and "担当者" in header
    assert any("→" in s.title for s in sheets)  # シート名の置き換えも表示


def test_docx_preview_has_table_and_parts(job):
    d = pv.build(job, file_of(job, "基本設計書_架空商事.docx"))
    titles = [s.title for s in d.sections]
    assert "本文" in titles and "ヘッダー" in titles and "コメント" in titles
    body = next(s for s in d.sections if s.title == "本文")
    assert any(b.kind == "table" for b in body.blocks)


def test_pptx_preview_by_slide(job):
    d = pv.build(job, file_of(job, "提案資料_架空商事.pptx"))
    titles = [s.title for s in d.sections]
    assert "スライド 1" in titles and any("非表示" in t for t in titles) and any("ノート" in t for t in titles)


def test_csv_preview_table(job):
    d = pv.build(job, file_of(job, "社員一覧_cp932.csv"))
    tbl = next(b for s in d.sections for b in s.blocks if b.kind == "table")
    assert len(tbl.rows) == 4 and tbl.header


def test_selection_reflected(job):
    fj = file_of(job, "打合せメモ_架空商事.txt")
    f = next(x for x in fj.findings if x.category == "EMAIL")
    n1 = pv.change_count(pv.build(job, fj))
    job.set_selected([f.id], False)
    d = pv.build(job, fj)
    assert pv.change_count(d) < n1 and f.text in all_text(d)


def test_pdf_preview_really_redacts(job):
    import pymupdf
    fj = file_of(job, "議事録_架空商事.pdf")
    d = pv.build(job, fj)
    assert d.pdf_pages == 1
    before, after, failed = pv.pdf_page_images(job, fj, 0)
    assert before != after and failed == 0
    # 元データは変更されない
    doc = pymupdf.open(stream=fj.doc_state.data, filetype="pdf")
    assert "Pdf#Pass2026" in doc[0].get_text()


def test_preview_matches_saved_output(job, tmp_path):
    """プレビューの「変更後」と、実際に保存したファイルの内容が一致すること。"""
    fj = file_of(job, "接続設定.json")
    expected = all_text(pv.build(job, fj))
    job.apply(str(tmp_path / "o"))
    saved = open(fj.output_path, encoding="utf-8").read()
    for line in saved.splitlines():
        assert line.strip() in expected
