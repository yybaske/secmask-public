"""手順① ファイルを選ぶ：ファイル/フォルダの追加、用途（プロファイル）の選択、画像検査の有無。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QScrollArea, QVBoxLayout, QWidget)

from ..handlers.registry import SUPPORTED
from . import icons
from . import widgets as W
from .widgets import Banner, Card, ChoiceCard, DropZone, button, heading, muted

PURPOSE_HINT = {
    "external": "取引先など社外に資料を渡すとき",
    "genai": "ChatGPT などの生成AIに読み込ませるとき（意味が伝わる仮名に置き換え）",
    "vendor": "製品の不具合を問い合わせるとき（技術情報は残し、顧客・個人・接続情報を隠す）",
    "personal": "個人情報（とパスワード等）だけを隠したいとき",
    "custom": "設定画面で自分好みに調整した内容を使うとき",
}
FMT_ICON = {"xlsx": "report", "docx": "file", "pptx": "file", "pdf": "file"}


def _size(n: int) -> str:
    return f"{n:,} バイト" if n < 1024 else f"{n / 1024:,.0f} KB" if n < 1024 ** 2 else f"{n / 1024 ** 2:,.1f} MB"


def centered(inner_layout_widget: QWidget, max_width: int = 1240) -> QWidget:
    """大きな画面では内容を中央に寄せ、行が長くなりすぎないようにする。"""
    wrap = QWidget()
    h = QHBoxLayout(wrap)
    h.setContentsMargins(0, 0, 0, 0)
    h.addStretch(1)
    inner_layout_widget.setMaximumWidth(max_width)
    h.addWidget(inner_layout_widget, 100)
    h.addStretch(1)
    return wrap


class SelectPage(QWidget):
    next_requested = Signal()

    def __init__(self, win):
        super().__init__()
        self.win = win
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(32, 24, 32, 24)
        lay.setSpacing(16)
        scroll.setWidget(centered(body))
        outer.addWidget(scroll, 1)

        self.title = heading("マスキングするファイルを選んでください")
        lay.addWidget(self.title)
        lay.addWidget(muted("元のファイルは変更されません。処理はすべてこのパソコンの中で行い、外部には送信しません。"))
        self.banner = Banner()
        lay.addWidget(self.banner)

        self.drop = DropZone("ここにファイルやフォルダをドラッグ＆ドロップ",
                             "Excel・Word・PowerPoint・PDF・CSV\nテキスト・Markdown・JSON・XML・YAML")
        self.btn_files = button("ファイルを選ぶ", kind="primary", icon="file", tip="ファイルを選択します（Ctrl+O）")
        self.btn_folder = button("フォルダを選ぶ", icon="folder", tip="フォルダ内の対応ファイルをまとめて追加します")
        self.drop.buttons.addWidget(self.btn_files)
        self.drop.buttons.addWidget(self.btn_folder)
        self.drop.dropped.connect(self.add_paths)
        self.btn_files.clicked.connect(self.pick_files)
        self.btn_folder.clicked.connect(self.pick_folder)
        lay.addWidget(self.drop)

        cols = QHBoxLayout()
        cols.setSpacing(20)
        # 左：選択中のファイル
        files_card = Card(shadow=True)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.lbl_count = QLabel("選択中のファイル")
        self.lbl_count.setProperty("role", "h2")
        self.count_pill = W.pill("0 件", "info")
        row.addWidget(self.lbl_count, 0, Qt.AlignVCenter)
        row.addWidget(self.count_pill, 0, Qt.AlignVCenter)
        row.addStretch()
        self.btn_remove = button("外す", kind="ghost", icon="x", tip="一覧で選んだファイルを対象から外します（Delete キー）",
                                 name="選んだファイルを外す")
        self.btn_clear = button("すべて外す", kind="ghost", icon="trash")
        row.addWidget(self.btn_remove, 0, Qt.AlignVCenter)
        row.addWidget(self.btn_clear, 0, Qt.AlignVCenter)
        files_card.lay.addLayout(row)
        self.list = QListWidget()
        self.list.setAccessibleName("選択中のファイル一覧")
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setMinimumHeight(220)
        self.empty_hint = muted("まだファイルがありません。上の枠にドラッグ＆ドロップするか「ファイルを選ぶ」を押してください。")
        self.empty_hint.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        files_card.lay.addWidget(self.empty_hint, 1)
        files_card.lay.addWidget(self.list, 1)
        cols.addWidget(files_card, 3)
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_clear.clicked.connect(self.clear)

        # 右：用途
        purpose_card = Card(shadow=True)
        purpose_card.lay.addWidget(heading("用途を選んでください", 2))
        self.grid = QVBoxLayout()
        self.grid.setSpacing(8)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.cards: list[ChoiceCard] = []
        purpose_card.lay.addLayout(self.grid)
        purpose_card.lay.addWidget(W.divider())
        self.chk_ocr = QCheckBox("画像の中の文字も検査する（時間がかかります）")
        self.chk_ocr.setChecked(True)
        purpose_card.lay.addWidget(self.chk_ocr)
        self.lbl_ocr = muted("", small=True)
        purpose_card.lay.addWidget(self.lbl_ocr)
        purpose_card.lay.addStretch()
        cols.addWidget(purpose_card, 2)
        lay.addLayout(cols)
        lay.addStretch()

        bar = QFrame()
        bar.setProperty("role", "actionbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(32, 12, 32, 12)
        self.hint = muted("")
        bl.addWidget(self.hint, 1)
        self.btn_next = button("検出を開始する", kind="primary", icon="arrow_right",
                               tip="選んだファイルから機密情報を探します（Ctrl+Enter）")
        self.btn_next.setLayoutDirection(Qt.RightToLeft)  # アイコンを右側に
        self.btn_next.clicked.connect(self.next_requested.emit)
        bl.addWidget(self.btn_next)
        outer.addWidget(bar)
        self.reload_profiles()
        self.refresh()

    # ------------------------------------------------------------
    def reload_profiles(self):
        for c in self.cards:
            self.group.removeButton(c.radio)
            c.setParent(None)
            c.deleteLater()
        self.cards = []
        store = self.win.store
        cur = store.settings.get("last_profile", "external")
        for p in store.profiles:
            card = ChoiceCard(p.name, PURPOSE_HINT.get(p.id, p.description[:60] or "利用者が作成した設定"), p.id)
            self.group.addButton(card.radio)
            self.grid.addWidget(card)
            self.cards.append(card)
            if p.id == cur:
                card.radio.setChecked(True)
        if not self.group.checkedButton() and self.cards:
            self.cards[0].radio.setChecked(True)
        self._update_ocr_hint()

    def profile_id(self) -> str:
        b = self.group.checkedButton()
        return getattr(b, "value", "external") if b else "external"

    def _update_ocr_hint(self):
        from ..handlers import ocr
        cmd = ocr.find_tesseract(self.win.store.settings.get("tesseract_cmd", ""))
        self.lbl_ocr.setText("文字認識（OCR）ソフトが見つかりました。" if cmd else
                             "文字認識ソフト Tesseract が見つからないため、画像内の文字は検査できません（該当ファイルは「要確認」になります）。")

    def pick_files(self):
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED))
        paths, _ = QFileDialog.getOpenFileNames(self, "マスキングするファイルを選ぶ", "", f"対応ファイル ({exts});;すべてのファイル (*)")
        if paths:
            self.add_paths(paths)

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "フォルダを選ぶ")
        if d:
            self.add_paths([d])

    def add_paths(self, paths):
        before = len(self.win.job.files)
        warnings = self.win.job.add_paths(paths)
        self.refresh()
        added = len(self.win.job.files) - before
        if warnings:
            names = "、".join(f"{w.file}（{w.message}）" for w in warnings[:5])
            more = f" ほか {len(warnings) - 5} 件" if len(warnings) > 5 else ""
            self.banner.show_message("warn", f"{added} 件を追加しました。次のファイルは対象外です：{names}{more}")
        elif added:
            self.banner.show_message("ok", f"{added} 件のファイルを追加しました。")
        else:
            self.banner.show_message("info", "追加できるファイルがありませんでした（すでに追加済みか、対応形式ではありません）。")

    def remove_selected(self):
        for it in self.list.selectedItems():
            self.win.job.remove_file(it.data(Qt.UserRole))
        self.refresh()

    def clear(self):
        self.win.new_job()
        self.refresh()
        self.banner.hide_banner()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Delete and self.list.hasFocus():
            self.remove_selected()
            return
        super().keyPressEvent(e)

    def refresh(self):
        self.list.clear()
        files = self.win.job.files
        for f in files:
            size = os.path.getsize(f.path) if os.path.exists(f.path) else 0
            it = QListWidgetItem(f"{f.display_name}　　{f.fmt.upper()}・{_size(size)}")
            it.setIcon(icons.icon(FMT_ICON.get(f.fmt, "file"), W.PAL.muted))
            it.setData(Qt.UserRole, f.path)
            it.setToolTip(f.path)
            self.list.addItem(it)
        self.count_pill.setText(f"{len(files)} 件")
        # ファイルがある時は「検出を開始する」だけを主ボタンにする（主ボタンは画面に1つ）
        W.set_role(self.btn_files, "" if files else "primary", "kind")
        self.btn_files.setIcon(icons.icon("file", W.PAL.text if files else W.PAL.on_primary))
        self.list.setVisible(bool(files))
        self.empty_hint.setVisible(not files)
        self.btn_next.setEnabled(bool(files))
        self.btn_remove.setEnabled(bool(files))
        self.btn_clear.setEnabled(bool(files))
        self.hint.setText("" if files else "ファイルを追加すると「検出を開始する」を押せるようになります。")
