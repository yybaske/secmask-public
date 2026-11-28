"""プレビュー用の表示モデル（画面に依存しない）。

マスキング結果をファイルに書き出さずに、現在の選択状態から「変更前／変更後」を組み立てる。
形式ごとに元の構造に近い形で表す:
  テキスト系 … 行番号つきの本文        CSV       … 表
  Excel      … シートごとの表（セル配置） Word      … 本文・表・ヘッダー/フッター・コメント等
  PowerPoint … スライドごと＋ノート       PDF       … ページ画像（実際に墨消しを適用した結果）
  画像       … OCR で検出した箇所を塗りつぶした画像
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .core.models import FileJob, Finding, Segment

MAX_LINES = 5000
MAX_TABLE_ROWS = 400
MAX_TABLE_COLS = 40


@dataclass
class Piece:
    text: str
    finding: Optional[Finding] = None


@dataclass
class Block:
    kind: str                         # para / code / table / image / pdfpage / kv / note
    pieces: list = field(default_factory=list)       # para / code / kv
    rows: list = field(default_factory=list)         # table: [[ [Piece] ]]
    header: bool = False                             # table: 1行目が見出し
    label: str = ""                                  # kv のラベル、code の行番号、image の説明
    image: tuple = ()                                # (before_png, after_png)
    page: int = -1                                   # pdfpage


@dataclass
class Section:
    title: str
    blocks: list = field(default_factory=list)


@dataclass
class PreviewDoc:
    file: str
    fmt: str
    sections: list = field(default_factory=list)
    pdf_pages: int = 0
    note: str = ""


def pieces_of(seg: Segment, findings: list[Finding]) -> list[Piece]:
    """セグメントのテキストを、検出結果の位置で区切る（対象外の検出も印を付けて表示するため含める）。"""
    text = seg.text
    out, pos = [], 0
    for f in sorted(findings, key=lambda f: f.start):
        if f.start < pos:
            continue
        if f.start > pos:
            out.append(Piece(text[pos:f.start]))
        out.append(Piece(text[f.start:f.end], f))
        pos = f.end
    if pos < len(text):
        out.append(Piece(text[pos:]))
    return out


def split_lines(pieces: list[Piece]) -> list[list[Piece]]:
    lines: list[list[Piece]] = [[]]
    for p in pieces:
        if p.finding is not None:
            lines[-1].append(p)
            continue
        parts = p.text.split("\n")
        for i, part in enumerate(parts):
            if i:
                lines.append([])
            if part:
                lines[-1].append(Piece(part.rstrip("\r")))
    return lines


def _col_index(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def build(job, fj: FileJob) -> PreviewDoc:
    from .handlers.registry import handler_for
    doc = PreviewDoc(file=fj.display_name, fmt=fj.fmt)
    if fj.doc_state is None or not fj.segments:
        doc.note = fj.error or "このファイルはプレビューできません。"
        return doc
    by_seg: dict[int, list[Finding]] = {}
    for f in fj.findings:
        by_seg.setdefault(f.segment_id, []).append(f)
    h = handler_for(fj.path)
    name = h.name if h else ""
    if name == "text":
        _text(doc, fj, by_seg)
    elif name == "csv":
        _csv(doc, fj, by_seg)
    elif name == "ooxml":
        _ooxml(doc, fj, by_seg)
    elif name == "pdf":
        _pdf(doc, fj, by_seg, h)
    _meta(doc, fj, by_seg)
    return doc


# ------------------------------------------------------------------ 形式別
def _text(doc, fj, by_seg):
    seg = next(s for s in fj.segments if s.kind != "filename")
    lines = split_lines(pieces_of(seg, by_seg.get(seg.id, [])))
    sec = Section("本文")
    for i, ln in enumerate(lines[:MAX_LINES], start=1):
        sec.blocks.append(Block("code", pieces=ln, label=str(i)))
    if len(lines) > MAX_LINES:
        doc.note = f"先頭 {MAX_LINES:,} 行を表示しています（全 {len(lines):,} 行）。"
    doc.sections.append(sec)


def _csv(doc, fj, by_seg):
    cells = {}
    for s in fj.segments:
        if isinstance(s.handler_ref, tuple):
            cells[s.handler_ref] = pieces_of(s, by_seg.get(s.id, []))
    st = fj.doc_state
    rows = []
    for r, row in enumerate(st.rows[:MAX_TABLE_ROWS]):
        rows.append([cells.get((r, c), [Piece(v)]) for c, v in enumerate(row[:MAX_TABLE_COLS])])
    doc.sections.append(Section("表", [Block("table", rows=rows, header=True)]))
    if len(st.rows) > MAX_TABLE_ROWS:
        doc.note = f"先頭 {MAX_TABLE_ROWS} 行を表示しています（全 {len(st.rows):,} 行）。"


def _order_map(root) -> tuple[dict, list]:
    """要素→文書内の順番。lxml の要素オブジェクトは参照が切れると id が変わるため、一覧を保持して返す。"""
    alive = list(root.iter())
    return {id(el): i for i, el in enumerate(alive)}, alive


def _ooxml(doc, fj, by_seg):
    from .handlers.ooxml import Ref, local
    st = fj.doc_state
    segs_by_part: dict[str, list[Segment]] = {}
    for s in fj.segments:
        ref = s.handler_ref
        if isinstance(ref, Ref):
            segs_by_part.setdefault(ref.part, []).append(s)
    used: set[int] = set()

    if st.kind == "xlsx":
        segmap = fj.segment_map()
        for part, sname in st.sheet_names.items():
            cells = st.sheet_cells.get(part, [])
            if not cells:
                continue
            grid: dict[tuple, list[Piece]] = {}
            max_r = max_c = 0
            min_r = min(r for _, _, r, _ in cells)
            for ref, col, row, src in cells:
                c = _col_index(col)
                if row - min_r >= MAX_TABLE_ROWS or c >= MAX_TABLE_COLS:
                    continue
                sid = st.cell_seg.get((part, ref))
                if sid is None and src[0] == "ss":
                    sid = st.ss_seg.get(src[1])
                if sid is not None and sid in segmap:
                    grid[(row, c)] = pieces_of(segmap[sid], by_seg.get(sid, []))
                    used.add(sid)
                else:
                    grid[(row, c)] = [Piece(str(src[1]) if src[0] == "val" else "")]
                max_r, max_c = max(max_r, row), max(max_c, c)
            min_c = min(c for _, c in grid) if grid else 0
            rows = []
            for r in range(min_r, max_r + 1):
                rows.append([grid.get((r, c), []) for c in range(min_c, max_c + 1)])
            title = f"シート「{_sheet_display(fj, part, sname, by_seg)}」"
            doc.sections.append(Section(title, [Block("table", rows=rows, header=True,
                                                      label=",".join(_col_letter(c) for c in range(min_c, max_c + 1)))]))
        # 数式は値の表示とは別に一覧
        formulas = [s for s in fj.segments if s.location.element == "数式" and by_seg.get(s.id)]
        if formulas:
            sec = Section("数式")
            for s in formulas:
                sec.blocks.append(Block("kv", label=f"{s.location.sheet} {s.location.cell}", pieces=pieces_of(s, by_seg.get(s.id, []))))
                used.add(s.id)
            doc.sections.append(sec)
        for s in fj.segments:
            if s.location.element == "数式":
                used.add(s.id)

    elif st.kind in ("docx", "pptx"):
        if st.kind == "docx":
            order = [("word/document.xml", "本文")]
        else:
            slides = sorted({(s.location.page or 0, p) for p, ss in segs_by_part.items()
                             if p.startswith("ppt/slides/") and "_rels" not in p for s in ss[:1]})
            order = [(p, f"スライド {n}") for n, p in slides]
            for n, p in slides:
                notes = [q for q, ss in segs_by_part.items() if q.startswith("ppt/notesSlides/") and "_rels" not in q
                         and ss and ss[0].location.page == n]
                for q in notes:
                    order.append((q, f"スライド {n} のノート"))
        for part, title in order:
            ss = segs_by_part.get(part, [])
            if not ss:
                continue
            sec = Section(title + ("（非表示）" if _hidden_slide(st, part) else ""))
            _flow(sec, ss, st.roots.get(part), by_seg, used)
            doc.sections.append(sec)

    # 画像（OCR で検出された箇所の塗りつぶし）
    from .handlers import ocr as ocrmod
    for s in fj.segments:
        ref = s.handler_ref
        if isinstance(ref, Ref) and ref.kind == "ocr":
            used.add(s.id)
            fs = [f for f in by_seg.get(s.id, []) if f.selected]
            before = st.data.get(ref.part, b"")
            after = ocrmod.blackout(before, ref.ocr, [(f.start, f.end) for f in fs]) if fs else None
            doc.sections.append(Section(f"画像 {ref.part.rsplit('/', 1)[-1]}",
                                        [Block("image", image=(before, after or before),
                                               label=f"OCRで検出：{len(by_seg.get(s.id, []))} 件")]))

    # その他の要素（ヘッダー・フッター・コメント・脚注・図形・ノート以外・プロパティ等）
    groups: dict[str, list[Segment]] = {}
    for s in fj.segments:
        if s.id in used or s.kind == "filename":
            continue
        if not isinstance(s.handler_ref, Ref):
            continue
        groups.setdefault(s.location.element or s.location.part, []).append(s)
    for title, ss in groups.items():
        if any(by_seg.get(s.id) for s in ss):  # 変更のない付随要素（マスター・設定等）は省略
            sec = Section(title)
            part_roots = {s.handler_ref.part: st.roots.get(s.handler_ref.part) for s in ss}
            for part, root in part_roots.items():
                _flow(sec, [s for s in ss if s.handler_ref.part == part], root, by_seg, used)
            doc.sections.append(sec)


def _hidden_slide(st, part) -> bool:
    return part.startswith("ppt/slides/") and b'show="0"' in st.data.get(part, b"")[:3000]


def _sheet_display(fj, part, sname, by_seg) -> str:
    for s in fj.segments:
        if s.kind == "sheetname" and s.text == sname and by_seg.get(s.id):
            fs = [f for f in by_seg[s.id] if f.selected]
            if fs:
                from .core.masking import apply_to_text
                return f"{sname}」→「{apply_to_text(sname, fs)}"
    return sname


def _flow(sec: Section, segs: list[Segment], root, by_seg, used: set) -> None:
    """段落を文書順に並べ、表の中の段落は表としてまとめる。"""
    from .handlers.ooxml import local
    om, _alive = _order_map(root) if root is not None else ({}, [])

    def pos(s):
        ref = s.handler_ref
        el = ref.elem if ref.elem is not None else (ref.nodes[0] if ref.nodes else None)
        return om.get(id(el), 10 ** 9) if el is not None else 10 ** 9

    def cell_info(s):
        el = s.handler_ref.elem
        if el is None or s.handler_ref.kind != "group":
            return None
        tc = el.getparent()
        while tc is not None and local(tc.tag) != "tc":
            tc = tc.getparent()
        if tc is None:
            return None
        tr = tc.getparent()
        tbl = tr.getparent() if tr is not None else None
        if tbl is None:
            return None
        rows = [r for r in tbl if local(r.tag) == "tr"]
        cells = [c for c in tr if local(c.tag) == "tc"]
        return om.get(id(tbl), -1), rows.index(tr) if tr in rows else 0, cells.index(tc) if tc in cells else 0

    cur_tbl, grid = None, {}

    def flush():
        nonlocal cur_tbl, grid
        if cur_tbl is not None and grid:
            nr = max(r for r, _ in grid) + 1
            nc = max(c for _, c in grid) + 1
            rows = [[grid.get((r, c), []) for c in range(nc)] for r in range(nr)]
            sec.blocks.append(Block("table", rows=rows, header=True))
        cur_tbl, grid = None, {}

    for s in sorted(segs, key=pos):
        used.add(s.id)
        pcs = pieces_of(s, by_seg.get(s.id, []))
        info = cell_info(s)
        if info:
            tid, r, c = info
            if tid != cur_tbl:
                flush()
                cur_tbl = tid
            if (r, c) in grid:
                grid[(r, c)] = grid[(r, c)] + [Piece("\n")] + pcs
            else:
                grid[(r, c)] = pcs
            continue
        flush()
        if s.kind in ("attr", "sheetname") or s.location.element.startswith("ハイパーリンク"):
            sec.blocks.append(Block("kv", label=_attr_label(s), pieces=pcs))
        else:
            sec.blocks.append(Block("para", pieces=pcs))
    flush()


def _attr_label(s: Segment) -> str:
    ref = s.handler_ref
    a = getattr(ref, "attr", "") or ""
    a = a.rsplit("}", 1)[-1]
    names = {"author": "作成者", "initials": "イニシャル", "descr": "代替テキスト", "title": "タイトル",
             "tooltip": "ツールチップ", "Target": "リンク先", "name": "名前", "userId": "ユーザーID"}
    return names.get(a, a or s.location.element)


def _pdf(doc, fj, by_seg, handler):
    doc.pdf_pages = handler.page_count(fj)
    sec = Section("ページ")
    for p in range(doc.pdf_pages):
        sec.blocks.append(Block("pdfpage", page=p))
    doc.sections.append(sec)
    other = [s for s in fj.segments if getattr(s.handler_ref, "kind", "") in ("annot", "widget", "link", "meta")]
    if other:
        sec2 = Section("注釈・フォーム・リンク・メタデータ")
        for s in other:
            sec2.blocks.append(Block("kv", label=s.location.element, pieces=pieces_of(s, by_seg.get(s.id, []))))
        doc.sections.append(sec2)


def _meta(doc, fj, by_seg):
    s = next((s for s in fj.segments if s.kind == "filename"), None)
    if s is not None:
        doc.sections.insert(0, Section("ファイル名", [Block("kv", label="ファイル名", pieces=pieces_of(s, by_seg.get(s.id, [])))]))


def pdf_page_images(job, fj, pno: int, zoom: float = 1.3):
    from .handlers.registry import handler_for
    by_seg: dict[int, list[Finding]] = {}
    for f in fj.findings:
        if f.selected:
            by_seg.setdefault(f.segment_id, []).append(f)
    return handler_for(fj.path).preview_page(fj, by_seg, pno, zoom)


def _col_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def change_count(doc: PreviewDoc) -> int:
    n = 0
    for sec in doc.sections:
        for b in sec.blocks:
            for p in b.pieces:
                n += bool(p.finding and p.finding.selected)
            for row in b.rows:
                for cell in row:
                    n += sum(1 for p in cell if p.finding and p.finding.selected)
    return n
