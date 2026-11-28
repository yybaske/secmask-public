"""シンプルな棒グラフ（v1.5.0・ダッシュボード用）。

- 外部ライブラリを使わず QPainter で描画（テーマ・高コントラスト・画面拡大率に追従）。
- 色だけに頼らず、棒の横・上に数値を文字で表示する。
- マウスを重ねる／矢印キーで選ぶと、項目名と値をツールチップと読み上げ用の説明で示す。
- Enter / ダブルクリックで項目を選ぶと activated(index) を出す（ドリルダウン用）。
- 同じ数値は ChartCard の「表で見る」で一覧でも確認できる。
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QSizePolicy, QTableWidget, QTableWidgetItem, QToolTip,
                               QVBoxLayout, QHBoxLayout, QWidget)

from . import widgets as W


def fmt_num(v) -> str:
    if isinstance(v, float) and not v.is_integer():
        return f"{v:,.1f}"
    return f"{int(v):,}"


class BarChart(QWidget):
    activated = Signal(int)

    def __init__(self, title: str, horizontal: bool = False, unit: str = "", empty_text: str = "データがありません"):
        super().__init__()
        self.title, self.horizontal, self.unit, self.empty_text = title, horizontal, unit, empty_text
        self.items: list[tuple[str, float]] = []
        self.sel = -1
        self._rects: list[QRectF] = []
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setAccessibleName(title)

    def set_data(self, items: list[tuple[str, float]]) -> None:
        self.items = list(items)
        self.sel = -1
        if self.horizontal:
            fm = QFontMetrics(self.font())
            self.setMinimumHeight(max(120, len(self.items) * (fm.height() + 10) + 24))
        total = sum(v for _, v in self.items)
        self.setAccessibleDescription(f"{self.title}：{len(self.items)} 項目、合計 {fmt_num(total)}{self.unit}。"
                                      "矢印キーで項目を選ぶと値を読み上げます。" if self.items else self.empty_text)
        self.update()

    # ------------------------------------------------------------ 描画
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = W.PAL
        fm = QFontMetrics(self.font())
        r = self.rect().adjusted(8, 8, -8, -8)
        self._rects = []
        if not self.items or not any(v for _, v in self.items):
            p.setPen(QColor(pal.muted))
            p.drawText(r, Qt.AlignCenter | Qt.TextWordWrap, self.empty_text)
            return
        vmax = max(v for _, v in self.items) or 1
        bar = QColor(pal.primary)
        sel = QColor(pal.focus)
        text = QColor(pal.text)
        grid = QColor(pal.border)
        if self.horizontal:
            label_w = min(int(r.width() * 0.38), max(fm.horizontalAdvance(lbl) for lbl, _ in self.items) + 8)
            val_w = max(fm.horizontalAdvance(fmt_num(v) + self.unit) for _, v in self.items) + 8
            row_h = max(fm.height() + 8, min(34, r.height() / max(1, len(self.items))))
            avail = max(10, r.width() - label_w - val_w)
            for i, (lbl, v) in enumerate(self.items):
                y = r.top() + i * row_h
                p.setPen(text)
                el = fm.elidedText(lbl, Qt.ElideRight, label_w - 6)
                p.drawText(QRectF(r.left(), y, label_w - 6, row_h), Qt.AlignVCenter | Qt.AlignRight, el)
                w = avail * (v / vmax)
                br = QRectF(r.left() + label_w, y + 3, max(2, w), row_h - 6)
                p.fillRect(br, sel if i == self.sel else bar)
                p.drawText(QRectF(br.right() + 4, y, val_w, row_h), Qt.AlignVCenter | Qt.AlignLeft, fmt_num(v) + self.unit)
                self._rects.append(QRectF(r.left(), y, r.width(), row_h))
        else:
            n = len(self.items)
            base = r.bottom() - fm.height() - 6
            top = r.top() + fm.height() + 4
            p.setPen(QPen(grid, 1))
            p.drawLine(r.left(), int(base), r.right(), int(base))
            slot = r.width() / n
            bw = max(3, min(48, slot * 0.7))
            step = max(1, int((fm.horizontalAdvance("00-00") + 12) / slot) + 1)  # ラベルが重ならない間隔
            for i, (lbl, v) in enumerate(self.items):
                x = r.left() + i * slot + (slot - bw) / 2
                h = (base - top) * (v / vmax)
                br = QRectF(x, base - h, bw, h)
                p.fillRect(br, sel if i == self.sel else bar)
                p.setPen(text)
                if v and (n <= 16 or i == self.sel):
                    p.drawText(QRectF(x - 20, base - h - fm.height() - 2, bw + 40, fm.height()), Qt.AlignCenter, fmt_num(v))
                if i % step == 0 or i == self.sel:
                    short = lbl[5:] if len(lbl) == 10 and lbl[4] == "-" else lbl  # 日付は月-日だけ
                    p.drawText(QRectF(x - slot, base + 3, bw + 2 * slot, fm.height()), Qt.AlignCenter,
                               fm.elidedText(short, Qt.ElideRight, int(bw + 2 * slot)))
                self._rects.append(QRectF(r.left() + i * slot, r.top(), slot, r.height()))
        if self.hasFocus():
            p.setPen(QPen(QColor(pal.focus), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)

    # ------------------------------------------------------------ 操作
    def _index_at(self, pos) -> int:
        for i, rc in enumerate(self._rects):
            if rc.contains(pos):
                return i
        return -1

    def _tip(self, i: int, global_pos: QPoint) -> None:
        if 0 <= i < len(self.items):
            lbl, v = self.items[i]
            msg = f"{lbl}：{fmt_num(v)}{self.unit}"
            QToolTip.showText(global_pos, msg, self)
            self.setAccessibleDescription(msg)

    def mouseMoveEvent(self, e):
        i = self._index_at(e.position())
        if i != self.sel:
            self.sel = i
            self.update()
        self._tip(i, e.globalPosition().toPoint())

    def leaveEvent(self, _):
        self.sel = -1
        self.update()

    def mouseDoubleClickEvent(self, e):
        i = self._index_at(e.position())
        if i >= 0:
            self.activated.emit(i)

    def keyPressEvent(self, e):
        if not self.items:
            return super().keyPressEvent(e)
        fwd = (Qt.Key_Down,) if self.horizontal else (Qt.Key_Right,)
        back = (Qt.Key_Up,) if self.horizontal else (Qt.Key_Left,)
        if e.key() in fwd + (Qt.Key_Right, Qt.Key_Down):
            self.sel = min(len(self.items) - 1, self.sel + 1)
        elif e.key() in back + (Qt.Key_Left, Qt.Key_Up):
            self.sel = max(0, self.sel - 1)
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.sel >= 0:
            self.activated.emit(self.sel)
            return
        else:
            return super().keyPressEvent(e)
        self.update()
        if 0 <= self.sel < len(self._rects):
            c = self._rects[self.sel].center().toPoint()
            self._tip(self.sel, self.mapToGlobal(c))


class ChartCard(W.Card):
    """見出し＋グラフ＋「表で見る」（同じ値の一覧）。"""

    def __init__(self, title: str, columns: list[str], horizontal: bool = False, unit: str = "", note: str = ""):
        super().__init__(shadow=False, margins=14, spacing=6)
        head = QHBoxLayout()
        head.addWidget(W.heading(title, 3), 1)
        self.btn_table = W.button("表で見る", kind="link", tip="グラフの数値を表で表示します", name=f"{title}を表で見る")
        head.addWidget(self.btn_table)
        self.lay.addLayout(head)
        if note:
            self.lay.addWidget(W.muted(note, small=True))
        self.chart = BarChart(title, horizontal, unit)
        self.lay.addWidget(self.chart)
        self.table = QTableWidget(0, len(columns))
        self.table.setHorizontalHeaderLabels(columns)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        self.table.setAccessibleName(f"{title}（表）")
        self.table.setVisible(False)
        self.table.setMaximumHeight(260)
        self.lay.addWidget(self.table)
        self.btn_table.clicked.connect(self._toggle)

    def _toggle(self):
        on = not self.table.isVisible()
        self.table.setVisible(on)
        self.btn_table.setText("表を閉じる" if on else "表で見る")

    def set_rows(self, chart_items: list[tuple[str, float]], rows: list[list]) -> None:
        self.chart.set_data(chart_items)
        fill_table(self.table, rows)


class NumItem(QTableWidgetItem):
    """数値として並べ替える表のセル。"""

    def __init__(self, v):
        super().__init__("" if v is None else (fmt_num(v) if isinstance(v, (int, float)) else str(v)))
        self.v = v
        if isinstance(v, (int, float)):
            self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def __lt__(self, other):
        a, b = self.v, getattr(other, "v", None)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a < b
        return str(a) < str(b)


def fill_table(table: QTableWidget, rows: list[list]) -> None:
    table.setSortingEnabled(False)
    table.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for c, v in enumerate(row):
            table.setItem(i, c, NumItem(v))
    table.setSortingEnabled(True)
