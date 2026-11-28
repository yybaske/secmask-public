"""Office Open XML（.xlsx / .docx / .pptx）ハンドラ。

openpyxl / python-docx / python-pptx は読み書き時に未対応要素（図形・ピボット・変更履歴等）を
欠落させるため、レイアウト維持の観点から ZIP・XML を直接解析・編集する方式を採用した。
すべての XML パーツ（非表示シート・コメント・ヘッダー/フッター・ノート・マスター・
ドキュメントプロパティ・リレーション等）を走査し、テキストノードと所定の属性を検査対象とする。
"""
from __future__ import annotations

import io
import logging
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from typing import Optional

from lxml import etree

from ..core.masking import apply_to_text
from ..core.models import FileJob, Finding, Issue, Location, Segment, Status
from ..core.safety import (LIMITS, OLE_MAGIC, UnsafeFileError, atomic_write, check_file_size, check_zip,
                           parse_xml)
from . import ocr
from .base import Handler, HandlerContext

log = logging.getLogger(__name__)

NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PR = "http://schemas.openxmlformats.org/package/2006/relationships"

SKIP_PARTS = re.compile(r"(^\[Content_Types\]\.xml$|/theme/|styles\.xml$|fontTable\.xml$|webSettings\.xml$|"
                        r"/printerSettings/|tableStyles\.xml$|presProps\.xml$|viewProps\.xml$|calcChain\.xml$|"
                        r"stylesWithEffects\.xml$)")
XML_EXT = (".xml", ".rels", ".vml")

# グループ化（段落単位で連結して検出）するテキスト要素
RUN_TEXT = {"t", "delText"}
GROUP_PARENTS = {"p", "si", "is", "text", "rPh", "comment"}

# 検査対象とする属性（ローカル名）。部品名パターンが一致する場合のみ。
ATTR_RULES = [
    (re.compile(r".*"), {"author", "initials", "descr", "title", "tooltip", "userId", "display"}),
    (re.compile(r"xl/workbook\.xml$"), {"name"}),          # シート名
    (re.compile(r"xl/pivotCache/"), {"v", "name", "caption"}),
    (re.compile(r"xl/externalLinks/"), {"v", "sheetName", "val"}),
    (re.compile(r"ppt/commentAuthors\.xml$"), {"name"}),
    (re.compile(r"(xl|word|ppt)/(tables|queryTables)/"), {"name", "displayName"}),
    (re.compile(r"xl/connections\.xml$"), {"connection", "command", "name", "description", "sourceFile",
                                             "url", "odcFile"}),
    (re.compile(r"word/settings\.xml$"), {"val"}),         # docVar 等
    (re.compile(r"docProps/custom\.xml$"), {"name"}),
]
ATTR_SKIP_ELEMS = {"definedName"}
HF_ELEMS = {"oddHeader", "oddFooter", "evenHeader", "evenFooter", "firstHeader", "firstFooter"}
HF_CODES = re.compile(r'&(?:"[^"]*"|K[0-9A-Fa-f]{6}|K\d{2}[+\-]\d{3}|\d+|[LCRPNDTZFAGBIUESXYH&])')
# 技術的な識別子・書式情報（変更すると破損するため検査対象外）
SKIP_TEXT_ELEMS = {"tableStyleId", "formatCode", "Application", "AppVersion", "DocSecurity", "ScaleCrop",
                   "LinksUpToDate", "SharedDoc", "HyperlinksChanged", "TotalTime", "Pages", "Words", "Characters",
                   "Lines", "Paragraphs", "CharactersWithSpaces", "Slides", "Notes", "HiddenSlides", "MMClips",
                   "PresentationFormat", "revision", "created", "modified", "lastPrinted", "version", "i4", "bool",
                   "fldChar", "numFmt", "sz", "ptCount", "idx", "order", "crossAx", "axId"}  # 名前定義の name 属性は識別子（値はテキスト側で検査）


def local(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


@dataclass
class Ref:
    part: str
    kind: str                      # group / single / attr / number / ocr / sheetname / embed
    nodes: list = field(default_factory=list)
    attr: str = ""
    elem: object = None
    ocr: object = None


@dataclass
class OOXMLState:
    infos: list
    data: dict
    roots: dict = field(default_factory=dict)
    standalone: dict = field(default_factory=dict)
    kind: str = ""
    sheet_names: dict = field(default_factory=dict)   # sheet part -> name
    nested: dict = field(default_factory=dict)        # embed part -> (FileJob, handler)
    # プレビュー用（Excelのセル配置）
    sheet_cells: dict = field(default_factory=dict)   # sheet part -> [(ref, col, row, ("ss", idx) | ("val", text))]
    ss_seg: dict = field(default_factory=dict)        # 共有文字列index -> segment id
    cell_seg: dict = field(default_factory=dict)      # (sheet part, ref) -> segment id


def _rels_path(part: str) -> str:
    d, f = posixpath.split(part)
    return posixpath.join(d, "_rels", f + ".rels")


def _resolve(base_part: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base_part), target))


class OOXMLHandler(Handler):
    name = "ooxml"
    extensions = (".xlsx", ".docx", ".pptx")

    # ------------------------------------------------------------ extract
    def extract(self, job: FileJob, ctx: HandlerContext) -> None:
        check_file_size(job.path)
        with open(job.path, "rb") as fh:
            raw = fh.read()
        self.extract_bytes(job, raw, ctx)

    def extract_bytes(self, job: FileJob, raw: bytes, ctx: HandlerContext) -> None:
        if raw.startswith(OLE_MAGIC):
            raise UnsafeFileError("パスワード保護（暗号化）されたファイル、または旧形式（.xls/.doc/.ppt）のファイルです。"
                                  "暗号化を解除し、新形式で保存し直してから処理してください")
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise UnsafeFileError("Office形式（ZIP）として読み込めません。破損している可能性があります")
        check_zip(zf)
        infos = zf.infolist()
        data = {i.filename: zf.read(i) for i in infos}
        st = OOXMLState(infos=infos, data=data)
        names = set(data)
        st.kind = "xlsx" if "xl/workbook.xml" in names else "docx" if "word/document.xml" in names else \
            "pptx" if "ppt/presentation.xml" in names else ""
        if not st.kind:
            raise UnsafeFileError("Excel/Word/PowerPoint の本体パーツが見つかりません")
        job.doc_state = st
        disp = job.display_name

        # マクロ・ActiveX・外部データ等の検知（実行はしない）
        for n in names:
            low = n.lower()
            if low.endswith("vbaproject.bin"):
                job.issues.append(Issue(disp, "要確認", "マクロ（VBAプロジェクト）が含まれています。マクロのコード内は検査していません", "マクロ"))
            elif "/activex/" in low:
                job.issues.append(Issue(disp, "要確認", "ActiveXコントロールが含まれています（内部データは未検査）", "ActiveX"))

        sheet_ctx = self._xlsx_prepare(st, job) if st.kind == "xlsx" else {}
        slide_no = self._pptx_prepare(st, job) if st.kind == "pptx" else {}

        for info in infos:
            part = info.filename
            low = part.lower()
            if part.endswith("/"):
                continue
            if low.endswith(XML_EXT):
                if SKIP_PARTS.search(part):
                    continue
                try:
                    root = parse_xml(data[part])
                except UnsafeFileError:
                    raise
                except etree.XMLSyntaxError:
                    job.issues.append(Issue(disp, "要確認", f"XMLパーツ {part} を解析できず未検査です", part))
                    continue
                st.roots[part] = root
                st.standalone[part] = b'standalone="yes"' in data[part][:200]
                self._segments_from_xml(job, st, part, root, sheet_ctx, slide_no)
            elif "/media/" in low or low.startswith("docprops/thumbnail"):
                self._media(job, st, part, ctx)
            elif "/embeddings/" in low:
                self._embedding(job, st, part, ctx)
            elif low.endswith(".bin") or low.endswith(".data"):
                if not low.endswith("vbaproject.bin") and "printersettings" not in low:
                    job.issues.append(Issue(disp, "要確認", f"バイナリパーツ {posixpath.basename(part)} は未検査です", part))
            elif low.endswith((".odttf", ".ttf", ".fntdata")):
                continue
            else:
                job.issues.append(Issue(disp, "要確認", f"未対応のパーツ {posixpath.basename(part)} は未検査です", part))

    # ------------------------------------------------------------ xlsx 前処理
    def _xlsx_prepare(self, st: OOXMLState, job: FileJob) -> dict:
        """シート名・非表示状態の把握と、セルごとの項目名ヒント（見出し行・左隣セル）の作成。"""
        wb = parse_xml(st.data["xl/workbook.xml"])
        rels = parse_xml(st.data.get("xl/_rels/workbook.xml.rels", b"<Relationships xmlns='%s'/>" % NS_PR.encode()))
        rid_target = {r.get("Id"): _resolve("xl/workbook.xml", r.get("Target", "")) for r in rels}
        for sh in wb.iter():
            if local(sh.tag) != "sheet":
                continue
            part = rid_target.get(sh.get(f"{{{NS_R}}}id"), "")
            name = sh.get("name", "")
            st.sheet_names[part] = name
            state = sh.get("state")
            if state in ("hidden", "veryHidden"):
                job.issues.append(Issue(job.display_name, "情報",
                                        f"{'Very Hidden' if state == 'veryHidden' else '非表示'}シートを検査対象に含めました", "非表示シート"))
        shared = []
        if "xl/sharedStrings.xml" in st.data:
            ss = parse_xml(st.data["xl/sharedStrings.xml"])
            for si in ss:
                if local(si.tag) == "si":
                    shared.append("".join(t.text or "" for t in si.iter() if local(t.tag) == "t"
                                          and local(t.getparent().tag) != "rPh"))
        # 共有文字列index -> [(シート名, セル, [項目名ヒント])]
        ss_refs: dict[int, list] = {}
        cell_ctx: dict[tuple, list] = {}
        for part, sname in st.sheet_names.items():
            if part not in st.data:
                continue
            root = parse_xml(st.data[part])
            values: dict[tuple, str] = {}
            refs = []
            cells = []
            hidden_rows = hidden_cols = 0
            for el in root.iter():
                ln = local(el.tag)
                if ln == "row" and el.get("hidden") in ("1", "true"):
                    hidden_rows += 1
                elif ln == "col" and el.get("hidden") in ("1", "true"):
                    hidden_cols += 1
                elif ln == "c":
                    ref = el.get("r", "")
                    m = re.match(r"([A-Z]+)(\d+)", ref)
                    if not m:
                        continue
                    col, row = m.group(1), int(m.group(2))
                    t = el.get("t")
                    v = next((c for c in el if local(c.tag) == "v"), None)
                    val = ""
                    if t == "s" and v is not None and (v.text or "").isdigit():
                        idx = int(v.text)
                        val = shared[idx] if idx < len(shared) else ""
                        refs.append((idx, ref, col, row))
                        cells.append((ref, col, row, ("ss", idx)))
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in el.iter() if local(x.tag) == "t")
                    elif v is not None:
                        val = v.text or ""
                    if t != "s":
                        cells.append((ref, col, row, ("val", val if t != "b" else ("TRUE" if val == "1" else "FALSE"))))
                    values[(col, row)] = val
            st.sheet_cells[part] = cells[:50000]
            if hidden_rows or hidden_cols:
                job.issues.append(Issue(job.display_name, "情報",
                                        f"シート「{sname}」の非表示行 {hidden_rows} 件・非表示列 {hidden_cols} 件を検査対象に含めました", "非表示行・列"))
            first_row = min((r for _, r in values), default=1)
            header_cells = [c for (c, r), v in values.items() if r == first_row and str(v).strip()]
            use_header = len(header_cells) >= 3  # 3列以上の見出し行がある表のみ列見出しを項目名とみなす
            # 列ごとに見出し行から連続して値がある範囲（空行で表が途切れたら見出しは適用しない）
            contiguous_end: dict[str, int] = {}
            for col in header_cells:
                r = first_row
                while str(values.get((col, r + 1), "")).strip():
                    r += 1
                contiguous_end[col] = r
            for (col, row), _ in values.items():
                hints = []
                if row == first_row:
                    cell_ctx[(part, f"{col}{row}")] = hints
                    continue
                if use_header and row <= contiguous_end.get(col, 0):
                    h = values.get((col, first_row), "")
                    if h:
                        hints.append(h)
                left = _prev_col(col)
                if left and values.get((left, row)):
                    hints.append(values[(left, row)])
                cell_ctx[(part, f"{col}{row}")] = hints
            for idx, ref, col, row in refs:
                ss_refs.setdefault(idx, []).append((sname, ref, cell_ctx.get((part, ref), [])))
        return {"ss_refs": ss_refs, "cell_ctx": cell_ctx}

    def _pptx_prepare(self, st: OOXMLState, job: FileJob) -> dict:
        pres = parse_xml(st.data["ppt/presentation.xml"])
        rels = parse_xml(st.data.get("ppt/_rels/presentation.xml.rels", b"<Relationships xmlns='%s'/>" % NS_PR.encode()))
        rid_target = {r.get("Id"): _resolve("ppt/presentation.xml", r.get("Target", "")) for r in rels}
        order = {}
        n = 0
        for el in pres.iter():
            if local(el.tag) == "sldId":
                n += 1
                part = rid_target.get(el.get(f"{{{NS_R}}}id"), "")
                order[part] = n
                if part in st.data and b'show="0"' in st.data[part][:3000]:
                    job.issues.append(Issue(job.display_name, "情報", f"非表示スライド（{n}枚目）を検査対象に含めました", "非表示スライド"))
        # ノート → スライド番号
        for part in list(st.data):
            if part.startswith("ppt/notesSlides/") and part.endswith(".xml"):
                rp = _rels_path(part)
                if rp in st.data:
                    for r in parse_xml(st.data[rp]):
                        tgt = _resolve(part, r.get("Target", ""))
                        if tgt in order:
                            order[part] = order[tgt]
        return order

    # ------------------------------------------------------------ 要素名
    def _element_name(self, st: OOXMLState, part: str) -> str:
        p = part.lower()
        table = [
            ("docprops/core", "ドキュメントプロパティ"), ("docprops/app", "ドキュメントプロパティ"),
            ("docprops/custom", "ユーザー設定プロパティ"), ("customxml/", "カスタムXML"),
            ("_rels/", "ハイパーリンク・外部参照"), ("word/document", "本文"), ("word/header", "ヘッダー"),
            ("word/footer", "フッター"), ("word/comments", "コメント"), ("word/footnotes", "脚注"),
            ("word/endnotes", "文末脚注"), ("word/people", "コメント作成者"), ("word/settings", "文書設定"),
            ("word/glossary", "定型句"), ("xl/sharedstrings", "セル"), ("xl/worksheets", "セル"),
            ("xl/comments", "コメント・メモ"), ("xl/threadedcomments", "スレッドコメント"), ("xl/persons", "コメント作成者"),
            ("xl/drawings/vmldrawing", "コメント・メモ（VML）"), ("xl/drawings", "図形"), ("xl/charts", "グラフ"),
            ("xl/pivotcache", "ピボットキャッシュ"), ("xl/pivottables", "ピボットテーブル"),
            ("xl/externallinks", "外部リンク"), ("xl/workbook", "シート名・名前定義"), ("xl/tables", "テーブル"),
            ("xl/connections", "データ接続"), ("xl/querytables", "クエリ"),
            ("ppt/slides/", "スライド"), ("ppt/notesslides", "発表者ノート"), ("ppt/comments", "コメント"),
            ("ppt/commentauthors", "コメント作成者"), ("ppt/slidemasters", "スライドマスター"),
            ("ppt/slidelayouts", "スライドレイアウト"), ("ppt/notesmasters", "ノートマスター"),
            ("ppt/handoutmasters", "配布資料マスター"), ("ppt/charts", "グラフ"), ("ppt/presentation", "プレゼンテーション設定"),
            ("word/charts", "グラフ"), ("diagrams/", "SmartArt"),
        ]
        for key, name in table:
            if key in p:
                return name
        return posixpath.basename(part)

    def _loc(self, job, st, part, slide_no, element=None, sheet="", cell="") -> Location:
        if element is None:
            element = self._element_name(st, part)
        page = slide_no.get(part) if slide_no else None
        if part.startswith("ppt/") and page is None:
            m = re.search(r"slide(\d+)\.xml$", part)
            if m and "/slides/" in part:
                page = int(m.group(1))
        if part.lower().endswith(".rels"):
            src = part.replace("_rels/", "").removesuffix(".rels")
            element = f"ハイパーリンク・外部参照（{self._element_name(st, src)}）"
            if st.kind == "xlsx" and src in st.sheet_names:
                sheet = st.sheet_names[src]
        return Location(file=job.display_name, part=part, sheet=sheet, cell=cell, page=page, element=element)

    # ------------------------------------------------------------ XML → Segment
    def _segments_from_xml(self, job, st, part, root, sheet_ctx, slide_no):
        is_sheet = part in st.sheet_names
        sheet = st.sheet_names.get(part, "")
        is_ss = part == "xl/sharedStrings.xml"
        groups: dict[int, list] = {}
        group_elem: dict[int, object] = {}
        group_order: list[int] = []
        rels_external = part.endswith(".rels")
        attr_names = set()
        for rx, names in ATTR_RULES:
            if rx.search(part):
                attr_names |= names

        si_index = -1
        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            ln = local(el.tag)
            if is_ss and ln == "si" and el.getparent() is root:
                si_index += 1
                el.set("{urn:secmask}idx", str(si_index))  # 書き出し前に削除する一時属性
            # ---- 属性
            if rels_external and ln == "Relationship":
                if el.get("TargetMode") == "External" and el.get("Target"):
                    self._add(job, Segment(text=el.get("Target"), kind="attr",
                                           location=self._loc(job, st, part, slide_no),
                                           handler_ref=Ref(part, "attr", attr="Target", elem=el)))
                continue
            for an, av in el.attrib.items():
                aln = local(an)
                if aln == "val" and part.endswith("settings.xml") and ln != "docVar":
                    continue  # 文書設定の val 属性は文書変数（docVar）だけが対象
                if aln in attr_names and av and ln not in ATTR_SKIP_ELEMS and not av.isdigit():
                    kind = "sheetname" if (part == "xl/workbook.xml" and ln == "sheet" and aln == "name") else "attr"
                    if part == "xl/workbook.xml" and aln == "name" and ln != "sheet":
                        continue
                    self._add(job, Segment(text=av, kind=kind,
                                           context=[aln] if aln in ("author", "initials", "userId") else [],
                                           location=self._loc(job, st, part, slide_no,
                                                              element="シート名" if kind == "sheetname" else None),
                                           handler_ref=Ref(part, kind, attr=an, elem=el)))
            # ---- テキスト
            if is_sheet and ln == "c":
                self._sheet_cell(job, st, part, el, sheet, sheet_ctx, slide_no)
                continue
            text = el.text
            if not text or not text.strip() or len(el) or ln in SKIP_TEXT_ELEMS:
                continue
            parent = el.getparent()
            if is_sheet and parent is not None and local(parent.tag) in ("c", "is", "r"):
                continue  # セルは _sheet_cell で処理
            if is_sheet and ln == "t":
                continue
            if ln in RUN_TEXT:
                anc = el.getparent()
                while anc is not None and local(anc.tag) not in GROUP_PARENTS:
                    anc = anc.getparent()
                if anc is not None:
                    key = (id(anc) << 1) | (1 if ln == "delText" else 0)
                    if key not in groups:
                        groups[key] = []
                        group_elem[key] = anc
                        group_order.append(key)
                    groups[key].append(el)
                    continue
            if ln in ("v",) and is_sheet:
                continue
            ctxs = [ln] if part.startswith("docProps/") or ln in ("author", "Company", "Manager") else []
            if ln in HF_ELEMS:
                # Excelのヘッダー/フッター制御コード(&C, &"font", &K色 等)を同じ長さの空白に置換して検出
                text = HF_CODES.sub(lambda m: " " * len(m.group()), text)
            self._add(job, Segment(text=text, kind="single", context=ctxs,
                                   location=self._loc(job, st, part, slide_no, element=self._elem_label(st, part, el)),
                                   handler_ref=Ref(part, "single", nodes=[el])))

        ss_refs = sheet_ctx.get("ss_refs", {}) if sheet_ctx else {}
        for key in group_order:
            nodes = groups[key]
            anc = group_elem[key]
            text = "".join(n.text or "" for n in nodes)
            if not text.strip():
                continue
            ctxs, sheet_l, cell_l = [], "", ""
            element = self._elem_label(st, part, nodes[0])
            if is_ss and local(anc.tag) == "rPh":
                anc_si = anc.getparent()
            else:
                anc_si = anc
            if is_ss:
                idx = int(anc_si.get("{urn:secmask}idx", "-1"))
                refs = ss_refs.get(idx, [])
                if refs:
                    sheet_l = refs[0][0] if len({r[0] for r in refs}) == 1 else "複数シート"
                    cells = [r[1] for r in refs]
                    cell_l = ", ".join(cells[:5]) + (f" 他{len(cells) - 5}件" if len(cells) > 5 else "")
                    for r in refs:
                        ctxs.extend(r[2])
                else:
                    element = "セル（未使用の共有文字列）"
                if local(anc.tag) == "rPh":
                    element = "ふりがな"
            else:
                ctxs = self._table_context(anc)
            seg = Segment(text=text, kind="group", context=ctxs,
                          location=self._loc(job, st, part, slide_no, element=element, sheet=sheet_l, cell=cell_l),
                          handler_ref=Ref(part, "group", nodes=nodes, elem=anc))
            self._add(job, seg)
            if is_ss and local(anc.tag) != "rPh":
                st.ss_seg[int(anc_si.get("{urn:secmask}idx", "-1"))] = seg.id

    def _elem_label(self, st, part, el) -> str:
        base = self._element_name(st, part)
        anc = el
        while anc is not None:
            ln = local(anc.tag)
            if ln in ("ins", "del", "moveFrom", "moveTo"):
                return f"{base}（変更履歴）"
            if ln == "txbxContent":
                return f"{base}（テキストボックス）"
            if ln == "instrText" or ln == "fldSimple":
                return f"{base}（フィールド・ハイパーリンク）"
            if ln == "tbl":
                return f"{base}（表）"
            anc = anc.getparent()
        return base

    def _table_context(self, p) -> list[str]:
        """表のセル内段落なら、同じ行の左セルと見出し行の同列セルを項目名ヒントにする。"""
        tc = p.getparent()
        while tc is not None and local(tc.tag) != "tc":
            tc = tc.getparent()
        if tc is None:
            return []
        tr = tc.getparent()
        if tr is None or local(tr.tag) != "tr":
            return []
        cells = [c for c in tr if local(c.tag) == "tc"]
        idx = cells.index(tc)
        out = []
        if idx > 0:
            out.append(_cell_text(cells[idx - 1]))
        tbl = tr.getparent()
        rows = [r for r in tbl if local(r.tag) == "tr"] if tbl is not None else []
        if rows and rows[0] is not tr:
            hdr = [c for c in rows[0] if local(c.tag) == "tc"]
            if idx < len(hdr):
                out.append(_cell_text(hdr[idx]))
        return [o for o in out if o.strip()]

    def _sheet_cell(self, job, st, part, c, sheet, sheet_ctx, slide_no):
        ref = c.get("r", "")
        t = c.get("t")
        ctxs = sheet_ctx.get("cell_ctx", {}).get((part, ref), []) if sheet_ctx else []
        loc = Location(file=job.display_name, part=part, sheet=sheet, cell=ref, element="セル")
        for ch in c:
            ln = local(ch.tag)
            if ln == "f" and ch.text and ch.text.strip():
                self._add(job, Segment(text=ch.text, kind="single",
                                       location=Location(file=job.display_name, part=part, sheet=sheet, cell=ref, element="数式"),
                                       handler_ref=Ref(part, "single", nodes=[ch])))
            elif ln == "v" and ch.text:
                if t == "s" or t in ("b", "e"):
                    continue
                if t in ("str", "d"):
                    seg = Segment(text=ch.text, kind="single", context=ctxs, location=loc,
                                  handler_ref=Ref(part, "single", nodes=[ch]))
                else:
                    seg = Segment(text=ch.text, kind="number", context=ctxs, location=loc,
                                  handler_ref=Ref(part, "number", nodes=[ch], elem=c))
                self._add(job, seg)
                st.cell_seg[(part, ref)] = seg.id
            elif ln == "is":
                nodes = [x for x in ch.iter() if local(x.tag) == "t" and local(x.getparent().tag) != "rPh"]
                text = "".join(n.text or "" for n in nodes)
                if text.strip():
                    seg = Segment(text=text, kind="group", context=ctxs, location=loc,
                                  handler_ref=Ref(part, "group", nodes=nodes, elem=ch))
                    self._add(job, seg)
                    st.cell_seg[(part, ref)] = seg.id

    @staticmethod
    def _add(job: FileJob, seg: Segment):
        job.segments.append(seg)

    # ------------------------------------------------------------ 画像・埋め込み
    def _media(self, job, st, part, ctx: HandlerContext):
        low = part.lower()
        disp = job.display_name
        if low.startswith("docprops/thumbnail"):
            job.issues.append(Issue(disp, "情報", "サムネイル画像は内容が残る可能性があるため無地画像に置き換えます", "サムネイル"))
            return
        if low.endswith(ocr.NON_OCR_IMAGE_EXT):
            job.issues.append(Issue(disp, "要確認", f"ベクター画像 {posixpath.basename(part)} は文字列を検査できません", "画像"))
            return
        if not low.endswith(ocr.OCR_IMAGE_EXT):
            job.issues.append(Issue(disp, "要確認", f"メディア {posixpath.basename(part)}（音声・動画等）は未検査です", "メディア"))
            return
        cmd = ocr.find_tesseract(ctx.tesseract_cmd) if ctx.ocr_enabled else None
        if not cmd:
            job.issues.append(Issue(disp, "要確認",
                                    f"画像 {posixpath.basename(part)} はOCR{'無効' if not ctx.ocr_enabled else '未導入'}のため未検査です（スクリーンショット・QRコード等を目視確認してください）", "画像"))
            return
        res = ocr.ocr_image(st.data[part], cmd, ctx.ocr_lang)
        if res is None:
            job.issues.append(Issue(disp, "要確認", f"画像 {posixpath.basename(part)} のOCRに失敗しました", "画像"))
            return
        job.issues.append(Issue(disp, "情報", f"画像 {posixpath.basename(part)} をOCRで検査しました（QRコード・手書き・低解像度文字は検出できない場合があります）", "画像"))
        if res.text.strip():
            self._add(job, Segment(text=res.text, kind="ocr",
                                   location=Location(file=disp, part=part, element=f"画像内文字（{posixpath.basename(part)}）"),
                                   handler_ref=Ref(part, "ocr", ocr=res)))

    def _embedding(self, job, st, part, ctx: HandlerContext):
        low = part.lower()
        disp = job.display_name
        if low.endswith((".xlsx", ".docx", ".pptx")) and ctx.embed_depth < LIMITS.max_embed_depth:
            sub = FileJob(path=part, display_name=f"{disp}::{posixpath.basename(part)}", fmt=low.rsplit(".", 1)[-1])
            sub_ctx = HandlerContext(ctx.ocr_enabled, ctx.tesseract_cmd, ctx.ocr_lang, ctx.embed_depth + 1)
            try:
                OOXMLHandler().extract_bytes(sub, st.data[part], sub_ctx)
            except Exception:
                job.issues.append(Issue(disp, "要確認", f"埋め込みファイル {posixpath.basename(part)} を解析できず未検査です", "埋め込み"))
                return
            st.nested[part] = sub
            for s in sub.segments:
                s.location = Location(file=disp, part=part, sheet=s.location.sheet, cell=s.location.cell,
                                      page=s.location.page,
                                      element=f"埋め込み {posixpath.basename(part)}：{s.location.element}")
                s.handler_ref = Ref(part, "embed", elem=s.handler_ref)
                job.segments.append(s)
            job.issues.extend(Issue(disp, i.level, f"[埋め込み] {i.message}", i.element) for i in sub.issues)
        else:
            job.issues.append(Issue(disp, "要確認", f"埋め込みオブジェクト {posixpath.basename(part)} は未検査です（OLE・PDF等）", "埋め込み"))

    # ------------------------------------------------------------ write
    def write(self, job: FileJob, by_seg: dict[int, list[Finding]], out_path: str, ctx: HandlerContext) -> list[Issue]:
        data, issues = self.write_bytes(job, by_seg, ctx)
        atomic_write(out_path, data)
        return issues

    def write_bytes(self, job: FileJob, by_seg: dict[int, list[Finding]], ctx: HandlerContext):
        st: OOXMLState = job.doc_state
        issues: list[Issue] = []
        dirty: set[str] = set()
        new_media: dict[str, bytes] = {}
        nested_by: dict[str, dict] = {}
        sheet_repl = self._sheet_name_replacements(job, st, by_seg)

        for seg in job.segments:
            fs = by_seg.get(seg.id)
            ref: Ref = seg.handler_ref
            if not isinstance(ref, Ref):
                continue  # ファイル名セグメント等（パイプライン側で処理）
            if ref.kind == "embed":
                if fs:
                    nested_by.setdefault(ref.part, {})[seg.id] = fs
                continue
            if not fs:
                continue
            if ref.kind == "group":
                _apply_group(ref.nodes, fs, sheet_repl)
                if ref.part == "xl/sharedStrings.xml":
                    # ふりがな（rPh）のセグメントは、先に処理した本文側（si）で既に削除済みの場合
                    # 親が None になる。その場合は削除済みなので何もしない。
                    si = ref.elem if local(ref.elem.tag) == "si" else ref.elem.getparent()
                    if si is not None:
                        for rph in [x for x in si if local(x.tag) == "rPh"]:
                            si.remove(rph)  # ふりがな（読み）も原文情報のため削除
                dirty.add(ref.part)
            elif ref.kind == "single":
                n = ref.nodes[0]
                n.text = apply_to_text(n.text, _with_sheet(fs, sheet_repl))
                dirty.add(ref.part)
            elif ref.kind in ("attr", "sheetname"):
                el = ref.elem
                old = el.get(ref.attr)
                new = apply_to_text(old, _with_sheet(fs, sheet_repl))
                el.set(ref.attr, new)
                dirty.add(ref.part)
            elif ref.kind == "number":
                c, v = ref.elem, ref.nodes[0]
                new = apply_to_text(v.text, fs)
                for ch in list(c):
                    if local(ch.tag) in ("v", "f", "is"):
                        c.remove(ch)
                ns = c.tag[: c.tag.index("}") + 1] if c.tag.startswith("{") else ""
                c.set("t", "inlineStr")
                is_ = etree.SubElement(c, f"{ns}is")
                t = etree.SubElement(is_, f"{ns}t")
                t.text = new
                dirty.add(ref.part)
            elif ref.kind == "ocr":
                spans = [(f.start, f.end) for f in fs]
                out = ocr.blackout(new_media.get(ref.part, st.data[ref.part]), ref.ocr, spans)
                if out is None:
                    for f in fs:
                        f.status = Status.FAILED
                        f.note = "画像内の位置を特定できず塗りつぶせませんでした"
                    issues.append(Issue(job.display_name, "要確認", f"画像 {posixpath.basename(ref.part)} 内の一部の文字を塗りつぶせませんでした", "画像"))
                else:
                    new_media[ref.part] = out

        # 入れ子の埋め込みOfficeファイル（セグメントIDは共有。handler_ref を一時的に内側の参照へ戻して書き出す）
        for part, sub_by in nested_by.items():
            sub = st.nested[part]
            outer_refs = {}
            for s_ in job.segments:
                r_ = s_.handler_ref
                if isinstance(r_, Ref) and r_.kind == "embed" and r_.part == part:
                    outer_refs[s_.id] = r_
                    s_.handler_ref = r_.elem
            try:
                sub.segments = [s_ for s_ in job.segments if s_.id in outer_refs]
                payload, sub_issues = OOXMLHandler().write_bytes(sub, sub_by, ctx)
                new_media[part] = payload
                issues.extend(Issue(job.display_name, i.level, f"[埋め込み] {i.message}", i.element) for i in sub_issues)
            finally:
                for s_ in job.segments:
                    if s_.id in outer_refs:
                        s_.handler_ref = outer_refs[s_.id]

        # サムネイルは常に無地化
        for name in st.data:
            if name.lower().startswith("docprops/thumbnail"):
                blank = ocr.blank_like(st.data[name])
                if blank:
                    new_media[name] = blank

        # 一時属性の除去
        if "xl/sharedStrings.xml" in st.roots:
            for si in st.roots["xl/sharedStrings.xml"]:
                si.attrib.pop("{urn:secmask}idx", None)
            etree.cleanup_namespaces(st.roots["xl/sharedStrings.xml"])

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zout:
            for info in st.infos:
                name = info.filename
                if name in dirty:
                    payload = etree.tostring(st.roots[name], xml_declaration=True, encoding="UTF-8",
                                             standalone=True if st.standalone.get(name) else None)
                elif name in new_media:
                    payload = new_media[name]
                else:
                    payload = st.data[name]
                zi = zipfile.ZipInfo(name, date_time=info.date_time)
                zi.compress_type = info.compress_type
                zi.external_attr = info.external_attr
                zout.writestr(zi, payload)
        # 書き出し後もメモリ上の構造は再利用しない（再検証は出力ファイルを読み直して行う）
        if sheet_repl:
            issues.append(Issue(job.display_name, "情報", "機密情報を含むシート名を変更しました（数式・名前定義内の参照も同じ名前に置換）", "シート名"))
        return buf.getvalue(), issues

    def _sheet_name_replacements(self, job, st, by_seg) -> dict[str, str]:
        """シート名の置換結果を Excel の制約（31文字・禁止文字・重複不可）に適合させる。"""
        out: dict[str, str] = {}
        used = set(st.sheet_names.values())
        for seg in job.segments:
            ref = seg.handler_ref
            if not isinstance(ref, Ref) or ref.kind != "sheetname" or not by_seg.get(seg.id):
                continue
            new = apply_to_text(seg.text, by_seg[seg.id])
            new = re.sub(r"[\[\]:*?/\\]", "＊", new).strip("'") or "Sheet"
            new = new[:31]
            base, i = new, 2
            while new in used and new != seg.text:
                new = f"{base[:28]}({i})"
                i += 1
            used.add(new)
            for f in by_seg[seg.id]:
                if f.start == 0 and f.end == len(seg.text):
                    out[f.text] = new
                    f.replacement = new
        return out

    # ------------------------------------------------------------ open check
    def open_check(self, path: str) -> Optional[str]:
        try:
            with zipfile.ZipFile(path) as zf:
                bad = zf.testzip()
                if bad:
                    return f"ZIP構造が破損しています（{bad}）"
                for n in zf.namelist():
                    if n.lower().endswith(XML_EXT):
                        parse_xml(zf.read(n))
        except Exception as e:
            return f"Officeファイルとして開けません（{type(e).__name__}）"
        ext = path.lower().rsplit(".", 1)[-1]
        try:  # 利用可能なら各ライブラリでも読み込めるか確認（任意）
            if ext == "xlsx":
                import openpyxl
                openpyxl.load_workbook(path, read_only=True).close()
            elif ext == "docx":
                import docx
                docx.Document(path)
            elif ext == "pptx":
                import pptx
                pptx.Presentation(path)
        except ImportError:
            pass
        except Exception as e:
            return f"{ext}として読み込めません（{type(e).__name__}）"
        return None


def _prev_col(col: str) -> str:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    n -= 1
    if n <= 0:
        return ""
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell_text(tc) -> str:
    return "".join(t.text or "" for t in tc.iter() if local(t.tag) == "t")


def _with_sheet(fs: list[Finding], sheet_repl: dict[str, str]) -> list[Finding]:
    if not sheet_repl:
        return fs
    for f in fs:
        if f.text in sheet_repl:
            f.replacement = sheet_repl[f.text]
    return fs


def _apply_group(nodes: list, fs: list[Finding], sheet_repl: dict) -> None:
    """段落内で複数ランに分かれたテキストに、連結テキスト上の置換を書き戻す。

    置換文字列は開始位置を含むランに入れ、範囲内の後続ランからは該当文字を削除する
    （書式は開始ランのものを継承）。
    """
    fs = _with_sheet(fs, sheet_repl)
    texts = [n.text or "" for n in nodes]
    offsets = []
    pos = 0
    for t in texts:
        offsets.append(pos)
        pos += len(t)
    for f in sorted((f for f in fs if f.selected), key=lambda f: f.start, reverse=True):
        s, e = f.start, f.end
        i = _node_at(offsets, texts, s)
        j = _node_at(offsets, texts, max(s, e - 1))
        a = s - offsets[i]
        b = e - offsets[j]
        if i == j:
            texts[i] = texts[i][:a] + f.replacement + texts[i][b:]
        else:
            texts[i] = texts[i][:a] + f.replacement
            for k in range(i + 1, j):
                texts[k] = ""
            texts[j] = texts[j][b:]
    for n, t in zip(nodes, texts):
        n.text = t
        if t != t.strip() and local(n.tag) in ("t", "delText") and n.tag.startswith(
                "{http://schemas.openxmlformats.org/wordprocessingml"):
            n.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _node_at(offsets, texts, pos) -> int:
    for idx in range(len(offsets) - 1, -1, -1):
        if offsets[idx] <= pos and (pos < offsets[idx] + len(texts[idx]) or idx == len(offsets) - 1):
            return idx
    return 0
