"""共通部品：見出し、ボタン（アイコン付き）、カード、案内バナー、進行ステップ、ドロップ領域、選択カード、件数カード、読み上げ通知。

モーダルなメッセージボックスの多用は操作を中断させ、スクリーンリーダー利用者にも負担が大きいため、
情報・注意は画面内のバナーで伝え、取り消せない操作の確認だけをダイアログにする。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAccessible, QAccessibleEvent, QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton, QRadioButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import icons
from .theme import LIGHT, Palette

PAL: Palette = LIGHT
BANNER_ICON = {"info": "info", "warn": "warn", "danger": "error", "ok": "check"}
BANNER_WORD = {"info": "お知らせ", "warn": "注意", "danger": "エラー", "ok": "完了"}
_ICON_BUTTONS: list = []


def set_palette(p: Palette) -> None:
    global PAL
    PAL = p
    for ref in list(_ICON_BUTTONS):
        try:
            b, name, role = ref
            b.setIcon(icons.icon(name, _icon_color(role)))
        except RuntimeError:
            _ICON_BUTTONS.remove(ref)


def _icon_color(kind: str) -> str:
    return {"primary": PAL.on_primary, "link": PAL.primary, "danger": PAL.danger}.get(kind, PAL.text)


def set_role(w: QWidget, role: str, prop: str = "role") -> QWidget:
    w.setProperty(prop, role)
    w.style().unpolish(w)
    w.style().polish(w)
    return w


REDUCE_EFFECTS = False  # 設定「視覚効果を減らす」


def elevate(w: QWidget, blur: int = 28, dy: int = 4, alpha: int = 22) -> None:
    """カードにやわらかい影を付ける。

    影（QGraphicsDropShadowEffect）は、中身が再描画されるたびにカード全体をぼかし直すため、
    一覧やプレビューなどスクロールする部品を含むカードでは操作が重くなる。そのため
    - 高コントラスト時・「視覚効果を減らす」設定時は付けない
    - スクロールする部品（一覧・表・テキスト表示）を含むカードには付けない（枠線のみ）
    """
    from PySide6.QtWidgets import QAbstractScrollArea
    if not PAL.shadow or REDUCE_EFFECTS or w.findChild(QAbstractScrollArea) is not None:
        w.setGraphicsEffect(None)
        return
    eff = QGraphicsDropShadowEffect(w)
    eff.setBlurRadius(blur)
    eff.setOffset(0, dy)
    eff.setColor(QColor(16, 24, 40, alpha))
    w.setGraphicsEffect(eff)


def heading(text: str, level: int = 1) -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", f"h{level}")
    lbl.setAccessibleName(text)
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.PlainText)
    return lbl


def muted(text: str, small: bool = False) -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "small" if small else "muted")
    lbl.setWordWrap(True)
    return lbl


def pill(text: str, kind: str = "muted") -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", f"pill-{kind}")
    lbl.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return lbl


def button(text: str, kind: str = "", tip: str = "", name: str = "", icon: str = "") -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if tip:
        b.setToolTip(tip)
        b.setAccessibleDescription(tip)
    b.setAccessibleName(name or text.replace("&", "").strip())
    b.setCursor(Qt.PointingHandCursor)
    if icon:
        b.setIcon(icons.icon(icon, _icon_color(kind)))
        b.setIconSize(QSize(18, 18))
        _ICON_BUTTONS.append((b, icon, kind))
    return b


def divider() -> QFrame:
    d = QFrame()
    d.setProperty("role", "divider")
    return d


def announce(widget: QWidget, text: str) -> None:
    """スクリーンリーダーへ状態変化を通知する（ライブリージョン相当）。"""
    widget.setAccessibleName(text)
    try:
        QAccessible.updateAccessibility(QAccessibleEvent(widget, QAccessible.Event.Alert))
        QAccessible.updateAccessibility(QAccessibleEvent(widget, QAccessible.Event.NameChanged))
    except Exception:
        pass


class Card(QFrame):
    """白いカード（角丸・薄い枠・任意で影）。"""

    def __init__(self, shadow: bool = True, margins: int = 20, spacing: int = 12):
        super().__init__()
        self.setProperty("role", "card")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(margins, margins - 4, margins, margins)
        self.lay.setSpacing(spacing)
        if shadow:
            elevate(self)


class Banner(QFrame):
    """画面内に表示する通知。種類は色だけでなくアイコンと「注意」等の語で示す。"""

    closed = Signal()

    def __init__(self):
        super().__init__()
        self.setVisible(False)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(10)
        self.icon = QLabel()
        self.icon.setFixedSize(22, 22)
        self.icon.setAccessibleName("")
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.action = button("", kind="link")
        self.action.setVisible(False)
        self.close_btn = button("閉じる", kind="ghost", tip="この通知を閉じる", name="通知を閉じる")
        self.close_btn.clicked.connect(self.hide_banner)
        lay.addWidget(self.icon, 0, Qt.AlignTop)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.action, 0, Qt.AlignVCenter)
        lay.addWidget(self.close_btn, 0, Qt.AlignVCenter)
        self._cb = None
        self.action.clicked.connect(lambda: self._cb and self._cb())

    def show_message(self, kind: str, text: str, action_text: str = "", action=None) -> None:
        set_role(self, f"banner-{kind}")
        col = {"info": PAL.info, "warn": PAL.warn, "danger": PAL.danger, "ok": PAL.ok}.get(kind, PAL.info)
        self.icon.setPixmap(icons.pixmap(BANNER_ICON.get(kind, "info"), col, 22))
        self.text.setText(f"<b>{BANNER_WORD.get(kind, '')}</b>　{_esc(text)}")
        self.text.setAccessibleName(f"{BANNER_WORD.get(kind, '')}：{text}")
        self.action.setVisible(bool(action_text))
        self.action.setText(action_text)
        self.action.setAccessibleName(action_text)
        self._cb = action
        self.setVisible(True)
        announce(self.text, f"{BANNER_WORD.get(kind, '')}：{text}")

    def hide_banner(self) -> None:
        self.setVisible(False)
        self.closed.emit()


def _esc(s: str) -> str:
    import html
    return html.escape(s).replace("\n", "<br>")


class Stepper(QWidget):
    """進行ステップ（番号付きの丸と線）。現在・完了・未着手を形と文字の太さでも区別する。"""

    STEPS = ["ファイルを選ぶ", "内容を確認する", "保存と結果"]

    def __init__(self):
        super().__init__()
        self.idx = 0
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setAccessibleName("手順")
        self.setFocusPolicy(Qt.NoFocus)

    def set_current(self, idx: int) -> None:
        self.idx = idx
        state = lambda i: "完了" if i < idx else "現在の手順" if i == idx else "未着手"
        self.setAccessibleName("手順：" + "、".join(f"{i + 1} {s}（{state(i)}）" for i, s in enumerate(self.STEPS)))
        self.updateGeometry()
        self.update()

    def _metrics(self):
        f = QFont(self.font())
        f.setBold(True)
        return f, QFontMetrics(f)

    def sizeHint(self):
        f, fm = self._metrics()
        d = fm.height() + 10
        w = sum(d + 8 + fm.horizontalAdvance(s) for s in self.STEPS) + 40 * (len(self.STEPS) - 1) + 8
        return QSize(w, d + 8)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f, fm = self._metrics()
        d = fm.height() + 10
        y = (self.height() - d) / 2
        x = 4.0
        for i, name in enumerate(self.STEPS):
            done, cur = i < self.idx, i == self.idx
            circle = QRectF(x, y, d, d)
            if done:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(PAL.ok))
                p.drawEllipse(circle)
                p.setPen(QPen(QColor(PAL.surface if PAL.shadow else "#000000"), 2.2))
                cx, cy = circle.center().x(), circle.center().y()
                s = d * 0.22
                p.setBrush(Qt.NoBrush)
                p.drawPolyline(QPolygonF([QPointF(cx - s, cy), QPointF(cx - s * 0.2, cy + s * 0.8), QPointF(cx + s * 1.1, cy - s * 0.7)]))
            elif cur:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(PAL.primary))
                p.drawEllipse(circle)
                p.setPen(QColor(PAL.on_primary))
                p.setFont(f)
                p.drawText(circle, Qt.AlignCenter, str(i + 1))
            else:
                p.setPen(QPen(QColor(PAL.border_input), 1.5))
                p.setBrush(QColor(PAL.surface))
                p.drawEllipse(circle.adjusted(0.75, 0.75, -0.75, -0.75))
                p.setPen(QColor(PAL.muted))
                p.setFont(f)
                p.drawText(circle, Qt.AlignCenter, str(i + 1))
            x += d + 8
            tf = QFont(f)
            tf.setBold(cur or done)
            p.setFont(tf)
            p.setPen(QColor(PAL.text if (cur or done) else PAL.muted))
            tw = QFontMetrics(tf).horizontalAdvance(name)
            p.drawText(QRectF(x, y, tw + 2, d), Qt.AlignVCenter | Qt.AlignLeft, name)
            x += fm.horizontalAdvance(name) + 8
            if i < len(self.STEPS) - 1:
                p.setPen(QPen(QColor(PAL.ok if done else PAL.border_input), 2))
                p.drawLine(int(x), int(y + d / 2), int(x + 24), int(y + d / 2))
                x += 32
        p.end()


class DropZone(QFrame):
    dropped = Signal(list)

    def __init__(self, text: str, sub: str):
        super().__init__()
        self.setProperty("role", "drop")
        self.setAcceptDrops(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)  # 中身より小さく縮めない
        self.setAccessibleName("ファイルのドロップ領域")
        self.setAccessibleDescription("ファイルやフォルダをここにドラッグ＆ドロップします。キーボードでは「ファイルを選ぶ」ボタンを使います。")
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        lay.setContentsMargins(24, 22, 24, 22)
        lay.setSpacing(6)
        self.icon = QLabel()
        self.icon.setAlignment(Qt.AlignCenter)
        self.icon.setAccessibleName("")
        self.icon.setFixedSize(56, 56)
        self._paint_icon()
        main = QLabel(text)
        main.setProperty("role", "h2")
        main.setAlignment(Qt.AlignCenter)
        main.setWordWrap(False)
        subl = muted(sub)
        subl.setWordWrap(False)
        subl.setAlignment(Qt.AlignCenter)
        self.buttons = QHBoxLayout()
        self.buttons.setAlignment(Qt.AlignCenter)
        self.buttons.setSpacing(10)
        lay.addWidget(self.icon, 0, Qt.AlignHCenter)
        lay.addSpacing(4)
        lay.addWidget(main)
        lay.addWidget(subl)
        lay.addSpacing(10)
        lay.addLayout(self.buttons)

    def _paint_icon(self):
        self.icon.setStyleSheet(f"background:{PAL.primary_soft}; border-radius:28px;")
        self.icon.setPixmap(icons.pixmap("upload", PAL.primary, 28))

    def _hover(self, on: bool):
        self.setProperty("hover", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._hover(True)

    def dragLeaveEvent(self, e):
        self._hover(False)

    def dropEvent(self, e):
        self._hover(False)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.dropped.emit(paths)


class ChoiceCard(QFrame):
    """選択カード：ラジオボタン（キーボード・読み上げはこれが担う）＋説明。カード全体のクリックでも選択。"""

    def __init__(self, title: str, desc: str, value: str):
        super().__init__()
        self.value = value
        self.setProperty("role", "choice")
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(2)
        self.radio = QRadioButton(title)
        self.radio.value = value
        self.radio.setAccessibleName(title)
        self.radio.setAccessibleDescription(desc)
        f = self.radio.font()
        f.setBold(True)
        self.radio.setFont(f)
        d = muted(desc, small=True)
        d.setContentsMargins(30, 0, 0, 0)
        lay.addWidget(self.radio)
        lay.addWidget(d)
        self.radio.toggled.connect(self._sync)

    def _sync(self, on):
        self.setProperty("checked", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, e):
        self.radio.setChecked(True)
        self.radio.setFocus()


class Stat(QFrame):
    """件数カード（アイコン・数値・ラベル）。"""

    def __init__(self, label: str, icon_name: str = "info", tone: str = "info"):
        super().__init__()
        self.setProperty("role", "card")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(12)
        self.ic = QLabel()
        self.ic.setFixedSize(40, 40)
        self.ic.setAlignment(Qt.AlignCenter)
        self.tone, self.icon_name = tone, icon_name
        self._paint()
        col = QVBoxLayout()
        col.setSpacing(0)
        self.num = QLabel("0")
        self.num.setProperty("role", "kpi")
        self.lbl = QLabel(label)
        self.lbl.setProperty("role", "muted")
        self.lbl.setWordWrap(True)
        col.addWidget(self.num)
        col.addWidget(self.lbl)
        lay.addWidget(self.ic, 0, Qt.AlignVCenter)
        lay.addLayout(col, 1)
        self.label = label
        self.setAccessibleName(f"{label} 0")
        elevate(self, blur=18, dy=2, alpha=14)

    def _paint(self):
        fg = getattr(PAL, self.tone, PAL.info)
        bg = getattr(PAL, f"{self.tone}_bg", PAL.info_bg)
        self.ic.setStyleSheet(f"background:{bg}; border-radius:20px;")
        self.ic.setPixmap(icons.pixmap(self.icon_name, fg, 20))

    def set(self, n) -> None:
        self.num.setText(str(n))
        self.setAccessibleName(f"{self.label} {n}")
