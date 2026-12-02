"""手順② 内容を確認する。

使いやすさの工夫:
  - 同じ文字列は1行にまとめ（出現回数を表示）、1回の判断で全出現箇所に反映
  - 分類ごとのまとまりで表示し、分類単位でも一括で対象/対象外を切り替え可能
  - 左でファイル、右で詳細（どこに出てくるか・前後の文章・置き換え後・リスクの理由）
  - 「要確認だけ」「リスク別」などの絞り込みはワンクリックのチップ
"""
from __future__ import annotations

import html
import os

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QSplitter, QTextBrowser, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from ..core.categories import CATEGORIES, get_category
from ..core.engine import norm
from ..core.models import Method, Status
from .theme import RISK_COLOR, RISK_ICON, RISK_ORDER, color
from PySide6.QtWidgets import QTabWidget

from . import icons
from . import widgets as W
from .widgets import Banner, announce, button, heading, muted

ROLE_IDS = Qt.UserRole + 1
ROLE_KIND = Qt.UserRole + 2


def describe_targets(findings, ids) -> str:
    """一括操作の対象を「氏名 36 種類・40 か所、住所 2 種類・2 か所」のように分類ごとに要約する（v1.6.2）。

    利用者が、どの行に操作が適用されたのかを確認できるようにする。
    """
    ids = set(ids)
    by_cat: dict[str, list] = {}
    for f in findings:
        if f.id in ids:
            by_cat.setdefault(f.category, []).append(f)
    parts = []
    for cid, fs in by_cat.items():
        kinds = len({norm(f.text) for f in fs})
        parts.append(f"{get_category(cid).name} {kinds} 種類・{len(fs)} か所")
    if len(parts) > 3:
        parts = parts[:3] + [f"ほか {len(parts) - 3} 分類"]
    return "、".join(parts)


class ManualAddDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("見落としを追加")
        self.setMinimumWidth(480)
        lay = QFormLayout(self)
        lay.addRow(muted("マスキングしたい文字列を入力してください。すべてのファイルの同じ文字列が対象になります。"))
        self.text = QLineEdit()
        self.text.setAccessibleName("マスキングしたい文字列")
        self.cat = QComboBox()
        self.cat.setAccessibleName("分類")
        for cid, c in CATEGORIES.items():
            self.cat.addItem(c.name, cid)
        self.cat.setCurrentIndex(self.cat.findData("CUSTOM"))
        lay.addRow("文字列(&T)：", self.text)
        lay.addRow("分類(&C)：", self.cat)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("追加する")
        bb.button(QDialogButtonBox.Cancel).setText("キャンセル")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)


class ReviewPage(QWidget):
    back_requested = Signal()
    mask_requested = Signal(str)

    def __init__(self, win):
        super().__init__()
        self.win = win
        self._building = False
        # 操作の軽量化：チェック変更は該当行だけ即時反映し、仮名の振り直し・全行更新・プレビューは
        # 操作が止まってから1回だけ行う。検索も入力が止まってから絞り込む。
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.setInterval(250)
        self._pending.timeout.connect(self.flush)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(300)
        self._search_timer.timeout.connect(self.rebuild)
        self._file = ""
        # v1.6.2 デザイン見直し：
        #   - ページ全体をスクロールさせない（一覧・操作・詳細が常に画面内に収まる）
        #   - 一覧のすぐ上に「選択バー」を置き、何を選んでいるかと一括操作を常に表示する
        #   - 見出し・概要・絞り込みを詰めて、一覧の表示領域を広くする
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        top = QVBoxLayout()
        top.setContentsMargins(28, 14, 28, 8)
        top.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.title = heading("見つかった情報を確認")
        head.addWidget(self.title)
        head.addStretch()
        # 概要：数値をピル（小さな札）で並べる。色だけでなく記号＋文字で示す
        self.pill_total = QLabel("")
        self.pill_on = QLabel("")
        self.pill_crit = QLabel("")
        self.pill_review = QLabel("")
        for lab, role in ((self.pill_total, "pill-muted"), (self.pill_on, "pill-info"),
                          (self.pill_crit, "pill-danger"), (self.pill_review, "pill-warn")):
            lab.setProperty("role", role)
            head.addWidget(lab)
        top.addLayout(head)
        self.summary = QLabel("")          # 読み上げ用・テスト用の文章（画面には出さない）
        self.summary.setVisible(False)
        self.instructions = muted("チェックが付いているものがマスキングされます。機密ではないものはチェックを外してください。"
                                  "行をクリックして選ぶと、上の選択バーでまとめて変更できます。")
        top.addWidget(self.instructions)
        self.banner = Banner()
        top.addWidget(self.banner)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.files = QComboBox()
        self.files.setAccessibleName("ファイルで絞り込み")
        self.files.setMinimumWidth(200)
        tools.addWidget(self.files, 2)
        self.search = QLineEdit()
        self.search.setPlaceholderText("検索（文字列・分類・ファイル名）  Ctrl+F")
        self.search.setAccessibleName("検索")
        self.search.setClearButtonEnabled(True)
        tools.addWidget(self.search, 3)
        self.chip_review = button("⚠ 要確認", kind="chip", tip="確信度が低い候補や自動処理できない要素だけを表示",
                                  name="要確認だけを表示")
        self.chip_excluded = button("－ 対象外", kind="chip", tip="対象外にしたものだけを表示", name="対象外にしたものだけを表示")
        self.risk_chips = {}
        for b in (self.chip_review, self.chip_excluded):
            b.setCheckable(True)
            tools.addWidget(b)
        for r in RISK_ORDER:
            b = button(RISK_ICON[r], kind="chip", tip=f"リスク「{r}」だけを表示", name=f"リスク{r}で絞り込み")
            b.setCheckable(True)
            self.risk_chips[r] = b
            tools.addWidget(b)
        top.addLayout(tools)
        outer.addLayout(top)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(10)
        self.split = split
        # --- 左: 分類ごとの一覧（選択バー＋一覧）
        mid = QWidget()
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(28, 0, 4, 0)
        ml.setSpacing(6)
        self.selbar = QFrame()
        self.selbar.setProperty("role", "selbar")
        self.selbar.setAccessibleName("選択中の行とまとめて行う操作")
        sb = QHBoxLayout(self.selbar)
        sb.setContentsMargins(12, 6, 8, 6)
        sb.setSpacing(6)
        self.sel_label = QLabel("")
        self.sel_label.setProperty("role", "selinfo")
        self.sel_label.setWordWrap(True)
        self.sel_label.setMinimumWidth(160)
        sb.addWidget(self.sel_label, 1)
        self.btn_on = button("対象にする", tip="選んだ行をマスキング対象にします", name="選んだ行を対象にする")
        self.btn_off = button("対象外にする", tip="選んだ行をマスキングしません", name="選んだ行を対象外にする")
        self.cmb_method = QComboBox()
        self.cmb_method.setAccessibleName("置き換え方")
        self.cmb_method.setToolTip("選んだ行に適用する置き換え方")
        for m in Method:
            self.cmb_method.addItem(m.value, m)
        self.btn_method = button("置き換え方を変更",
                                 tip="選んだ行の置き換え方を、左で選んだ方式に変更します。"
                                     "分類の行（例：「氏名（36種類）」）を選ぶと、その分類の全項目が変わります",
                                 name="選んだ行の置き換え方を変更")
        self.btn_clear_sel = button("選択を解除", kind="link", name="行の選択を解除")
        for w in (self.btn_on, self.btn_off, self.cmb_method, self.btn_method, self.btn_clear_sel):
            sb.addWidget(w)
        # 選択バーは画面の幅いっぱいに置き、一覧の真上に常に表示する（ボタンが欠けないように）
        selwrap = QHBoxLayout()
        selwrap.setContentsMargins(28, 0, 28, 8)
        selwrap.addWidget(self.selbar)
        outer.addLayout(selwrap)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["内容", "回数", "リスク", "置き換え後", "状態"])
        self.tree.setAccessibleName("見つかった情報の一覧")
        self.tree.setAccessibleDescription("分類ごとにまとめています。チェックを外すとマスキングしません。"
                                           "行を選ぶと、一覧の上の選択バーでまとめて変更できます。")
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(False)     # 分類の行に色を付けて区切るため、しま模様は使わない
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setAllColumnsShowFocus(True)
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 4):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(3, QHeaderView.Interactive)
        self.tree.setColumnWidth(3, 150)
        h.setMinimumSectionSize(56)
        ml.addWidget(self.tree, 1)
        tl = QHBoxLayout()
        tl.setContentsMargins(2, 0, 2, 0)
        self.btn_expand = button("すべて開く", kind="link")
        self.btn_collapse = button("すべて閉じる", kind="link")
        tl.addStretch()
        tl.addWidget(self.btn_expand)
        tl.addWidget(self.btn_collapse)
        ml.addLayout(tl)
        split.addWidget(mid)
        # --- 右: 詳細
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(4, 0, 28, 0)
        self.right_layout = rl
        from .preview_widget import PreviewWidget
        self.side_tabs = QTabWidget()
        self.side_tabs.setAccessibleName("詳細とプレビュー")
        dw = QWidget()
        dl = QVBoxLayout(dw)
        dl.setContentsMargins(0, 10, 0, 0)
        self.detail = QTextBrowser()
        self.detail.setAccessibleName("選んだ情報の詳細")
        self.detail.setOpenLinks(False)
        dl.addWidget(self.detail, 1)
        self.btn_toggle = button("マスキングしない", icon="x")
        self.btn_learn_dict = button("次回も必ずマスキング", kind="ghost", icon="lock",
                                     tip="マスキング辞書に登録します（現在の用途の設定）")
        self.btn_learn_excl = button("次回から対象外", kind="ghost", icon="refresh",
                                     tip="除外辞書に登録します（現在の用途の設定）")
        self.btn_false_pos = button("誤検出として報告", kind="ghost", icon="x",
                                    tip="AIの指摘が誤りであることを記録し、今回は対象外にします（除外辞書の学習候補になります。承認するまで辞書は変わりません）")
        self.btn_false_pos.setVisible(False)
        # 左右に並べるときは 2 段（詳細欄を細くでき、一覧を広くとれる）、上下に並べるときは 1 段にする（v1.6.2）
        from PySide6.QtWidgets import QBoxLayout
        self.detail_btns = QBoxLayout(QBoxLayout.TopToBottom)
        self.detail_btns.setSpacing(4)
        row1 = QHBoxLayout()
        row1.addWidget(self.btn_toggle)
        row1.addStretch()
        row2 = QHBoxLayout()
        for b in (self.btn_learn_dict, self.btn_learn_excl, self.btn_false_pos):
            row2.addWidget(b)
        row2.addStretch()
        self.detail_btns.addLayout(row1)
        self.detail_btns.addLayout(row2)
        dl.addLayout(self.detail_btns)
        self.side_tabs.addTab(dw, icons.icon("info", W.PAL.muted), "詳細")
        pw = QWidget()
        pl = QVBoxLayout(pw)
        pl.setContentsMargins(0, 10, 0, 0)
        self.preview = PreviewWidget(win.job, compact=True)
        pl.addWidget(self.preview)
        self.side_tabs.addTab(pw, icons.icon("eye", W.PAL.muted), "プレビュー")
        rl.addWidget(self.side_tabs, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([800, 440])
        self.tree.setMinimumHeight(150)
        self.detail.setMinimumHeight(48)
        outer.addWidget(split, 1)
        outer.addSpacing(8)

        bar = QFrame()
        bar.setProperty("role", "actionbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(28, 10, 28, 10)
        self.btn_back = button("戻る", kind="ghost", icon="arrow_left", tip="ファイルの選択に戻ります")
        self.btn_add = button("見落としを追加", icon="plus", tip="検出されなかった文字列を手動で追加します")
        self.btn_prev_all = button("プレビュー", icon="eye", tip="保存後の内容を大きな画面で確認します")
        bl.addWidget(self.btn_back)
        bl.addWidget(self.btn_add)
        bl.addWidget(self.btn_prev_all)
        bl.addStretch()
        bl.addWidget(QLabel("保存先："))
        self.out_dir = QLineEdit()
        self.out_dir.setAccessibleName("保存先フォルダ")
        self.out_dir.setMinimumWidth(160)
        self.btn_out = button("変更", kind="ghost", icon="folder", tip="保存先フォルダを選びます", name="保存先を変更")
        bl.addWidget(self.out_dir)
        bl.addWidget(self.btn_out)
        self.btn_mask = button("マスキングして保存", kind="primary", icon="shield",
                               tip="チェックした情報を置き換えたファイルを保存し、自動で再検査します")
        bl.addWidget(self.btn_mask)
        outer.addWidget(bar)

        # --- 接続
        self.search.textChanged.connect(lambda *_: self._search_timer.start())
        for b in [self.chip_review, self.chip_excluded, *self.risk_chips.values()]:
            b.toggled.connect(self.rebuild)
        self.files.currentIndexChanged.connect(self._file_changed)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemSelectionChanged.connect(self._update_selbar)
        self.btn_clear_sel.clicked.connect(self.tree.clearSelection)
        self.tree.currentItemChanged.connect(self._show_detail)
        self.tree.currentItemChanged.connect(lambda *_: self._sync_preview())
        self.side_tabs.currentChanged.connect(lambda *_: self._sync_preview())
        self.preview.finding_clicked.connect(self._select_finding)
        self.preview.expand_requested.connect(self.open_preview)
        self.btn_prev_all.clicked.connect(self.open_preview)
        self.btn_expand.clicked.connect(self.tree.expandAll)
        self.btn_collapse.clicked.connect(self.tree.collapseAll)
        self.btn_on.clicked.connect(lambda: self._set_rows(True))
        self.btn_off.clicked.connect(lambda: self._set_rows(False))
        self.btn_method.clicked.connect(self._change_method)
        self.btn_toggle.clicked.connect(self._toggle_current)
        self.btn_learn_dict.clicked.connect(lambda: self._learn("dictionary"))
        self.btn_learn_excl.clicked.connect(lambda: self._learn("exclusion"))
        self.btn_false_pos.clicked.connect(lambda: self._learn("false_positive"))
        self.btn_back.clicked.connect(self.back_requested.emit)
        self.btn_add.clicked.connect(self._manual)
        self.btn_out.clicked.connect(self._pick_out)
        self.btn_mask.clicked.connect(lambda: self.mask_requested.emit(self.out_dir.text().strip()))
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.search.setFocus)

    # ------------------------------------------------------------ 読み込み
    def load(self):
        job = self.win.job
        if self.preview.job is not job:
            self.preview.set_job(job)
        else:
            self.preview.refresh()
        self.files.blockSignals(True)
        self.files.clear()
        self.files.addItem(f"📄 すべてのファイル（{len(job.all_findings())}件）", "")
        for f in job.files:
            risk = f"・リスク {RISK_ICON[f.risk.value]}" if f.risk else ""
            label = f"✖ {f.display_name}（処理できません）" if f.status == Status.FAILED else \
                f"{f.display_name}（{len(f.findings)}件{risk}）"
            self.files.addItem(label, f.display_name)
            self.files.setItemData(self.files.count() - 1, f.error or "／".join(f.risk_reasons) or f.path, Qt.ToolTipRole)
        self.files.setCurrentIndex(0)
        self.files.blockSignals(False)
        self._file = ""
        first = next((f for f in job.files if f.status != Status.FAILED), None)
        if first and not self.out_dir.text():
            self.out_dir.setText(os.path.join(os.path.dirname(first.path), "masked_output"))
        failed = [f for f in job.files if f.status == Status.FAILED]
        issues = [i for f in job.files for i in f.issues if i.level == "要確認"]
        if failed:
            self.banner.show_message("danger", f"{len(failed)} 件のファイルは処理できませんでした（"
                                     + "、".join(f"{f.display_name}：{f.error}" for f in failed[:3]) + "）。これらは保存されません。")
        elif issues:
            self.banner.show_message("warn", f"画像・埋め込みなど自動で検査できない部分が {len(issues)} 箇所あります。保存後に目視で確認してください。")
        else:
            self.banner.hide_banner()
        for i in job.job_issues:
            if i.level != "情報":
                self.banner.show_message("warn", i.message)
        self.rebuild()
        self.tree.setFocus()

    def _file_changed(self, idx):
        self._file = self.files.itemData(idx) or ""
        self.rebuild()

    def set_compact(self, on: bool):
        """文字を大きくした場合や画面が狭い場合は、一覧と詳細を上下に並べる。

        どちらの並びでもページ全体はスクロールさせず、一覧（と選択バー）を常に画面内に表示する（v1.6.2）。
        """
        vertical = self.split.orientation() == Qt.Vertical
        if on != vertical:
            self.split.setOrientation(Qt.Vertical if on else Qt.Horizontal)
            self._split_touched = False
            QTimer.singleShot(0, self._apply_split)
        from PySide6.QtWidgets import QBoxLayout
        self.detail_btns.setDirection(QBoxLayout.LeftToRight if on else QBoxLayout.TopToBottom)
        self.instructions.setVisible(not on)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # レイアウトが確定してから仕切りの位置を決める
        QTimer.singleShot(0, self._apply_split)

    def _apply_split(self):
        """一覧を広く、詳細を狭くする（利用者が仕切りを動かしていない間だけ）。"""
        if getattr(self, "_split_touched", False):
            return
        horiz = self.split.orientation() == Qt.Horizontal
        total = self.split.width() if horiz else self.split.height()
        if total <= 0:
            return
        r = 0.64 if horiz else 0.56
        self.split.setSizes([int(total * r), total - int(total * r)])
        if not hasattr(self, "_split_hooked"):
            self._split_hooked = True
            self.split.splitterMoved.connect(lambda *_: setattr(self, "_split_touched", True))

    # ------------------------------------------------------------ 選択バー（v1.6.2）
    def _update_selbar(self):
        """一覧の上の選択バーに、選んでいる行の内容を表示し、一括操作の有効・無効を切り替える。"""
        ids = self._selected_ids()
        active = bool(ids)
        for w in (self.btn_on, self.btn_off, self.cmb_method, self.btn_method, self.btn_clear_sel):
            w.setEnabled(active)
        if active:
            what = describe_targets(self.win.job.all_findings(), ids)
            text = f"選択中：{what}"
        else:
            text = "行をクリックして選ぶと、ここでまとめて変更できます（Ctrl／Shift で複数選択。分類の行を選ぶと分類ごと）"
        self.sel_label.setText(text)
        if self.selbar.property("active") != active:
            self.selbar.setProperty("active", active)
            for w in (self.selbar, self.sel_label):
                w.style().unpolish(w)
                w.style().polish(w)
        if active:
            announce(self.sel_label, text)

    def _reveal_selection(self):
        """操作後も、選んだ行が見える位置にスクロールする。"""
        items = self.tree.selectedItems()
        if items:
            self.tree.scrollToItem(items[0])

    def _findings(self):
        fs = [f for f in self.win.job.all_findings() if not self._file or f.file == self._file]
        q = self.search.text().strip().lower()
        risks = {r for r, b in self.risk_chips.items() if b.isChecked()}
        out = []
        for f in fs:
            if self.chip_review.isChecked() and f.status != Status.NEEDS_REVIEW:
                continue
            if self.chip_excluded.isChecked() and f.selected:
                continue
            if risks and f.risk.value not in risks:
                continue
            if q and q not in f"{f.text} {get_category(f.category).name} {f.file} {f.replacement}".lower():
                continue
            out.append(f)
        return out

    def rebuild(self):
        p = self.win.pal
        self._building = True
        expanded = {self.tree.topLevelItem(i).data(0, ROLE_KIND) for i in range(self.tree.topLevelItemCount())
                    if self.tree.topLevelItem(i).isExpanded()}
        # 絞り込みで作り直しても、選んでいた行（分類＋文字列）を選んだままにする
        selected_keys = {self._row_key(it) for it in self.tree.selectedItems()}
        self.tree.blockSignals(True)
        self.tree.clear()
        self.tree.blockSignals(False)
        groups: dict[str, dict[str, list]] = {}
        for f in self._findings():
            groups.setdefault(f.category, {}).setdefault(norm(f.text), []).append(f)
        cat_order = sorted(groups, key=lambda c: (-max(f.risk.order for v in groups[c].values() for f in v),
                                                  get_category(c).name))
        for cid in cat_order:
            items = groups[cid]
            allf = [f for v in items.values() for f in v]
            top_risk = max(allf, key=lambda f: f.risk.order).risk.value
            parent = QTreeWidgetItem([f"{get_category(cid).name}（{len(items)}種類）", str(len(allf)),
                                      RISK_ICON[top_risk], "", ""])
            parent.setData(0, ROLE_KIND, cid)
            parent.setForeground(2, QBrush(QColor(color(p, RISK_COLOR[top_risk]))))
            parent.setToolTip(0, f"{get_category(cid).name}（{len(items)}種類・{len(allf)}箇所）")
            parent.setData(0, ROLE_IDS, [f.id for f in allf])
            parent.setFlags(parent.flags() | Qt.ItemIsUserCheckable)
            f0 = parent.font(0)
            f0.setBold(True)
            for c in range(5):
                parent.setFont(c, f0)
            parent.setForeground(1, QBrush(QColor(p.muted)))
            parent.setForeground(4, QBrush(QColor(p.muted)))
            self.tree.addTopLevelItem(parent)
            for key, fs in sorted(items.items(), key=lambda kv: (-max(f.risk.order for f in kv[1]), -len(kv[1]))):
                self._add_child(parent, fs, p)
            self._update_parent(parent)
            parent.setExpanded(cid in expanded or len(groups) <= 6)
        self._building = False
        self._update_summary()
        if self.tree.topLevelItemCount():
            from PySide6.QtCore import QItemSelectionModel
            # 先頭の行を「現在の行」にして詳細を表示するが、選択（一括操作の対象）にはしない
            self.tree.setCurrentItem(self.tree.topLevelItem(0), 0, QItemSelectionModel.NoUpdate)
            if selected_keys:
                self._restore_selection(selected_keys)
        else:
            self.detail.setHtml("<p>表示する項目がありません。絞り込み条件を確認してください。</p>")
        self._update_selbar()

    @staticmethod
    def _row_key(it):
        kind = it.data(0, ROLE_KIND)
        return (kind, None) if kind != "item" else (it.parent().data(0, ROLE_KIND) if it.parent() else None, it.text(0))

    def _restore_selection(self, keys):
        self.tree.blockSignals(True)
        it_iter = []
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            it_iter.append(parent)
            it_iter += [parent.child(j) for j in range(parent.childCount())]
        for it in it_iter:
            if self._row_key(it) in keys:
                it.setSelected(True)
        self.tree.blockSignals(False)

    def _add_child(self, parent, fs, p):
        f = fs[0]
        risk = max(fs, key=lambda x: x.risk.order).risk.value
        review = any(x.status == Status.NEEDS_REVIEW for x in fs)
        sel = [x.selected for x in fs]
        state = "－ 対象外" if not any(sel) else ("⚠ 要確認" if review else "● マスキング")
        repl = (f.replacement or "（削除）") if any(sel) else "（そのまま残す）"
        it = QTreeWidgetItem([f.text.replace("\n", " ⏎ ")[:120], str(len(fs)), RISK_ICON[risk], repl, state])
        it.setData(0, ROLE_IDS, [x.id for x in fs])
        it.setData(0, ROLE_KIND, "item")
        it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
        it.setCheckState(0, Qt.Checked if all(sel) else Qt.Unchecked if not any(sel) else Qt.PartiallyChecked)
        # 赤は分類の行（最も高いリスク）だけに使い、各行のリスクは控えめな色で示す（記号＋文字は残す）
        it.setForeground(1, QBrush(QColor(p.muted)))
        it.setForeground(2, QBrush(QColor(p.muted)))
        it.setToolTip(0, f.text)
        parent.addChild(it)
        self._color_row(it, any(sel), review)

    def _color_row(self, it, on: bool, review: bool):
        """置き換え後・状態の列を、意味に合わせた色にする（マスキング＝緑、対象外＝灰、要確認＝橙）。"""
        p = self.win.pal
        state = QColor(p.muted if not on else (p.warn if review else p.ok))
        it.setForeground(4, QBrush(state))
        it.setForeground(3, QBrush(QColor(p.text if on else p.muted)))

    def _update_parent(self, parent):
        n = parent.childCount()
        checked = unchecked = 0
        for i in range(n):
            s = parent.child(i).checkState(0)
            if s == Qt.Checked:
                checked += 1
            elif s == Qt.Unchecked:
                unchecked += 1
        st = Qt.Checked if checked == n else Qt.Unchecked if unchecked == n else Qt.PartiallyChecked
        prev = self._building
        self._building = True
        if parent.checkState(0) != st:
            parent.setCheckState(0, st)
        t = f"{n - unchecked}/{n} 種類"
        if parent.text(4) != t:
            parent.setText(4, t)
        self._building = prev

    # ------------------------------------------------------------ プレビュー連携
    def _current_file_and_finding(self):
        it = self.tree.currentItem()
        fmap = {f.id: f for f in self.win.job.all_findings()}
        fid = None
        if it is not None:
            ids = it.data(0, ROLE_IDS) or []
            fs = [fmap[i] for i in ids if i in fmap]
            if self._file:
                fs = [f for f in fs if f.file == self._file] or fs
            if fs:
                fid = fs[0].id
                name = fs[0].file
                return next((x for x in self.win.job.files if x.display_name == name), None), fid
        name = self._file
        fj = next((x for x in self.win.job.files if x.display_name == name), None) if name else \
            next((x for x in self.win.job.files if x.doc_state is not None), None)
        return fj, None

    def _sync_preview(self):
        if self.side_tabs.currentIndex() != 1:
            return
        fj, fid = self._current_file_and_finding()
        if fj is not None:
            self.preview.show_file(fj, fid)

    def _select_finding(self, fid: int):
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            for j in range(parent.childCount()):
                it = parent.child(j)
                if fid in (it.data(0, ROLE_IDS) or []):
                    parent.setExpanded(True)
                    self.tree.setCurrentItem(it)
                    self.tree.scrollToItem(it)
                    return

    def open_preview(self):
        from .preview_widget import PreviewDialog
        fj, fid = self._current_file_and_finding()
        PreviewDialog(self, self.win.job, fj, fid).exec()

    def _refresh_texts(self):
        """選択・方式の変更後に置き換え後の文字列（仮名の番号）を更新する。"""
        fmap = {f.id: f for f in self.win.job.all_findings()}
        self._building = True
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            for j in range(parent.childCount()):
                it = parent.child(j)
                fs = [fmap[x] for x in it.data(0, ROLE_IDS) if x in fmap]
                if not fs:
                    continue
                self._apply_row(it, fs)
            self._update_parent(parent)
        self._building = False
        self._update_summary()
        self._show_detail(self.tree.currentItem(), None)
        self.preview.refresh()

    def _apply_row(self, it, fs, repl: bool = True):
        """1行の表示を更新する（変わった所だけ書き換えて再描画を減らす）。"""
        sel = [x.selected for x in fs]
        st = Qt.Checked if all(sel) else Qt.Unchecked if not any(sel) else Qt.PartiallyChecked
        if it.checkState(0) != st:
            it.setCheckState(0, st)
        if repl:
            t3 = (fs[0].replacement or "（削除）") if any(sel) else "（そのまま残す）"
            if it.text(3) != t3:
                it.setText(3, t3)
        review = any(x.status == Status.NEEDS_REVIEW for x in fs)
        t4 = "－ 対象外" if not any(sel) else ("⚠ 要確認" if review else "● マスキング")
        if it.text(4) != t4:
            it.setText(4, t4)
            self._color_row(it, any(sel), review)

    def _quick_update(self, item):
        """チェックした行（と親）だけ先に表示を更新する。置き換え後の番号は flush で確定。"""
        fmap = {f.id: f for f in self.win.job.all_findings()}
        prev = self._building
        self._building = True
        rows = [item] if item.data(0, ROLE_KIND) == "item" else [item.child(i) for i in range(item.childCount())]
        for it in rows:
            fs = [fmap[x] for x in (it.data(0, ROLE_IDS) or []) if x in fmap]
            if fs:
                if not any(f.selected for f in fs):
                    it.setText(3, "（そのまま残す）")
                elif it.text(3) == "（そのまま残す）":
                    it.setText(3, "（反映中…）")
                self._apply_row(it, fs, repl=False)
        parent = item if item.data(0, ROLE_KIND) != "item" else item.parent()
        if parent is not None:
            self._update_parent(parent)
        self._building = prev
        self._update_summary()

    def flush(self):
        """保留中の変更（仮名の振り直し・全行の置き換え表示・プレビュー）を確定する。"""
        if not getattr(self, "_dirty", False):
            return
        self._pending.stop()
        self._dirty = False
        self.win.job.recompute()
        self._refresh_texts()

    def _update_summary(self):
        job = self.win.job
        fs = job.all_findings()
        on = sum(f.selected for f in fs)
        crit = sum(1 for f in fs if f.risk.value == "最高")
        review = sum(1 for f in fs if f.status == Status.NEEDS_REVIEW)
        uniq = len({(f.category, norm(f.text)) for f in fs})
        text = (f"{len(job.files)} ファイルから {len(fs)} 箇所（{uniq} 種類）見つかりました。"
                f"マスキング対象：{on} 箇所。")
        if crit:
            text += f"　▲▲ リスク最高：{crit} 箇所。"
        if review:
            text += f"　⚠ 要確認：{review} 箇所。"
        self.summary.setText(text)
        self.pill_total.setText(f"{len(fs)} 箇所・{uniq} 種類（{len(job.files)} ファイル）")
        self.pill_on.setText(f"● マスキング対象 {on}")
        self.pill_crit.setText(f"▲▲ 最高 {crit}")
        self.pill_crit.setVisible(bool(crit))
        self.pill_review.setText(f"⚠ 要確認 {review}")
        self.pill_review.setVisible(bool(review))
        self.title.setAccessibleDescription(text)
        self.btn_mask.setEnabled(any(f.status != Status.FAILED for f in job.files))

    # ------------------------------------------------------------ 操作
    def _item_changed(self, item, col):
        if self._building or col != 0:
            return
        ids = item.data(0, ROLE_IDS) or []
        on = item.checkState(0) != Qt.Unchecked
        if item.data(0, ROLE_KIND) != "item" and not on:
            if not self._confirm_off(ids):
                self._building = True
                item.setCheckState(0, Qt.Checked)
                self._building = False
                return
        self.win.job.set_selected(ids, on, recompute=False)
        self._dirty = True
        self._quick_update(item)
        self._pending.start()
        announce(self.summary, ("対象にしました：" if on else "対象外にしました：") + item.text(0))

    def _confirm_off(self, ids) -> bool:
        fmap = {f.id: f for f in self.win.job.all_findings()}
        high = [fmap[i] for i in ids if i in fmap and fmap[i].risk.is_high]
        if not high:
            return True
        return QMessageBox.question(self, "確認", f"リスクが高い情報 {len(high)} 箇所を含めて対象外にします。よろしいですか？",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def _selected_ids(self):
        # 一括操作は、一覧で選択（強調表示）された行だけを対象にする。
        # 選択がないときに「最後にクリックした行」へ黙って適用すると、利用者が意図しない行だけが変わるため（v1.6.2）
        ids = []
        for it in self.tree.selectedItems():
            ids += it.data(0, ROLE_IDS) or []
        return list(dict.fromkeys(ids))

    NO_SELECTION = ("一覧で行を選んでから押してください（行の文字の部分をクリックすると選択されます。Shift／Ctrl で複数選択、"
                    "分類の行（例：「氏名（36種類）」）を選ぶとその分類の全項目が対象になります）。")

    def _set_rows(self, on):
        ids = self._selected_ids()
        if not ids:
            self.banner.show_message("info", self.NO_SELECTION)
            return
        if not on and not self._confirm_off(ids):
            return
        self.win.job.set_selected(ids, on)
        self._refresh_texts()
        self._reveal_selection()
        what = describe_targets(self.win.job.all_findings(), ids)
        self.banner.show_message("ok", f"{what}を{'マスキング対象にしました' if on else '対象外にしました'}。")

    def _change_method(self):
        ids = self._selected_ids()
        if not ids:
            self.banner.show_message("info", self.NO_SELECTION)
            return
        # PySide6 は str を継承した Enum を項目データから取り出すと、ただの str で返す。Method に戻してから使う
        m = Method(self.cmb_method.currentData())
        custom = ""
        if m == Method.CUSTOM:
            custom, ok = QInputDialog.getText(self, "任意の文字に置き換え", "置き換え後の文字列：")
            if not ok:
                return
        n = self.win.job.set_method(ids, m, custom)
        self._refresh_texts()
        self._reveal_selection()
        what = describe_targets(self.win.job.all_findings(), ids)
        if n < len(ids):
            self.banner.show_message("info", f"{what}のうち、パスワード等の認証情報以外を「{m.value}」に変更しました"
                                             "（認証情報は、安全のため「固定文字置換」か「完全削除」だけ選べます）。")
        else:
            self.banner.show_message("ok", f"{what}の置き換え方を「{m.value}」に変更しました。")

    def _toggle_current(self):
        it = self.tree.currentItem()
        if it is None:
            return
        on = it.checkState(0) == Qt.Unchecked
        it.setCheckState(0, Qt.Checked if on else Qt.Unchecked)

    def _learn(self, kind):
        it = self.tree.currentItem()
        if it is None or it.data(0, ROLE_KIND) != "item":
            self.banner.show_message("info", "一覧で情報（分類の下の行）を選んでから押してください。")
            return
        fmap = {f.id: f for f in self.win.job.all_findings()}
        f = fmap.get((it.data(0, ROLE_IDS) or [None])[0])
        if f is None:
            return
        store = self.win.store
        prof = self.win.job.profile
        ids = it.data(0, ROLE_IDS)
        if f.detect_method in self.win.job.AI_METHODS and kind in ("dictionary", "false_positive"):
            # v1.4.0: AIの指摘は辞書へ直接登録せず「学習候補」にする（保存後、設定画面で承認したものだけ反映）
            if get_category(f.category).is_credential:
                if kind == "false_positive":
                    self.win.job.ai_feedback(ids, "exclude")
                    self._refresh_texts()
                self.banner.show_message("warn", "パスワード等の認証情報は、学習候補（辞書・除外辞書）に保存しません。")
                return
            self.win.job.ai_feedback(ids, kind)
            if kind == "false_positive":
                self._refresh_texts()
                msg = f"「{f.text}」を誤検出として記録し、今回は対象外にしました。"
            else:
                msg = f"「{f.text}」を辞書登録の候補にしました（今回はマスキングします）。"
            self.banner.show_message("ok", msg + " 保存後に表示される「学習候補として保存」→ 設定画面の「学習候補」で承認すると次回から反映されます。")
            return
        if kind == "exclusion" and get_category(f.category).is_credential:
            self.banner.show_message("warn", "パスワード等の認証情報は除外辞書に登録できません。")
            return
        if kind == "dictionary":
            if f.text not in {e.get("text") for e in prof.dictionary}:
                prof.dictionary.append({"text": f.text, "category": f.category})
            msg = f"「{f.text}」を用途「{prof.name}」のマスキング辞書に登録しました。"
        else:
            if f.text not in prof.exclusions:
                prof.exclusions.append(f.text)
            self.win.job.set_selected(it.data(0, ROLE_IDS), False)
            self._refresh_texts()
            msg = f"「{f.text}」を用途「{prof.name}」の除外辞書に登録し、今回も対象外にしました。"
        try:
            store.save()
        except OSError:
            msg += "（設定の保存に失敗しました）"
        self.banner.show_message("ok", msg + " 設定画面の「辞書」でいつでも取り消せます。")

    def _manual(self):
        dlg = ManualAddDialog(self)
        if dlg.exec() != QDialog.Accepted or not dlg.text.text().strip():
            return
        n = self.win.job.add_manual(dlg.text.text(), dlg.cat.currentData())
        self.load()
        if n:
            self.banner.show_message("ok", f"「{dlg.text.text().strip()}」を {n} 箇所追加しました。")
        else:
            self.banner.show_message("info", "一致する箇所が見つかりませんでした。次回以降のために、設定の「辞書」へ登録することもできます。")

    def _pick_out(self):
        d = QFileDialog.getExistingDirectory(self, "保存先フォルダを選ぶ", self.out_dir.text())
        if d:
            self.out_dir.setText(d)

    # ------------------------------------------------------------ 詳細表示
    def _show_detail(self, cur, prev=None):
        p = self.win.pal
        e = html.escape
        if cur is None:
            self.detail.clear()
            return
        fmap = {f.id: f for f in self.win.job.all_findings()}
        fs = [fmap[i] for i in (cur.data(0, ROLE_IDS) or []) if i in fmap]
        if not fs:
            return
        if cur.data(0, ROLE_KIND) != "item":
            cat = get_category(cur.data(0, ROLE_KIND))
            self.detail.setHtml(f"<h3>{e(cat.name)}</h3><p>グループ：{e(cat.group)}<br>見つかった数：{len(fs)} 箇所</p>"
                                f"<p>分類の行のチェックで、この分類をまとめて対象／対象外にできます。</p>")
            self.btn_toggle.setText("この分類をまとめて切り替える")
            self.btn_false_pos.setVisible(False)
            return
        f = max(fs, key=lambda x: x.risk.order)  # 最もリスクが高い出現箇所を代表として表示（一覧のリスク列と一致させる）
        on = any(x.selected for x in fs)
        is_ai = any(x.detect_method in self.win.job.AI_METHODS for x in fs)
        self.btn_false_pos.setVisible(is_ai)
        self.btn_learn_dict.setText("辞書登録の候補にする" if is_ai else "次回も必ずマスキング")
        self.btn_toggle.setText("この情報をマスキングしない" if on else "この情報をマスキングする")
        risk_col = color(p, RISK_COLOR[f.risk.value])
        parts = [f"<h3 style='margin-bottom:4px'>{e(f.text[:200])}</h3>",
                 f"<p><b>分類：</b>{e(get_category(f.category).name)}　<b>見つかった数：</b>{len(fs)} 箇所<br>",
                 f"<b>リスク：</b><span style='color:{risk_col}'><b>{e(RISK_ICON[f.risk.value])}</b></span><br>",
                 f"<span style='color:{p.muted}'>{e(f.risk_reason)}</span><br>",
                 f"<b>置き換え後：</b>{e(f.replacement if on else '（そのまま残す）') or '（削除）'}"
                 f"（{e(f.method.value if on else '対象外')}）<br>",
                 f"<b>見つけ方：</b>{e(f.detect_method.value)}（確信度 {f.confidence:.2f}）</p>"]
        if f.note:
            parts.append(f"<p style='color:{p.warn}'>⚠ {e(f.note)}</p>")
        parts.append("<p><b>出てくる場所</b></p>")
        files = {x.display_name: x for x in self.win.job.files}
        for x in fs[:15]:
            fj = files.get(x.file)
            seg = fj.segment_map().get(x.segment_id) if fj else None
            ctx = ""
            if seg is not None:
                a, b = max(0, x.start - 50), min(len(seg.text), x.end + 50)
                ctx = (e(seg.text[a:x.start]) + f"<b style='background:{p.selection}'>" + e(seg.text[x.start:x.end])
                       + "</b>" + e(seg.text[x.end:b])).replace("\n", " ⏎ ")
            parts.append(f"<p>📄 {e(x.file)} ／ {e(x.location.display() if x.location else '')}<br>"
                         f"<span style='color:{p.muted}'>…{ctx}…</span></p>")
        if len(fs) > 15:
            parts.append(f"<p>ほか {len(fs) - 15} 箇所</p>")
        self.detail.setHtml("".join(parts))
