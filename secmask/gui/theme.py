"""テーマ（モダン・標準／高コントラスト）と文字サイズの拡大縮小。

デザインの方針:
  - 薄いグレーの背景に白いカード（角丸・やわらかい影）。線は細く少なく、余白を広めに
  - アクセント色は1色（青）。強調は色の面積でなく太さ・位置・アイコンで示す
  - 配色は WCAG 2.1 AA（本文 4.5:1 以上、入力欄の枠・フォーカス表示など UI 部品 3:1 以上）
  - 状態は色だけでなく必ず記号＋文字で表す（要件10）
"""
from __future__ import annotations

from dataclasses import dataclass

STATUS_ICON = {
    "未処理": "○ 未処理", "検出済み": "● 検出済み", "要確認": "⚠ 要確認", "マスキング済み": "■ マスキング済み",
    "自動検証完了": "✔ 自動検証完了", "処理失敗": "✖ 処理失敗", "除外": "－ 対象外",
}
RISK_ICON = {"最高": "▲▲ 最高", "高": "▲ 高", "中": "◆ 中", "低": "▽ 低"}
RISK_ORDER = ["最高", "高", "中", "低"]
FONT_FAMILIES = ["BIZ UDPGothic", "Yu Gothic UI", "Meiryo UI", "Segoe UI", "Noto Sans CJK JP", "Hiragino Sans", "sans-serif"]
MONO_FAMILIES = "'BIZ UDGothic', 'Cascadia Mono', Consolas, 'Noto Sans Mono CJK JP', monospace"


@dataclass(frozen=True)
class Palette:
    bg: str
    surface: str
    surface2: str
    text: str
    muted: str
    border: str          # 装飾用の細い線
    border_input: str    # 入力欄・操作部品の枠（3:1 以上）
    primary: str
    primary_hover: str
    primary_soft: str
    on_primary: str
    focus: str
    selection: str
    danger: str
    warn: str
    ok: str
    info: str
    danger_bg: str
    warn_bg: str
    ok_bg: str
    info_bg: str
    scroll: str
    shadow: bool
    mark_mask_bg: str    # プレビュー：マスキングされる箇所
    mark_keep_bg: str    # プレビュー：対象外で残る箇所


LIGHT = Palette(
    bg="#f3f5f9", surface="#ffffff", surface2="#f7f9fc", text="#0f172a", muted="#475569",
    border="#e2e8f0", border_input="#8794a8",
    primary="#2563eb", primary_hover="#1d4ed8", primary_soft="#eef4ff", on_primary="#ffffff",
    focus="#0f172a", selection="#c9dbff",
    danger="#b42318", warn="#b54708", ok="#067647", info="#175cd3",
    danger_bg="#fef3f2", warn_bg="#fffaeb", ok_bg="#ecfdf3", info_bg="#eff6ff",
    scroll="#c5cdd8", shadow=True, mark_mask_bg="#fde68a", mark_keep_bg="#e2e8f0",
)
HIGH_CONTRAST = Palette(
    bg="#000000", surface="#000000", surface2="#0d0d0d", text="#ffffff", muted="#e6e6e6",
    border="#ffffff", border_input="#ffffff",
    primary="#ffd600", primary_hover="#ffea61", primary_soft="#2b2400", on_primary="#000000",
    focus="#00e5ff", selection="#3d3300",
    danger="#ff8a80", warn="#ffd180", ok="#b9f6ca", info="#80d8ff",
    danger_bg="#2a0b08", warn_bg="#1f1600", ok_bg="#06200d", info_bg="#04182a",
    scroll="#ffffff", shadow=False, mark_mask_bg="#665c00", mark_keep_bg="#333333",
)

RISK_COLOR = {"最高": "danger", "高": "danger", "中": "warn", "低": "muted"}
STATUS_COLOR = {"要確認": "warn", "処理失敗": "danger", "自動検証完了": "ok", "除外": "muted"}


def palette(high_contrast: bool) -> Palette:
    return HIGH_CONTRAST if high_contrast else LIGHT


def color(p: Palette, name: str) -> str:
    return getattr(p, name, p.text)


def ensure_assets(folder, p: Palette) -> dict:
    """QSS から参照する小さなアイコン（チェック印・下向き矢印）を書き出す。機密情報は含まない。"""
    import os
    os.makedirs(folder, exist_ok=True)
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{c}" stroke-width="{w}" '
           'stroke-linecap="round" stroke-linejoin="round">{d}</svg>')
    items = {
        "check": svg.format(c=p.on_primary, w=3.2, d='<path d="M5 12.5l4.5 4.5L19 7.5"/>'),
        "chevron": svg.format(c=p.muted, w=2.4, d='<path d="M6 9l6 6 6-6"/>'),
        "chevron_up": svg.format(c=p.muted, w=2.4, d='<path d="M6 15l6-6 6 6"/>'),
    }
    out = {}
    tag = "hc" if not p.shadow else "light"
    for name, body in items.items():
        path = os.path.join(folder, f"{name}_{tag}.svg")
        if not os.path.exists(path) or open(path, encoding="utf-8").read() != body:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
        out[name] = path.replace("\\", "/")
    return out


def build_qss(p: Palette, scale: float = 1.0, assets: dict | None = None) -> str:
    a = assets or {}
    def px(v):
        return int(round(v * scale))
    fs = round(10.5 * scale, 1)
    sm = round(9.5 * scale, 1)
    big = round(13 * scale, 1)
    h1 = round(19 * scale, 1)
    return f"""
* {{ font-size: {fs}pt; }}
QWidget {{ background: transparent; color: {p.text}; }}
QMainWindow, QStackedWidget#pages {{ background: {p.bg}; }}
QDialog, QMessageBox, QProgressDialog, QInputDialog {{ background: {p.surface}; }}
QToolTip {{ background: {p.text}; color: {p.surface}; border: none; padding: 6px 8px; border-radius: 6px; }}
QLabel[role="h1"] {{ font-size: {h1}pt; font-weight: 700; }}
QLabel[role="h2"] {{ font-size: {big}pt; font-weight: 700; }}
QLabel[role="h3"] {{ font-weight: 700; margin-top: 8px; }}
QLabel[role="muted"] {{ color: {p.muted}; }}
QLabel[role="small"] {{ color: {p.muted}; font-size: {sm}pt; }}
QLabel[role="big"] {{ font-size: {big}pt; }}
QLabel[role="kpi"] {{ font-size: {round(22 * scale, 1)}pt; font-weight: 700; }}
QLabel[role="pill-ok"] {{ background: {p.ok_bg}; color: {p.ok}; border-radius: {px(11)}px; padding: {px(3)}px {px(10)}px; font-weight: 700; }}
QLabel[role="pill-warn"] {{ background: {p.warn_bg}; color: {p.warn}; border-radius: {px(11)}px; padding: {px(3)}px {px(10)}px; font-weight: 700; }}
QLabel[role="pill-danger"] {{ background: {p.danger_bg}; color: {p.danger}; border-radius: {px(11)}px; padding: {px(3)}px {px(10)}px; font-weight: 700; }}
QLabel[role="pill-info"] {{ background: {p.info_bg}; color: {p.info}; border-radius: {px(11)}px; padding: {px(3)}px {px(10)}px; font-weight: 700; }}
QLabel[role="pill-muted"] {{ background: {p.surface2}; color: {p.muted}; border: 1px solid {p.border}; border-radius: {px(11)}px; padding: {px(3)}px {px(10)}px; font-weight: 700; }}
QLabel[role="logo"] {{ background: {p.primary}; border-radius: {px(10)}px; }}
QFrame[role="card"] {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: {px(14)}px; }}
QFrame[role="panel"] {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: {px(14)}px; }}
QFrame[role="header"] {{ background: {p.surface}; border-bottom: 1px solid {p.border}; }}
QFrame[role="actionbar"] {{ background: {p.surface}; border-top: 1px solid {p.border}; }}
QFrame[role="banner-info"] {{ background: {p.info_bg}; border: 1px solid {p.info}; border-left: {px(5)}px solid {p.info}; border-radius: {px(10)}px; }}
QFrame[role="banner-warn"] {{ background: {p.warn_bg}; border: 1px solid {p.warn}; border-left: {px(5)}px solid {p.warn}; border-radius: {px(10)}px; }}
QFrame[role="banner-danger"] {{ background: {p.danger_bg}; border: 1px solid {p.danger}; border-left: {px(5)}px solid {p.danger}; border-radius: {px(10)}px; }}
QFrame[role="banner-ok"] {{ background: {p.ok_bg}; border: 1px solid {p.ok}; border-left: {px(5)}px solid {p.ok}; border-radius: {px(10)}px; }}
QFrame[role="drop"] {{ background: {p.surface}; border: 2px dashed {p.border_input}; border-radius: {px(16)}px; }}
QFrame[role="drop"][hover="true"] {{ background: {p.primary_soft}; border: 2px dashed {p.primary}; }}
QFrame[role="choice"] {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: {px(12)}px; }}
QFrame[role="choice"][checked="true"] {{ background: {p.primary_soft}; border: 2px solid {p.primary}; }}
QFrame[role="divider"] {{ background: {p.border}; max-height: 1px; min-height: 1px; border: none; }}
QPushButton, QToolButton {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.border_input};
    border-radius: {px(10)}px; padding: {px(8)}px {px(16)}px; min-height: {px(24)}px; font-weight: 600; }}
QPushButton:hover, QToolButton:hover {{ background: {p.surface2}; }}
QPushButton:pressed {{ background: {p.selection}; }}
QPushButton:focus, QToolButton:focus {{ border: 2px solid {p.focus}; padding: {px(8) - 1}px {px(16) - 1}px; }}
QPushButton:disabled {{ color: {p.muted}; background: {p.surface2}; border: 1px solid {p.border}; }}
QPushButton[kind="primary"] {{ background: {p.primary}; color: {p.on_primary}; border: 2px solid {p.primary};
    font-size: {big}pt; font-weight: 700; padding: {px(10)}px {px(22)}px; min-height: {px(28)}px; }}
QPushButton[kind="primary"]:hover {{ background: {p.primary_hover}; border-color: {p.primary_hover}; }}
QPushButton[kind="primary"]:focus {{ border: 2px solid {p.focus}; }}
QPushButton[kind="primary"]:disabled {{ background: {p.border}; color: {p.muted}; border: 2px solid {p.border}; }}
QPushButton[kind="ghost"] {{ background: transparent; border: 1px solid transparent; color: {p.text}; }}
QPushButton[kind="ghost"]:hover {{ background: {p.surface2}; border-color: {p.border}; }}
QPushButton[kind="ghost"]:focus {{ border: 2px solid {p.focus}; }}
QPushButton[kind="link"] {{ background: transparent; border: 1px solid transparent; color: {p.primary}; padding: {px(2)}px {px(6)}px; min-height: 0; text-decoration: underline; }}
QPushButton[kind="link"]:focus {{ border: 2px solid {p.focus}; }}
QPushButton[kind="danger"] {{ color: {p.danger}; }}
QPushButton[kind="chip"] {{ border-radius: {px(16)}px; padding: {px(5)}px {px(14)}px; min-height: {px(20)}px; border: 1px solid {p.border_input}; }}
QPushButton[kind="chip"]:checked {{ background: {p.primary_soft}; color: {p.primary}; border: 2px solid {p.primary}; }}
QPushButton[kind="seg"] {{ border-radius: {px(8)}px; padding: {px(6)}px {px(14)}px; min-height: {px(20)}px; border: 1px solid {p.border}; background: {p.surface2}; }}
QPushButton[kind="seg"]:checked {{ background: {p.surface}; color: {p.primary}; border: 2px solid {p.primary}; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{
    background: {p.surface}; color: {p.text}; border: 1px solid {p.border_input}; border-radius: {px(10)}px;
    padding: {px(7)}px {px(10)}px; selection-background-color: {p.selection}; selection-color: {p.text}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border: 2px solid {p.primary}; padding: {px(7) - 1}px {px(10) - 1}px; }}
QComboBox::drop-down {{ border: none; width: {px(28)}px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url("{a.get('chevron', '')}"); width: {px(14)}px; height: {px(14)}px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ border: none; width: {px(20)}px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ border: none; width: {px(20)}px; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{a.get('chevron_up', '')}"); width: {px(11)}px; height: {px(11)}px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{a.get('chevron', '')}"); width: {px(11)}px; height: {px(11)}px; }}
QComboBox QAbstractItemView {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.border};
    selection-background-color: {p.selection}; selection-color: {p.text}; padding: 4px; }}
QTextBrowser {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.border}; border-radius: {px(12)}px; padding: {px(6)}px; }}
QTextBrowser:focus {{ border: 2px solid {p.primary}; }}
QCheckBox, QRadioButton {{ spacing: {px(8)}px; padding: {px(3)}px; border: 2px solid transparent; border-radius: 6px; }}
QCheckBox:focus, QRadioButton:focus {{ border: 2px solid {p.focus}; }}
QCheckBox::indicator, QTreeView::indicator, QListWidget::indicator, QTableWidget::indicator {{
    width: {px(18)}px; height: {px(18)}px; border: 2px solid {p.border_input}; border-radius: {px(5)}px; background: {p.surface}; }}
QCheckBox::indicator:hover, QTreeView::indicator:hover, QListWidget::indicator:hover, QTableWidget::indicator:hover {{ border-color: {p.primary}; }}
QCheckBox::indicator:checked, QTreeView::indicator:checked, QListWidget::indicator:checked, QTableWidget::indicator:checked {{
    background: {p.primary}; border-color: {p.primary}; image: url("{a.get('check', '')}"); }}
QCheckBox::indicator:indeterminate, QTreeView::indicator:indeterminate {{ background: {p.primary_soft}; border-color: {p.primary}; }}
QRadioButton::indicator {{ width: {px(18)}px; height: {px(18)}px; border: 2px solid {p.border_input}; border-radius: {px(11)}px; background: {p.surface}; }}
QRadioButton::indicator:hover {{ border-color: {p.primary}; }}
QRadioButton::indicator:checked {{ width: {px(10)}px; height: {px(10)}px; border: {px(6)}px solid {p.primary}; background: {p.surface}; }}
QTreeView, QTreeWidget, QTableView, QTableWidget, QListWidget {{ background: {p.surface}; color: {p.text};
    alternate-background-color: {p.surface2}; border: 1px solid {p.border}; border-radius: {px(12)}px;
    selection-background-color: {p.selection}; selection-color: {p.text}; gridline-color: {p.border}; outline: none; }}
QTreeView:focus, QTreeWidget:focus, QTableView:focus, QTableWidget:focus, QListWidget:focus {{ border: 2px solid {p.primary}; }}
QTreeView::item, QListWidget::item, QTableView::item {{ padding: {px(6)}px {px(4)}px; border: none; }}
QTreeView::item:hover, QListWidget::item:hover {{ background: {p.surface2}; }}
QTreeView::item:selected, QListWidget::item:selected, QTableView::item:selected {{ background: {p.selection}; color: {p.text}; }}
QTreeView::item:selected:!active, QListWidget::item:selected:!active, QTableView::item:selected:!active {{ background: {p.selection}; color: {p.text}; }}
QTreeView::branch:selected {{ background: {p.selection}; }}
QFrame[role="selbar"] {{ background: {p.surface2}; border: 1px dashed {p.border_input}; border-radius: {px(10)}px; }}
QFrame[role="selbar"][active="true"] {{ background: {p.primary_soft}; border: 2px solid {p.primary}; }}
QFrame[role="selbar"] QLabel[role="selinfo"] {{ color: {p.muted}; }}
QFrame[role="selbar"][active="true"] QLabel[role="selinfo"] {{ color: {p.text}; font-weight: 700; }}
QHeaderView {{ background: {p.surface}; border: none; }}
QHeaderView::section {{ background: {p.surface}; color: {p.muted}; padding: {px(8)}px {px(6)}px; border: none;
    border-bottom: 1px solid {p.border}; font-weight: 700; font-size: {sm}pt; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {p.border}; }}
QTabBar::tab {{ background: transparent; color: {p.muted}; padding: {px(9)}px {px(14)}px; border: none;
    border-bottom: 3px solid transparent; font-weight: 700; margin-right: {px(4)}px; }}
QTabBar::tab:selected {{ color: {p.primary}; border-bottom: 3px solid {p.primary}; }}
QTabBar::tab:hover {{ color: {p.text}; }}
QTabBar::tab:focus {{ border: 2px solid {p.focus}; }}
QListWidget[role="nav"] {{ background: transparent; border: none; padding: {px(6)}px; }}
QListWidget[role="nav"]::item {{ padding: {px(10)}px {px(12)}px; border-radius: {px(8)}px; margin: 1px 0; color: {p.text}; }}
QListWidget[role="nav"]::item:selected {{ background: {p.primary_soft}; color: {p.primary}; font-weight: 700; }}
QGroupBox {{ border: 1px solid {p.border}; border-radius: {px(12)}px; margin-top: {px(16)}px; padding-top: {px(12)}px; background: {p.surface}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: {px(14)}px; padding: 0 {px(4)}px; font-weight: 700; }}
QProgressBar {{ border: none; border-radius: {px(5)}px; background: {p.border}; text-align: center; max-height: {px(10)}px; color: transparent; }}
QProgressBar::chunk {{ background: {p.primary}; border-radius: {px(5)}px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: {px(12)}px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: {px(12)}px; margin: 2px; }}
QScrollBar::handle {{ background: {p.scroll}; border-radius: {px(4)}px; min-height: 32px; min-width: 32px; }}
QScrollBar::handle:hover {{ background: {p.muted}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: none; width: 0; height: 0; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: {px(10)}px; }}
QSplitter::handle:vertical {{ height: {px(10)}px; }}
QStatusBar {{ background: {p.surface}; border-top: 1px solid {p.border}; color: {p.muted}; }}
QMenu {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 8px; padding: 4px; }}
QMenu::item:selected {{ background: {p.selection}; }}
"""


def qpalette(p: Palette):
    """Fusion スタイルのチェックボックス等の描画にも配色を反映させるための QPalette。"""
    from PySide6.QtGui import QColor, QPalette
    pal = QPalette()
    for role, val in ((QPalette.Window, p.bg), (QPalette.WindowText, p.text), (QPalette.Base, p.surface),
                      (QPalette.AlternateBase, p.surface2), (QPalette.Text, p.text), (QPalette.Button, p.surface),
                      (QPalette.ButtonText, p.text), (QPalette.Highlight, p.primary), (QPalette.HighlightedText, p.on_primary),
                      (QPalette.ToolTipBase, p.text), (QPalette.ToolTipText, p.surface), (QPalette.PlaceholderText, p.muted),
                      (QPalette.Link, p.primary), (QPalette.BrightText, p.danger), (QPalette.Light, p.surface),
                      (QPalette.Midlight, p.border), (QPalette.Mid, p.border_input), (QPalette.Dark, p.border_input),
                      (QPalette.Shadow, p.border_input)):
        pal.setColor(role, QColor(val))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor(p.muted))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(p.muted))
    return pal
