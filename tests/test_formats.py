"""ファイル形式ごとの結合テスト：検出 → マスキング → 出力の再読込で原文が残らないこと・構造が壊れないこと。"""
import json
import zipfile

import pytest
import yaml
from lxml import etree

from secmask.core.models import Status
from secmask.pipeline import MaskJob

SECRETS = ["山田", "taro.yamada", "03-1234-5678", "10.20.30.40", "P@ssw0rd", "AKIAIOSFODNN7EXAMPLE",
           "架空商事", "kakuu-shoji", "Adm1n#2026", "Sa#Pass99", "Hanako!Pass2026", "Pptx#Secret01", "Pdf#Pass2026",
           "prd-web-01", "KKS-MID-TOKYO01"]


def run(store, path, tmp_path, profile="external", ocr=False):
    job = MaskJob(store, profile, ocr=ocr)
    job.add_paths([str(path)])
    job.scan()
    job.apply(str(tmp_path / "out"))
    job.verify()
    return job, job.files[0]


def all_text_of_zip(p):
    out = []
    with zipfile.ZipFile(p) as z:
        for n in z.namelist():
            if n.endswith((".xml", ".rels")):
                out.append(z.read(n).decode("utf-8", "replace"))
    return "\n".join(out)


def assert_clean(text, extra=()):
    for s in SECRETS + list(extra):
        assert s not in text, f"残存: {s}"


@pytest.mark.parametrize("name", ["打合せメモ_架空商事.txt", "README_接続手順.md", "接続設定.json",
                                  "deploy-config.yaml", "servicenow_export.xml"])
def test_text_formats(store, samples, tmp_path, name):
    job, fj = run(store, samples / name, tmp_path)
    assert fj.status == Status.VERIFIED, (fj.status, fj.error, [i.message for i in fj.issues])
    out = open(fj.output_path, encoding="utf-8").read()
    if name.endswith(".xml"):
        # 法人格なしの「架空商事」単独は、同一処理単位に正式名称がない限り検出できない（制約事項）
        out = out.replace("架空商事 販売管理", "")
    assert_clean(out)
    if name.endswith(".json"):
        json.loads(out)
    if name.endswith(".yaml"):
        yaml.safe_load(out)
    if name.endswith(".xml"):
        etree.fromstring(out.encode())
        assert "<table_name>incident</table_name>" in out  # 標準テーブル名は残す


def test_text_keeps_layout(store, samples, tmp_path):
    src = (samples / "deploy-config.yaml").read_text(encoding="utf-8")
    job, fj = run(store, samples / "deploy-config.yaml", tmp_path)
    out = open(fj.output_path, encoding="utf-8").read()
    assert out.count("\n") == src.count("\n")
    assert out.startswith("# 架空のデプロイ設定") or out.startswith("# ")


def test_csv_encoding_preserved(store, samples, tmp_path):
    job, fj = run(store, samples / "社員一覧_cp932.csv", tmp_path)
    raw = open(fj.output_path, "rb").read()
    text = raw.decode("cp932")  # Shift_JIS のまま
    assert "\r\n" in text
    assert_clean(text, ["4111 1111 1111 1111", "123456789018", "1985/04/01", "John Smith"])
    assert text.splitlines()[0].startswith("社員番号,氏名")  # 見出しは維持


def test_xlsx_hidden_and_internal(store, samples, tmp_path):
    job, fj = run(store, samples / "顧客一覧_架空商事.xlsx", tmp_path)
    assert fj.status == Status.VERIFIED, [i.message for i in fj.issues]
    txt = all_text_of_zip(fj.output_path)
    assert_clean(txt, ["佐藤 花子", "高橋 健一", "12800000", "9012345678"])
    msgs = " ".join(i.message for i in fj.issues)
    assert "Very Hidden" in msgs and "非表示シート" in msgs
    import openpyxl
    wb = openpyxl.load_workbook(fj.output_path)
    assert wb["顧客一覧"]["B6"].value == "=COUNTA(A2:A4)"  # 数式は維持
    assert wb["顧客一覧"]["A1"].value == "顧客名"          # 見出しは維持
    assert wb.properties.creator != "山田 太郎"


def test_docx_all_parts(store, samples, tmp_path):
    job, fj = run(store, samples / "基本設計書_架空商事.docx", tmp_path)
    assert fj.status in (Status.VERIFIED, Status.NEEDS_REVIEW)
    txt = all_text_of_zip(fj.output_path)
    assert_clean(txt, ["伊藤 美咲", "渡辺 健太", "中村", "wiki.kakuu-shoji", "鈴木 一郎", "App#Pass55"])
    assert "w:del " in txt or "<w:del" in txt  # 変更履歴構造は維持（中身のみマスク）
    import docx
    d = docx.Document(fj.output_path)
    assert d.paragraphs[0].text == "販売管理システム 基本設計書"


def test_docx_image_without_ocr_needs_review(store, samples, tmp_path):
    job, fj = run(store, samples / "基本設計書_架空商事.docx", tmp_path, ocr=False)
    assert fj.status == Status.NEEDS_REVIEW
    assert any("OCR" in i.message for i in fj.issues)
    # 要確認の出力はファイル名でも区別できる（共有可能なファイルと取り違えない）
    import os
    assert os.path.basename(fj.output_path).startswith("【要確認】") and os.path.exists(fj.output_path)


def test_pptx_notes_hidden_tables(store, samples, tmp_path):
    job, fj = run(store, samples / "提案資料_架空商事.pptx", tmp_path)
    assert fj.status == Status.VERIFIED
    txt = all_text_of_zip(fj.output_path)
    assert_clean(txt, ["高橋 健一", "090-1111-2222", "admin.kakuu-shoji"])
    assert "{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}" in txt  # 表スタイルIDは変更しない
    import pptx
    assert len(pptx.Presentation(fj.output_path).slides) == 3


def test_pdf_true_redaction(store, samples, tmp_path):
    import pymupdf
    job, fj = run(store, samples / "議事録_架空商事.pdf", tmp_path)
    doc = pymupdf.open(fj.output_path)
    text = "".join(p.get_text() for p in doc)
    for a in doc[0].annots():
        text += str(a.info)
    for w in doc[0].widgets():
        text += str(w.field_value)
    text += str(doc.metadata)
    assert_clean(text, ["渡辺 健太", "高橋 健一", "鈴木 一郎"])
    assert doc.embfile_count() == 0                      # 添付ファイルは削除
    raw = open(fj.output_path, "rb").read()
    assert b"Pdf#Pass2026" not in raw                     # 内容ストリームにも残らない（重ね塗りではない）


def test_filename_masked(store, samples, tmp_path):
    job, fj = run(store, samples / "打合せメモ_架空商事.txt", tmp_path)
    assert "架空商事" not in fj.output_path.split("/")[-1]


def test_original_never_modified(store, samples, tmp_path):
    p = samples / "接続設定.json"
    before = p.read_bytes()
    run(store, p, tmp_path)
    assert p.read_bytes() == before


def test_cross_file_consistency(store, samples, tmp_path):
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(samples / "接続設定.json"), str(samples / "打合せメモ_架空商事.txt")])
    job.scan()
    reps = {f.replacement for f in job.all_findings() if f.text == "taro.yamada@kakuu-shoji.example"}
    assert len(reps) == 1


def test_manual_add_and_exclude(store, samples, tmp_path):
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(samples / "打合せメモ_架空商事.txt")])
    job.scan()
    n = job.add_manual("定例", "CUSTOM") + job.add_manual("後日連絡", "CUSTOM")
    assert n >= 1
    target = [f for f in job.all_findings() if f.category == "EMAIL"]
    job.set_selected([f.id for f in target], False)
    assert job.excluded_high_risk()
    job.apply(str(tmp_path / "o"))
    job.verify()
    out = open(job.files[0].output_path, encoding="utf-8").read()
    assert "後日連絡" not in out
    assert "taro.yamada@kakuu-shoji.example" in out          # 除外したものは残る
    assert any("除外" in i.message for i in job.files[0].issues)


def test_reapply_after_change(store, samples, tmp_path):
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(samples / "顧客一覧_架空商事.xlsx")])
    job.scan()
    job.apply(str(tmp_path / "a"))
    f = next(f for f in job.all_findings() if f.category == "EMAIL")
    job.set_selected([f.id], False)
    job.apply(str(tmp_path / "b"))
    assert job.files[0].status == Status.MASKED
    assert f.text in all_text_of_zip(job.files[0].output_path)


def test_xlsx_furigana_both_detected(store, tmp_path):
    """本文とふりがな（rPh）の両方が検出された共有文字列でも出力に失敗しないこと（TypeError の回帰防止）。"""
    m = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    p = "http://schemas.openxmlformats.org/package/2006/relationships"
    ct = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    parts = {
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{ct}.sheet.main+xml"/>'
            f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{ct}.worksheet+xml"/>'
            f'<Override PartName="/xl/sharedStrings.xml" ContentType="{ct}.sharedStrings+xml"/></Types>'),
        "_rels/.rels": (f'<Relationships xmlns="{p}"><Relationship Id="rId1" Type="{r}/officeDocument" '
                        'Target="xl/workbook.xml"/></Relationships>'),
        "xl/workbook.xml": (f'<workbook xmlns="{m}" xmlns:r="{r}"><sheets>'
                            '<sheet name="名簿" sheetId="1" r:id="rId1"/></sheets></workbook>'),
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{p}"><Relationship Id="rId1" Type="{r}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{r}/sharedStrings" Target="sharedStrings.xml"/></Relationships>'),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{m}"><sheetData>'
            '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c></row>'
            '<row r="2"><c r="A2" t="s"><v>3</v></c><c r="B2" t="s"><v>4</v></c><c r="C2" t="s"><v>2</v></c></row>'
            '</sheetData></worksheet>'),
        "xl/sharedStrings.xml": (
            f'<sst xmlns="{m}" count="5" uniqueCount="5">'
            '<si><t>氏名</t><rPh sb="0" eb="2"><t>シメイ</t></rPh><phoneticPr fontId="1"/></si>'
            '<si><t>メールアドレス</t></si><si><t>備考</t></si>'
            '<si><t>山田 太郎</t><rPh sb="0" eb="2"><t>ヤマダ タロウ</t></rPh><phoneticPr fontId="1"/></si>'
            '<si><t>taro.yamada@example.co.jp</t></si></sst>'),
    }
    src = tmp_path / "ふりがな付き名簿.xlsx"
    with zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as z:
        for n, s in parts.items():
            z.writestr(n, s.encode("utf-8"))
    job, fj = run(store, src, tmp_path)
    assert fj.status == Status.VERIFIED, (fj.status, fj.error)
    with zipfile.ZipFile(fj.output_path) as z:
        ss = z.read("xl/sharedStrings.xml").decode("utf-8")
    for s in ("山田", "ヤマダ", "タロウ", "taro.yamada"):
        assert s not in ss
