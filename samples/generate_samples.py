"""架空の機密情報を含むサンプルファイルを生成する。

ここに含まれる氏名・企業名・住所・番号・キー等はすべて架空のものです。
ドメインは予約TLD「.example」、IPはプライベートアドレス、カード番号はテスト番号、
AWSキーは公式ドキュメントの例示値、個人番号はチェックデジットのみ正しい架空値を使用しています。

使い方:  python samples/generate_samples.py [出力フォルダ]
"""
from __future__ import annotations

import io
import json
import os
import sys
import zipfile
from pathlib import Path

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "input")

PEM = """-----BEGIN RSA PRIVATE KEY-----
MIIEowIBAAKCAQEAu1SU1LfVLPHCozMxH2Mo4lgOEePzNm0tRgeLezV6ffAt0gun
VTLw7onLRnrq0/IzW7yWR7QkrmBL7jTKEn5u+qKhbwKfBstIs+bMY2Zkp18gnTxK
-----END RSA PRIVATE KEY-----"""


def find_font():
    cands = [r"C:\Windows\Fonts\meiryo.ttc", r"C:\Windows\Fonts\msgothic.ttc",
             "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
             "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc"]
    return next((c for c in cands if os.path.exists(c)), None)


def make_image(lines, size=(900, 260)) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    fp = find_font()
    font = ImageFont.truetype(fp, 30) if fp else ImageFont.load_default()
    y = 20
    for ln in lines:
        d.text((20, y), ln, fill="black", font=font)
        y += 50
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


SCREENSHOT = None


def gen_txt():
    (OUT / "打合せメモ_架空商事.txt").write_text(f"""打合せメモ（2026年11月10日）
出席者：架空商事株式会社 情報システム部 山田 太郎様、佐藤花子様、当社 鈴木一郎
連絡先：taro.yamada@kakuu-shoji.example / 03-1234-5678 / 携帯 090-1111-2222
住所：〒100-0001 東京都千代田区千代田9-9-9 架空ビル12F
対象サーバー：prd-web-01（10.20.30.40）、DBサーバー db-sv02.kakuu-shoji.example
管理画面：https://admin.kakuu-shoji.example/login?user=taro
初期パスワード：P@ssw0rd!2026
APIキー: AKIAIOSFODNN7EXAMPLE
Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0YXJvIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1gFWFOEjXk
見積金額：￥12,800,000（税抜）
共有フォルダ：\\\\fs01\\営業部\\架空商事\\見積
備考：佐藤様には後日連絡。案件番号 KKS-2026-0042
""", encoding="utf-8")


def gen_md():
    (OUT / "README_接続手順.md").write_text(f"""# 接続手順（架空システム）

- 担当者: 田中 次郎（tanaka.jiro@kakuu-shoji.example）
- 接続先: `jdbc:postgresql://db-sv02.kakuu-shoji.example:5432/sales?user=app&password=Secr3t!`
- 踏み台: `ssh ops@192.168.10.5`
- ServiceNow: https://kakuu-dev.service-now.com/nav_to.do?uri=incident.do?sys_id=0123456789abcdef0123456789abcdef
- スコープ: x_kks_asset_mgmt / 標準テーブル incident・cmdb_ci は対象外

```
{PEM}
```
""", encoding="utf-8")


def gen_json():
    data = {
        "environment": "production",
        "tenant_id": "3f2b8c1e-9d4a-4b7e-8f61-2a5c9e0d7b13",
        "database": {"host": "db-sv02.kakuu-shoji.example", "user": "sales_app", "password": "Db#Pass-7788"},
        "oauth": {"client_id": "kks-portal", "client_secret": "q8Zr2Lm4Vx9Tb7Ny1Kc5Hd3Fp6Gs0Ja",
                  "refresh_token": "rt_4f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c"},
        "contact": {"name": "山田 太郎", "email": "taro.yamada@kakuu-shoji.example", "tel": "03-1234-5678"},
        "mac": "00:1A:2B:3C:4D:5E",
        "log_path": "C:\\Users\\yamada\\AppData\\Local\\KKS\\app.log",
    }
    (OUT / "接続設定.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def gen_yaml():
    (OUT / "deploy-config.yaml").write_text("""# 架空のデプロイ設定
app:
  name: kks-order-system
  owner: 佐藤 花子
  admin_email: hanako.sato@kakuu-shoji.example
servers:
  - hostname: prd-app-03
    ip: 10.20.30.41
  - hostname: prd-app-04
    ip: fd12:3456:789a::10
mid_server: KKS-MID-TOKYO01
api_key: sk-proj-AbCdEf1234567890GhIjKlMnOpQrStUv
slack_token: xoxb-123456789012-abcdefghijklmnop
""", encoding="utf-8")


def gen_xml():
    (OUT / "servicenow_export.xml").write_text("""<?xml version="1.0" encoding="UTF-8"?>
<unload unload_date="2026-11-01 10:00:00">
  <incident action="INSERT_OR_UPDATE">
    <number>INC0012345</number>
    <sys_id>9f8e7d6c5b4a39281706f5e4d3c2b1a0</sys_id>
    <caller_id display_value="山田 太郎">taro.yamada</caller_id>
    <short_description>架空商事 販売管理システムにログインできない</short_description>
    <description>ユーザー taro.yamada@kakuu-shoji.example から連絡。端末IP 10.20.30.99、MID Server名: KKS-MID-TOKYO01</description>
    <sys_domain>kakuu_shoji_domain</sys_domain>
    <sys_scope>x_kks_asset_mgmt</sys_scope>
    <table_name>incident</table_name>
  </incident>
</unload>
""", encoding="utf-8")


def gen_csv():
    rows = [
        "社員番号,氏名,フリガナ,部署,メールアドレス,電話番号,生年月日,個人番号,口座番号,カード番号",
        "EMP-10021,山田 太郎,ヤマダ タロウ,情報システム部,taro.yamada@kakuu-shoji.example,03-1234-5678,1985/04/01,123456789018,1234567,4111 1111 1111 1111",
        "EMP-10022,佐藤 花子,サトウ ハナコ,経営企画室,hanako.sato@kakuu-shoji.example,090-1111-2222,1990/12/24,,7654321,",
        "EMP-10023,John Smith,ジョン スミス,海外営業課,john.smith@kakuu-shoji.example,+81-3-9876-5432,1979/07/07,,,",
    ]
    # Shift_JIS(cp932) で保存（文字コード維持の確認用）
    (OUT / "社員一覧_cp932.csv").write_bytes(("\r\n".join(rows) + "\r\n").encode("cp932"))


def gen_xlsx():
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.workbook.defined_name import DefinedName
    wb = Workbook()
    ws = wb.active
    ws.title = "顧客一覧"
    ws.append(["顧客名", "担当者", "メールアドレス", "電話番号", "契約金額", "IPアドレス", "備考"])
    ws.append(["架空商事株式会社", "山田 太郎", "taro.yamada@kakuu-shoji.example", "03-1234-5678", 12800000, "10.20.30.40", "定例は毎週火曜"])
    ws.append(["株式会社ダミー工業", "佐藤 花子", "hanako.sato@dummy-kogyo.example", "06-2222-3333", 5400000, "10.20.31.12", "佐藤様は11月異動予定"])
    ws.append(["サンプル物産株式会社", "鈴木 一郎", "ichiro.suzuki@sample-bussan.example", 9012345678, 830000, "10.20.32.7", ""])
    ws["G2"].comment = Comment("担当: 田中 次郎（tanaka.jiro@kakuu-shoji.example）", "高橋 健一")
    ws["A6"] = "顧客数"
    ws["B6"] = "=COUNTA(A2:A4)"
    ws["A7"] = "管理画面"
    ws["B7"] = "https://admin.kakuu-shoji.example/"
    ws["B7"].hyperlink = "https://admin.kakuu-shoji.example/"
    ws.oddHeader.center.text = "架空商事株式会社 社外秘"
    ws.oddFooter.right.text = "作成者 山田 太郎"
    ws.row_dimensions[4].hidden = True
    hidden = wb.create_sheet("非表示_接続情報")
    hidden.sheet_state = "hidden"
    hidden.append(["項目", "値"])
    hidden.append(["パスワード", "Adm1n#2026"])
    hidden.append(["ホスト名", "prd-db-01"])
    hidden.append(["接続文字列", "Server=prd-db-01;Database=sales;User Id=sa;Password=Sa#Pass99;"])
    vh = wb.create_sheet("架空商事_見積")
    vh.sheet_state = "veryHidden"
    vh.append(["見積番号", "KKS-2026-0042"])
    vh.append(["見積金額", "￥12,800,000"])
    vh.append(["参照", "='顧客一覧'!A2"])
    wb.defined_names["顧客代表メール"] = DefinedName("顧客代表メール", attr_text="'顧客一覧'!$C$2")
    wb.properties.creator = "山田 太郎"
    wb.properties.lastModifiedBy = "佐藤 花子"
    wb.properties.title = "架空商事 顧客一覧"
    wb.save(OUT / "顧客一覧_架空商事.xlsx")


def gen_docx():
    from docx import Document
    from docx.shared import Inches
    doc = Document()
    doc.core_properties.author = "鈴木 一郎"
    doc.core_properties.last_modified_by = "山田 太郎"
    doc.core_properties.title = "架空商事 販売管理システム 基本設計書"
    doc.add_heading("販売管理システム 基本設計書", 0)
    p = doc.add_paragraph("本書は")
    p.add_run("架空商事").bold = True
    p.add_run("株式会社 情報システム部 向けに作成した設計書である。顧客担当者は山田 太郎様（taro.yamada@kakuu-shoji.example）。")
    doc.add_paragraph("本番環境のWebサーバーは prd-web-01（10.20.30.40）、DBは db-sv02.kakuu-shoji.example を利用する。")
    doc.add_paragraph("ServiceNow インスタンス https://kakuu-dev.service-now.com の incident テーブルと連携する。スコープは x_kks_asset_mgmt。")
    doc.add_paragraph("接続文字列: Server=prd-db-01;Database=sales;User Id=app;Password=App#Pass55;")
    t = doc.add_table(rows=3, cols=2)
    t.style = "Table Grid"
    t.cell(0, 0).text, t.cell(0, 1).text = "項目", "値"
    t.cell(1, 0).text, t.cell(1, 1).text = "担当者", "佐藤 花子"
    t.cell(2, 0).text, t.cell(2, 1).text = "パスワード", "Hanako!Pass2026"
    sec = doc.sections[0]
    sec.header.paragraphs[0].text = "架空商事株式会社 社外秘"
    sec.footer.paragraphs[0].text = "作成：鈴木 一郎（ichiro.suzuki@kakuu-shoji.example）"
    img = make_image(["サーバー一覧（画面キャプチャ）", "管理者: 山田 太郎", "taro.yamada@kakuu-shoji.example", "IP 10.20.30.40"])
    doc.add_paragraph("以下は管理画面のスクリーンショットである。")
    doc.add_picture(io.BytesIO(img), width=Inches(5))
    last = doc.add_paragraph("レビュー担当：")
    r = last.add_run("高橋 健一")
    try:
        doc.add_comment(r, text="高橋さんの確認待ち。連絡先 090-3333-4444", author="田中 次郎", initials="TJ")
    except Exception:
        pass
    path = OUT / "基本設計書_架空商事.docx"
    doc.save(path)
    _inject_docx_extras(path)


def _inject_docx_extras(path: Path):
    """python-docx が直接作れない要素（変更履歴・テキストボックス・ハイパーリンク）をXMLで追加。"""
    with zipfile.ZipFile(path) as z:
        items = {i.filename: z.read(i) for i in z.infolist()}
        infos = z.infolist()
    xml = items["word/document.xml"].decode("utf-8")
    W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    extra = (
        '<w:p><w:r><w:t xml:space="preserve">変更履歴：</w:t></w:r>'
        '<w:del w:id="901" w:author="山田 太郎" w:date="2026-11-01T00:00:00Z"><w:r><w:delText>旧担当 伊藤 美咲（misaki.ito@kakuu-shoji.example）</w:delText></w:r></w:del>'
        '<w:ins w:id="902" w:author="山田 太郎" w:date="2026-11-01T00:00:00Z"><w:r><w:t>新担当 渡辺 健太</w:t></w:r></w:ins></w:p>'
        '<w:p><w:r><w:t xml:space="preserve">参考URL：</w:t></w:r><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:instrText xml:space="preserve"> HYPERLINK "https://wiki.kakuu-shoji.example/sales" </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>社内Wiki</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
        '<w:p><w:r><w:t xml:space="preserve">担当</w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>者：中村</w:t></w:r><w:r><w:t xml:space="preserve"> 優子</w:t></w:r></w:p>'
    )
    xml = xml.replace("<w:sectPr", extra + "<w:sectPr", 1)
    items["word/document.xml"] = xml.encode("utf-8")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for i in infos:
            z.writestr(i.filename, items[i.filename])


def gen_pptx():
    from pptx import Presentation
    from pptx.util import Inches, Pt
    prs = Presentation()
    prs.core_properties.author = "佐藤 花子"
    s1 = prs.slides.add_slide(prs.slide_layouts[0])
    s1.shapes.title.text = "架空商事株式会社 御中"
    s1.placeholders[1].text = "販売管理システム刷新プロジェクト ご提案\n株式会社サンプルソリューションズ 鈴木 一郎"
    s1.notes_slide.notes_text_frame.text = "山田様（090-1111-2222）に事前共有済み。見積金額は ￥12,800,000。"
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "現行システム構成"
    tb = s2.shapes.add_textbox(Inches(1), Inches(1.5), Inches(8), Inches(2))
    tb.text_frame.text = "Webサーバー prd-web-01（10.20.30.40）\nDB db-sv02.kakuu-shoji.example\nMID Server: KKS-MID-TOKYO01"
    run = tb.text_frame.add_paragraph().add_run()
    run.text = "管理画面リンク"
    run.hyperlink.address = "https://admin.kakuu-shoji.example/"
    rows, cols = 3, 2
    tbl = s2.shapes.add_table(rows, cols, Inches(1), Inches(4), Inches(6), Inches(1.2)).table
    tbl.cell(0, 0).text, tbl.cell(0, 1).text = "項目", "内容"
    tbl.cell(1, 0).text, tbl.cell(1, 1).text = "顧客名", "架空商事株式会社"
    tbl.cell(2, 0).text, tbl.cell(2, 1).text = "パスワード", "Pptx#Secret01"
    s3 = prs.slides.add_slide(prs.slide_layouts[1])
    s3.shapes.title.text = "（非表示）社内検討メモ"
    s3.placeholders[1].text = "値引き上限 15%。決裁者 高橋 健一 部長"
    s3._element.set("show", "0")
    prs.save(OUT / "提案資料_架空商事.pptx")


def gen_pdf():
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    text = ("議事録（架空商事株式会社 定例会）\n"
            "日時：2026年11月12日\n"
            "出席：山田 太郎様、佐藤 花子様、鈴木 一郎\n"
            "連絡先：taro.yamada@kakuu-shoji.example 03-1234-5678\n"
            "サーバー：prd-web-01（10.20.30.40）\n"
            "パスワード：Pdf#Pass2026\n"
            "見積金額：￥12,800,000\n")
    page.insert_textbox(pymupdf.Rect(50, 50, 550, 300), text, fontname="japan", fontsize=12)
    img = make_image(["スクリーンショット", "担当: 佐藤 花子", "hanako.sato@kakuu-shoji.example"], size=(800, 200))
    page.insert_image(pymupdf.Rect(50, 320, 450, 420), stream=img)
    annot = page.add_text_annot((500, 60), "確認者 高橋 健一（090-3333-4444）")
    annot.set_info(title="田中 次郎")
    annot.update()
    w = pymupdf.Widget()
    w.field_name = "担当者"
    w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w.rect = pymupdf.Rect(50, 450, 300, 475)
    w.field_value = "渡辺 健太"
    w.text_font = "Helv"
    page.add_widget(w)
    doc.embfile_add("添付_顧客リスト.txt", "山田 太郎 03-1234-5678".encode("utf-8"))
    doc.set_metadata({"title": "架空商事 定例議事録", "author": "鈴木 一郎", "subject": "架空商事株式会社"})
    doc.save(OUT / "議事録_架空商事.pdf")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for fn in (gen_txt, gen_md, gen_json, gen_yaml, gen_xml, gen_csv, gen_xlsx, gen_docx, gen_pptx, gen_pdf):
        try:
            fn()
            print(f"OK  {fn.__name__}")
        except ImportError as e:
            print(f"SKIP {fn.__name__}: ライブラリ未導入 ({e.name})")
    # 未対応形式の警告確認用
    (OUT / "旧形式サンプル.xls").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 504)
    print(f"出力先: {OUT}")


if __name__ == "__main__":
    main()
