"""プレビュー表示：変更前／変更後を並べて（または変更後のみ）表示する。

- 表示内容は secmask.preview（画面非依存の表示モデル）から組み立てる
- マスキングされる箇所は「黄色の背景＋太字＋下線」、対象外で残る箇所は「灰色の背景＋斜体」
  （色だけに頼らず、太字・下線・斜体でも区別できるようにしている）
- 変更箇所をクリックすると、確認画面の一覧で該当行を選択する
- PDF は実際に墨消しを適用したページ画像を表示する
"""
from __future__ import annotations

import html
import zlib

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QPixmap, QTextDocument
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QHBoxLayout, QLabel, QScrollArea, QSizePolicy,
                               QSplitter, QStackedWidget, QTextBrowser, QVBoxLayout, QWidget)

from .. import preview as pv
from . import widgets as W
from .theme import MONO_FAMILIES
from .widgets import button, muted, pill

MASK_LEGEND = "マスキングされる（太字・下線）"
KEEP_LEGEND = "対象外のまま残る（斜体）"


def _e(s: str) -> str:
    return html.escape(s)


class _Renderer:
    def __init__(self, after: bool, browser: QTextBrowser):
        self.after = after
        self.browser = browser
        self.p = W.PAL
        self.img_n = 0

    def piece(self, pc: pv.Piece) -> str:
        f = pc.finding
        if f is None:
            return _e(pc.text).replace("\n", "<br>")
        anchor = f'<a name="f{f.id}"></a>'
        if f.selected:
            text = (f.replacement if self.after else pc.text) or ("（削除）" if self.after else pc.text)
            style = f"background-color:{self.p.mark_mask_bg}; color:{'#000000' if self.p.shadow else self.p.text}; font-weight:700; text-decoration:underline;"
        else:
            text = pc.text
            style = f"background-color:{self.p.mark_keep_bg}; color:{'#1f2937' if self.p.shadow else self.p.text}; font-style:italic; text-decoration:none;"
        return f'{anchor}<a href="f:{f.id}" style="{style}">{_e(text).replace(chr(10), "<br>")}</a>'

    def pieces(self, pcs) -> str:
        return "".join(self.piece(x) for x in pcs)

    def image(self, data: bytes, width: int = 520) -> str:
        img = QImage.fromData(data)
        if img.isNull():
            return "<p>（画像を表示できません）</p>"
        self.img_n += 1
        url = QUrl(f"img://{id(self)}/{self.img_n}")
        self.browser.document().addResource(QTextDocument.ImageResource, url, img)
        w = min(width, img.width())
        return f'<img src="{url.toString()}" width="{w}">'

    def render(self, doc: pv.PreviewDoc) -> str:
        p = self.p
        out = [f"<html><body style='color:{p.text};'>"]
        if doc.note:
            out.append(f"<p style='color:{p.muted}'>{_e(doc.note)}</p>")
        for sec in doc.sections:
            if any(b.kind == "pdfpage" for b in sec.blocks):
                continue
            out.append(f"<p style='margin-top:14px; margin-bottom:4px; color:{p.muted}; font-weight:700;'>{_e(sec.title)}</p>")
            code_rows = []
            for b in sec.blocks:
                if b.kind != "code" and code_rows:
                    out.append(self._code(code_rows))
                    code_rows = []
                if b.kind == "code":
                    code_rows.append(b)
                elif b.kind == "para":
                    out.append(f"<p style='margin:2px 0 8px 0; line-height:150%;'>{self.pieces(b.pieces) or '&nbsp;'}</p>")
                elif b.kind == "kv":
                    out.append(f"<p style='margin:2px 0 6px 0;'><span style='color:{p.muted}'>{_e(b.label)}：</span>{self.pieces(b.pieces)}</p>")
                elif b.kind == "table":
                    out.append(self._table(b))
                elif b.kind == "image":
                    data = b.image[1] if self.after else b.image[0]
                    out.append(f"<p>{self.image(data)}<br><span style='color:{p.muted}'>{_e(b.label)}</span></p>")
            if code_rows:
                out.append(self._code(code_rows))
        out.append("</body></html>")
        return "".join(out)

    def _code(self, rows) -> str:
        p = self.p
        body = "".join(
            f"<tr><td style='color:{p.muted}; padding-right:10px;' align='right'>{_e(r.label)}</td>"
            f"<td style='white-space:pre-wrap;'>{self.pieces(r.pieces) or '&nbsp;'}</td></tr>" for r in rows)
        return f"<table cellspacing='0' cellpadding='1' style='font-family:{MONO_FAMILIES};'>{body}</table>"

    def _table(self, b: pv.Block) -> str:
        p = self.p
        cells_html = []
        if b.label:  # Excel の列記号
            cells_html.append("<tr>" + "".join(f"<td style='background-color:{p.surface2}; color:{p.muted};' align='center'>{_e(c)}</td>"
                                               for c in b.label.split(",")) + "</tr>")
        for i, row in enumerate(b.rows):
            tds = []
            for cell in row:
                bold = "font-weight:700;" if (i == 0 and b.header) else ""
                tds.append(f"<td style='border:1px solid {p.border}; {bold}' valign='top'>{self.pieces(cell) or '&nbsp;'}</td>")
            cells_html.append("<tr>" + "".join(tds) + "</tr>")
        return (f"<table cellspacing='0' cellpadding='5' border='1' style='border-collapse:collapse; border-color:{p.border}; "
                f"margin-bottom:10px;'>{''.join(cells_html)}</table>")


class _ImagePane(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.lbl = QLabel()
        self.lbl.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setWidget(self.lbl)
        self._pm = None

    def set_png(self, data: bytes):
        self._pm = QPixmap.fromImage(QImage.fromData(data))
        self._fit()

    def _fit(self):
        if self._pm and not self._pm.isNull():
            w = max(200, self.viewport().width() - 16)
            pm = self._pm.scaledToWidth(w, Qt.SmoothTransformation)
            self.lbl.setPixmap(pm)
            self.lbl.setMinimumHeight(pm.height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()


class PreviewWidget(QWidget):
    finding_clicked = Signal(int)
    expand_requested = Signal()

    def __init__(self, job=None, compact: bool = True):
        super().__init__()
        self.job = job
        self.fj = None
        self.doc = None
        self._pdf_cache: dict = {}
        self._pending_scroll = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.title = QLabel("")
        self.title.setProperty("role", "h2")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        top.addWidget(self.title, 1)
        self.seg_both = button("並べて比較", kind="seg", icon="columns", tip="変更前と変更後を左右に並べて表示")
        self.seg_after = button("変更後のみ", kind="seg", icon="eye", tip="保存されるファイルの内容だけを表示")
        self.mode = QButtonGroup(self)
        for b in (self.seg_both, self.seg_after):
            b.setCheckable(True)
            self.mode.addButton(b)
            top.addWidget(b)
        self.seg_both.setChecked(True)
        self.btn_expand = button("大きく表示", kind="ghost", icon="expand", tip="プレビューを大きな画面で開きます")
        self.btn_expand.setVisible(compact)
        top.addWidget(self.btn_expand)
        lay.addLayout(top)
        leg = QHBoxLayout()
        self.lg_mask = pill(MASK_LEGEND, "warn")
        self.lg_keep = pill(KEEP_LEGEND, "muted")
        self.info = muted("", small=True)
        leg.addWidget(self.lg_mask)
        leg.addWidget(self.lg_keep)
        leg.addWidget(self.info, 1)
        lay.addLayout(leg)

        self.stack = QStackedWidget()
        # テキスト系
        tw = QWidget()
        tl = QVBoxLayout(tw)
        tl.setContentsMargins(0, 0, 0, 0)
        self.split = QSplitter(Qt.Horizontal)
        self.before = self._browser("変更前のプレビュー")
        self.after = self._browser("変更後のプレビュー")
        self.lb_before = self._pane(self.before, "変更前")
        self.lb_after = self._pane(self.after, "変更後（保存される内容）")
        self.split.addWidget(self.lb_before)
        self.split.addWidget(self.lb_after)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 1)
        tl.addWidget(self.split)
        self.stack.addWidget(tw)
        # PDF
        pw = QWidget()
        pl = QVBoxLayout(pw)
        pl.setContentsMargins(0, 0, 0, 0)
        nav = QHBoxLayout()
        self.btn_prev = button("前のページ", icon="arrow_left")
        self.cmb_page = QComboBox()
        self.cmb_page.setAccessibleName("ページ")
        self.btn_next = button("次のページ", icon="arrow_right")
        nav.addWidget(self.btn_prev)
        nav.addWidget(self.cmb_page)
        nav.addWidget(self.btn_next)
        self.pdf_note = muted("", small=True)
        nav.addWidget(self.pdf_note, 1)
        pl.addLayout(nav)
        vs = QSplitter(Qt.Vertical)
        self.psplit = QSplitter(Qt.Horizontal)
        self.img_before = _ImagePane()
        self.img_after = _ImagePane()
        self.img_before.setAccessibleName("変更前のページ画像")
        self.img_after.setAccessibleName("変更後のページ画像（墨消し適用後）")
        self.pb_before = self._pane(self.img_before, "変更前")
        self.pb_after = self._pane(self.img_after, "変更後（実際に墨消しを適用した結果）")
        self.psplit.addWidget(self.pb_before)
        self.psplit.addWidget(self.pb_after)
        self.psplit.setStretchFactor(0, 1)
        self.psplit.setStretchFactor(1, 1)
        vs.addWidget(self.psplit)
        self.pdf_extra = self._browser("注釈・フォーム・メタデータのプレビュー")
        vs.addWidget(self.pdf_extra)
        vs.setSizes([700, 160])
        pl.addWidget(vs, 1)
        self.stack.addWidget(pw)
        # 空
        self.empty = muted("一覧で項目を選ぶと、そのファイルのプレビューを表示します。")
        self.empty.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(self.empty)
        lay.addWidget(self.stack, 1)
        self.stack.setCurrentWidget(self.empty)

        self.mode.buttonClicked.connect(lambda *_: self._apply_mode())
        self.btn_expand.clicked.connect(self.expand_requested.emit)
        self.btn_prev.clicked.connect(lambda: self.cmb_page.setCurrentIndex(max(0, self.cmb_page.currentIndex() - 1)))
        self.btn_next.clicked.connect(lambda: self.cmb_page.setCurrentIndex(min(self.cmb_page.count() - 1, self.cmb_page.currentIndex() + 1)))
        self.cmb_page.currentIndexChanged.connect(lambda *_: self._render_pdf_page())
        self._sync_guard = False
        self.before.verticalScrollBar().valueChanged.connect(lambda v: self._sync(self.before, self.after))
        self.after.verticalScrollBar().valueChanged.connect(lambda v: self._sync(self.after, self.before))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._do_refresh)

    def _browser(self, name: str) -> QTextBrowser:
        b = QTextBrowser()
        b.setOpenLinks(False)
        b.setAccessibleName(name)
        b.anchorClicked.connect(self._clicked)
        return b

    def _pane(self, w, title: str) -> QWidget:
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        lbl = QLabel(title)
        lbl.setProperty("role", "small")
        v.addWidget(lbl)
        v.addWidget(w, 1)
        return box

    # ------------------------------------------------------------
    def set_job(self, job):
        self.job = job
        self.fj = None
        self._pdf_cache.clear()
        self.stack.setCurrentWidget(self.empty)

    def show_file(self, fj, scroll_to: int | None = None):
        if fj is None:
            return
        changed = fj is not self.fj
        self.fj = fj
        self._pending_scroll = scroll_to
        if changed:
            self._do_refresh()
        elif scroll_to is not None:
            self.scroll_to(scroll_to)

    def refresh(self):
        """選択状態の変更後に呼ぶ（連続操作に備えて少し待ってから再描画）。"""
        if self.fj is not None:
            self._timer.start()

    def _do_refresh(self):
        fj = self.fj
        if fj is None or self.job is None:
            return
        self.title.setText(fj.display_name)
        self.doc = pv.build(self.job, fj)
        n = pv.change_count(self.doc)
        self.info.setText(f"置き換わる箇所：{n}")
        if self.doc.pdf_pages:
            self.stack.setCurrentIndex(1)
            self.cmb_page.blockSignals(True)
            cur = self.cmb_page.currentIndex()
            self.cmb_page.clear()
            for i in range(self.doc.pdf_pages):
                self.cmb_page.addItem(f"{i + 1} / {self.doc.pdf_pages} ページ")
            self.cmb_page.setCurrentIndex(cur if 0 <= cur < self.doc.pdf_pages else 0)
            self.cmb_page.blockSignals(False)
            self._render_pdf_page()
            self.pdf_extra.setHtml(_Renderer(True, self.pdf_extra).render(self.doc))
        else:
            self.stack.setCurrentIndex(0)
            sb_b, sb_a = self.before.verticalScrollBar().value(), self.after.verticalScrollBar().value()
            self.before.setHtml(_Renderer(False, self.before).render(self.doc))
            self.after.setHtml(_Renderer(True, self.after).render(self.doc))
            if self._pending_scroll is None:
                self.before.verticalScrollBar().setValue(sb_b)
                self.after.verticalScrollBar().setValue(sb_a)
        self._apply_mode()
        if self._pending_scroll is not None:
            QTimer.singleShot(0, lambda fid=self._pending_scroll: self.scroll_to(fid))
            self._pending_scroll = None

    def _render_pdf_page(self):
        if not self.fj or not self.doc or not self.doc.pdf_pages:
            return
        pno = max(0, self.cmb_page.currentIndex())
        sig = zlib.crc32(repr(sorted((f.id, f.selected, f.replacement) for f in self.fj.findings)).encode())
        key = (id(self.fj), pno, sig)
        if key not in self._pdf_cache:
            try:
                self._pdf_cache[key] = pv.pdf_page_images(self.job, self.fj, pno)
            except Exception as e:
                self.pdf_note.setText(f"このページは表示できません（{type(e).__name__}）")
                return
        before, after, failed = self._pdf_cache[key]
        self.img_before.set_png(before)
        self.img_after.set_png(after)
        self.pdf_note.setText(f"位置を特定できず墨消しできない箇所が {failed} 件あります" if failed else "")
        self.btn_prev.setEnabled(pno > 0)
        self.btn_next.setEnabled(pno < self.doc.pdf_pages - 1)

    def _apply_mode(self):
        both = self.seg_both.isChecked()
        self.lb_before.setVisible(both)
        self.pb_before.setVisible(both)
        for sp in (self.split, self.psplit):  # 左右を同じ幅に
            total = max(2, sp.width())
            sp.setSizes([total // 2, total // 2] if both else [0, total])

    def scroll_to(self, fid: int):
        if self.doc and self.doc.pdf_pages:
            f = next((x for x in self.fj.findings if x.id == fid), None)
            if f is not None and f.location is not None and f.location.page:
                self.cmb_page.setCurrentIndex(f.location.page - 1)
            return
        self.before.scrollToAnchor(f"f{fid}")
        self.after.scrollToAnchor(f"f{fid}")

    def _clicked(self, url: QUrl):
        s = url.toString()
        if s.startswith("f:"):
            try:
                self.finding_clicked.emit(int(s[2:]))
            except ValueError:
                pass

    def _sync(self, src: QTextBrowser, dst: QTextBrowser):
        if self._sync_guard or not dst.isVisible():
            return
        self._sync_guard = True
        a, b = src.verticalScrollBar(), dst.verticalScrollBar()
        ratio = a.value() / a.maximum() if a.maximum() else 0
        b.setValue(int(ratio * b.maximum()))
        self._sync_guard = False


class PreviewDialog(QDialog):
    """プレビューを大きな画面で表示（ファイルを切り替え可能）。"""

    def __init__(self, parent, job, fj=None, scroll_to=None):
        super().__init__(parent)
        self.setWindowTitle("プレビュー")
        self.job = job
        scr = parent.screen().availableGeometry() if parent and parent.screen() else None
        if scr:
            self.resize(int(scr.width() * 0.9), int(scr.height() * 0.88))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        row = QHBoxLayout()
        row.addWidget(QLabel("ファイル："))
        self.files = QComboBox()
        self.files.setAccessibleName("プレビューするファイル")
        targets = [f for f in job.files if f.doc_state is not None]
        for f in targets:
            self.files.addItem(f.display_name, f.display_name)
        row.addWidget(self.files, 1)
        close = button("閉じる", icon="x")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.view = PreviewWidget(job, compact=False)
        lay.addWidget(self.view, 1)
        self._targets = {f.display_name: f for f in targets}
        self.files.currentIndexChanged.connect(lambda *_: self.view.show_file(self._targets.get(self.files.currentData())))
        if fj is not None and fj.display_name in self._targets:
            self.files.setCurrentIndex(self.files.findData(fj.display_name))
        self.view.show_file(self._targets.get(self.files.currentData()), scroll_to)
