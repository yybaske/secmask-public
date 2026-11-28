"""設定画面：用途（プロファイル）・検出ルール・辞書・学習候補・ルールパック・ローカルAI・表示の管理。

日常の作業（手順①〜③）と管理作業を分け、左のメニューから項目を選ぶ構成にしている。
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit,
                               QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget)

from ..core.categories import CATEGORIES, CREDENTIAL_ALLOWED_METHODS, get_category
from ..core.config import Rule, import_word_list
from ..core.engine import DetectionEngine
from ..core.models import Location, Method, Segment

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QFrame

from .settings_extra import SettingsExtraMixin
from .theme import RISK_ICON, RISK_ORDER
from .widgets import Banner, button, heading, muted

TYPE_NAMES = {"regex": "正規表現", "dictionary": "辞書", "context": "項目名＋値", "builtin": "組み込み検出器"}


class RuleDialog(QDialog):
    def __init__(self, parent, store, profile, rule: Rule | None = None):
        super().__init__(parent)
        self.store, self.profile = store, profile
        self.setWindowTitle("検出ルールの編集" if rule else "検出ルールの追加")
        self.resize(640, 520)
        lay = QFormLayout(self)
        self.name = QLineEdit(rule.name if rule else "")
        self.cat = QComboBox()
        for cid, c in CATEGORIES.items():
            self.cat.addItem(f"{c.name}（{c.group}）", cid)
        self.cat.setCurrentIndex(max(0, self.cat.findData(rule.category if rule else "CUSTOM")))
        self.type = QComboBox()
        for k in ("regex", "dictionary", "context"):
            self.type.addItem(TYPE_NAMES[k], k)
        self.type.setCurrentIndex(max(0, self.type.findData(rule.type if rule else "regex")))
        self.pattern = QPlainTextEdit(rule.pattern if rule else "")
        self.pattern.setPlaceholderText("正規表現の例: KKS-\\d{4}-\\d{4}")
        self.words = QPlainTextEdit("\n".join((rule.entries or rule.labels) if rule else []))
        self.words.setPlaceholderText("辞書: マスクする語句を1行に1つ ／ 項目名＋値: 項目名（ラベル）を1行に1つ")
        self.ignore_case = QCheckBox("大文字・小文字を区別しない")
        self.ignore_case.setChecked("i" in (rule.flags if rule else ""))
        self.conf = QDoubleSpinBox()
        self.conf.setRange(0.05, 1.0)
        self.conf.setSingleStep(0.05)
        self.conf.setValue(rule.confidence if rule else 0.9)
        self.sample = QLineEdit()
        self.sample.setPlaceholderText("ここにテスト用の文章を入力すると一致箇所を表示します")
        self.result = QLabel("")
        self.result.setWordWrap(True)
        for lbl, w in (("名前：", self.name), ("分類：", self.cat), ("種別：", self.type), ("正規表現：", self.pattern),
                       ("語句・項目名：", self.words), ("", self.ignore_case), ("確信度：", self.conf),
                       ("テスト：", self.sample), ("", self.result)):
            lay.addRow(lbl, w)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("保存")
        bb.button(QDialogButtonBox.Cancel).setText("キャンセル")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)
        self.rule_id = rule.id if rule else ""
        self.sample.textChanged.connect(self._test)
        self.type.currentIndexChanged.connect(self._toggle)
        self._toggle()

    def _toggle(self):
        t = self.type.currentData()
        self.pattern.setEnabled(t == "regex")
        self.words.setEnabled(t != "regex")

    def build(self) -> Rule:
        t = self.type.currentData()
        words = [w.strip() for w in self.words.toPlainText().splitlines() if w.strip()]
        return Rule(id=self.rule_id, name=self.name.text().strip() or "利用者定義ルール", category=self.cat.currentData(),
                    type=t, pattern=self.pattern.toPlainText().strip() if t == "regex" else "",
                    flags="i" if self.ignore_case.isChecked() else "",
                    entries=words if t == "dictionary" else [], labels=words if t == "context" else [],
                    value="line" if self.cat.currentData() in ("PERSON", "COMPANY", "CUSTOMER", "ADDRESS", "PROJECT") else "token",
                    confidence=self.conf.value(), builtin_rule=False)

    def _test(self):
        r = self.build()
        err = r.validate()
        if err:
            self.result.setText(f"⚠ {err}")
            return
        try:
            r.id = "test"
            eng = DetectionEngine(self.store, self.profile, [r])
            eng.rules = [r]
            eng._compiled = [(rr, fn) for rr, fn in eng._compiled if rr.id == "test"]
            seg = Segment(text=self.sample.text(), location=Location(file="test"))
            hits = [f.text for f in eng.detect_segment(seg, "test")]
            self.result.setText("一致：" + "、".join(f"「{h}」" for h in hits) if hits else "一致なし")
        except re.error as e:
            self.result.setText(f"⚠ 正規表現の誤り: {e}")

    def _ok(self):
        err = self.build().validate()
        if err:
            QMessageBox.warning(self, "入力エラー", err)
            return
        self.accept()


class NavTabs(QWidget):
    """左のメニュー＋右の内容（タブより項目名が読みやすく、キーボードの上下キーで移動できる）。"""

    def __init__(self):
        super().__init__()
        from PySide6.QtWidgets import QListWidget, QStackedWidget
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.nav = QListWidget()
        self.nav.setProperty("role", "nav")
        self.nav.setAccessibleName("設定の項目")
        self.nav.setFixedWidth(230)
        self.stack = QStackedWidget()
        lay.addWidget(self.nav)
        lay.addWidget(self.stack, 1)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)

    def addTab(self, w, title):
        from .widgets import Card
        outer = QWidget()
        ov = QVBoxLayout(outer)
        ov.setContentsMargins(8, 4, 24, 12)
        wrap = Card(shadow=False)
        wrap.lay.addWidget(heading(title, 2))
        wrap.lay.addWidget(w, 1)
        ov.addWidget(wrap)
        wrap = outer
        self.nav.addItem(title)
        self.stack.addWidget(wrap)
        if self.nav.count() == 1:
            self.nav.setCurrentRow(0)

    def setCurrentIndex(self, i):
        self.nav.setCurrentRow(i)


class SettingsPage(SettingsExtraMixin, QWidget):
    profiles_changed = Signal()
    close_requested = Signal()
    ui_changed = Signal()

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.store = win.store
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        head = QWidget()
        lay = QVBoxLayout(head)
        lay.setContentsMargins(28, 16, 28, 8)
        lay.addWidget(heading("設定"))
        lay.addWidget(muted("検出のしかたや置き換え方を用途ごとに調整します。変更後は「保存」を押してください。"))
        self.banner = Banner()
        lay.addWidget(self.banner)
        outer.addWidget(head)

        prow = QHBoxLayout()
        prow.addWidget(QLabel("編集する用途（プロファイル）："))
        self.cmb = QComboBox()
        self.cmb.setAccessibleName("編集するプロファイル")
        self.cmb.setMinimumWidth(220)
        prow.addWidget(self.cmb)
        self.b_new = QPushButton("新規作成")
        self.b_dup = QPushButton("複製")
        self.b_ren = QPushButton("名前変更")
        self.b_del = QPushButton("削除")
        self.b_exp = QPushButton("設定をエクスポート…")
        self.b_imp = QPushButton("設定をインポート…")
        self.b_save = button("保存する", kind="primary", tip="設定を保存します（Ctrl+S）")
        for b in (self.b_new, self.b_dup, self.b_ren, self.b_del):
            prow.addWidget(b)
        prow.addStretch()
        for b in (self.b_exp, self.b_imp):
            prow.addWidget(b)
        lay.addLayout(prow)
        self.lbl_dirty = QLabel("")
        self.lbl_dirty.setWordWrap(True)
        lay.addWidget(self.lbl_dirty)

        self.tabs = NavTabs()
        outer.addWidget(self.tabs, 1)
        self._build_cat_tab()
        self._build_rule_tab()
        self._build_dict_tab()
        self._build_excl_tab()
        self._build_general_tab()
        self._build_feedback_tab()
        self._build_pack_tab()
        self._build_ai_tab()
        self._build_display_tab()
        self.t_cat.itemChanged.connect(self.mark_dirty)

        bar = QFrame()
        bar.setProperty("role", "actionbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(28, 10, 28, 10)
        self.b_close = button("◀ 作業に戻る")
        bl.addWidget(self.b_close)
        bl.addStretch()
        bl.addWidget(self.b_save)
        outer.addWidget(bar)
        self.b_close.clicked.connect(self.close_requested.emit)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save)

        self.cmb.currentIndexChanged.connect(self.load_profile)
        self.b_new.clicked.connect(lambda: self._new(False))
        self.b_dup.clicked.connect(lambda: self._new(True))
        self.b_ren.clicked.connect(self._rename)
        self.b_del.clicked.connect(self._delete)
        self.b_save.clicked.connect(self.save)
        self.b_exp.clicked.connect(self._export)
        self.b_imp.clicked.connect(self._import)
        self.reload_profiles()

    @property
    def profile(self):
        return self.store.profile(self.cmb.currentData())

    def mark_dirty(self, *_):
        self.lbl_dirty.setText("⚠ 保存していない変更があります。画面下の「保存する」を押してください。")

    # ------------------------------------------------------------ タブ構築
    def _build_cat_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("分類ごとに検出の有効/無効とマスキング方式を設定します。認証情報は「固定文字置換」または「完全削除」のみ選択できます。"))
        self.t_cat = QTableWidget(0, 8)
        self.t_cat.setHorizontalHeaderLabels(["検出する", "分類", "グループ", "リスク（変更可）", "置き換え方", "固定文字", "任意の置換文字", "部分マスク（先頭/末尾の残す桁）"])
        self.t_cat.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.t_cat.horizontalHeader().setStretchLastSection(True)
        sc = float(self.store.settings.get("ui", {}).get("font_scale", 1.0))
        self.t_cat.verticalHeader().setDefaultSectionSize(int(44 * sc))
        self.t_cat.verticalHeader().setVisible(False)
        for col, wd in ((3, 190), (4, 170), (5, 120), (6, 140)):
            self.t_cat.horizontalHeader().setSectionResizeMode(col, QHeaderView.Interactive)
            self.t_cat.setColumnWidth(col, int(wd * sc))
        self.t_cat.setAccessibleName("分類別設定")
        v.addWidget(self.t_cat)
        self.tabs.addTab(w, "検出する情報と置き換え方")

    def _build_rule_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        self.rule_search = QLineEdit()
        self.rule_search.setPlaceholderText("ルール名・分類で検索")
        row.addWidget(self.rule_search)
        self.b_radd = QPushButton("＋ ルールを追加")
        self.b_redit = QPushButton("編集")
        self.b_rdel = QPushButton("削除")
        for b in (self.b_radd, self.b_redit, self.b_rdel):
            row.addWidget(b)
        v.addLayout(row)
        self.t_rule = QTableWidget(0, 6)
        self.t_rule.setHorizontalHeaderLabels(["有効", "ルール名", "分類", "種別", "内容", "確信度"])
        self.t_rule.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.t_rule.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t_rule.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.t_rule.verticalHeader().setVisible(False)
        self.t_rule.setAccessibleName("検出ルール一覧")
        v.addWidget(self.t_rule)
        v.addWidget(QLabel("組み込みルールは有効/無効のみ変更できます。ServiceNow 用ルール（インスタンス・sys_id・MID Server・Scope・ドメイン）も個別に切り替えられます。"))
        self.tabs.addTab(w, "検出ルール")
        self.rule_search.textChanged.connect(self._fill_rules)
        self.b_radd.clicked.connect(self._rule_add)
        self.b_redit.clicked.connect(self._rule_edit)
        self.b_rdel.clicked.connect(self._rule_del)
        self.t_rule.itemChanged.connect(self._rule_toggled)

    def _build_dict_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("必ずマスキングしたい語句（顧客名・製品コード名など）を登録します。"))
        row = QHBoxLayout()
        self.d_text = QLineEdit()
        self.d_text.setPlaceholderText("語句")
        self.d_cat = QComboBox()
        for cid, c in CATEGORIES.items():
            self.d_cat.addItem(c.name, cid)
        self.d_cat.setCurrentIndex(self.d_cat.findData("CUSTOM"))
        b_add = QPushButton("追加")
        b_del = QPushButton("選択を削除")
        b_imp = QPushButton("カスタム辞書をインポート…")
        for x in (self.d_text, self.d_cat, b_add, b_del, b_imp):
            row.addWidget(x)
        v.addLayout(row)
        self.t_dict = QTableWidget(0, 2)
        self.t_dict.setHorizontalHeaderLabels(["語句", "分類"])
        self.t_dict.verticalHeader().setVisible(False)
        self.t_dict.setAccessibleName("マスキング辞書の語句")
        self.t_dict.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.t_dict.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t_dict.setEditTriggers(QAbstractItemView.NoEditTriggers)
        v.addWidget(self.t_dict)
        self.tabs.addTab(w, "マスキング辞書")
        b_add.clicked.connect(self._dict_add)
        self.d_text.returnPressed.connect(self._dict_add)
        b_del.clicked.connect(self._dict_del)
        b_imp.clicked.connect(self._dict_import)

    def _build_excl_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("マスキングしない語句（標準テーブル名・一般用語など）。「re:」で始めると正規表現として扱います。"))
        h = QHBoxLayout()
        col1, col2 = QVBoxLayout(), QVBoxLayout()
        col1.addWidget(QLabel("このプロファイル専用"))
        self.l_excl = QListWidget()
        self.l_excl.setAccessibleName("プロファイル専用の除外語")
        col1.addWidget(self.l_excl)
        col2.addWidget(QLabel("全プロファイル共通（ServiceNow標準テーブル名等）"))
        self.l_gexcl = QListWidget()
        self.l_gexcl.setAccessibleName("共通の除外語")
        col2.addWidget(self.l_gexcl)
        h.addLayout(col1)
        h.addLayout(col2)
        v.addLayout(h)
        row = QHBoxLayout()
        self.e_text = QLineEdit()
        self.e_text.setPlaceholderText("除外する語句")
        self.e_global = QCheckBox("共通に追加")
        b_add = QPushButton("追加")
        b_del = QPushButton("選択を削除")
        b_imp = QPushButton("インポート…")
        for x in (self.e_text, self.e_global, b_add, b_del, b_imp):
            row.addWidget(x)
        v.addLayout(row)
        self.tabs.addTab(w, "除外辞書")
        b_add.clicked.connect(self._excl_add)
        self.e_text.returnPressed.connect(self._excl_add)
        b_del.clicked.connect(self._excl_del)
        b_imp.clicked.connect(self._excl_import)

    def _build_general_tab(self):
        w = QWidget()
        f = QFormLayout(w)
        self.s_min = QDoubleSpinBox()
        self.s_min.setRange(0.05, 1.0)
        self.s_min.setSingleStep(0.05)
        self.s_review = QDoubleSpinBox()
        self.s_review.setRange(0.05, 1.0)
        self.s_review.setSingleStep(0.05)
        self.s_ocr = QCheckBox("画像内の文字をOCRで検査する（Tesseract が必要）")
        self.s_tess = QLineEdit(self.store.settings.get("tesseract_cmd", ""))
        self.s_tess.setPlaceholderText("例: C:\\Program Files\\Tesseract-OCR\\tesseract.exe（空欄なら自動検出）")
        b_tess = QPushButton("参照…")
        hl = QHBoxLayout()
        hl.addWidget(self.s_tess)
        hl.addWidget(b_tess)
        self.s_desc = QPlainTextEdit()
        self.s_desc.setMaximumHeight(80)
        f.addRow("検出の最低確信度（これ未満は破棄）：", self.s_min)
        f.addRow("要確認とする確信度（これ未満は⚠要確認）：", self.s_review)
        f.addRow("", self.s_ocr)
        f.addRow("Tesseract の場所：", hl)
        f.addRow("プロファイルの説明：", self.s_desc)
        self.s_roster = QSpinBox()
        self.s_roster.setRange(2, 100000)
        self.s_roster.valueChanged.connect(self.mark_dirty)
        f.addRow("名簿とみなす氏名の人数（リスク最高）：", self.s_roster)
        self.tabs.addTab(w, "判定のしきい値・OCR")
        b_tess.clicked.connect(self._pick_tess)
        for x in (self.s_min, self.s_review):
            x.valueChanged.connect(self.mark_dirty)
        self.s_ocr.toggled.connect(self.mark_dirty)
        self.s_tess.textChanged.connect(self.mark_dirty)

    # ------------------------------------------------------------ 読み込み
    def reload_profiles(self):
        cur = self.cmb.currentData()
        self.cmb.blockSignals(True)
        self.cmb.clear()
        for p in self.store.profiles:
            self.cmb.addItem(p.name + ("（初期設定）" if p.builtin_profile else ""), p.id)
        self.cmb.setCurrentIndex(max(0, self.cmb.findData(cur)))
        self.cmb.blockSignals(False)
        self.load_profile()

    def load_profile(self):
        p = self.profile
        self.b_del.setEnabled(not p.builtin_profile)
        self._fill_cats()
        self._fill_rules()
        self._fill_dict()
        self._fill_excl()
        self._fill_feedback()
        self._fill_packs()
        for x, val in ((self.s_min, p.min_confidence), (self.s_review, p.review_below)):
            x.blockSignals(True)
            x.setValue(val)
            x.blockSignals(False)
        self.s_ocr.blockSignals(True)
        self.s_ocr.setChecked(p.ocr)
        self.s_ocr.blockSignals(False)
        self.s_desc.setPlainText(p.description)
        self.s_roster.blockSignals(True)
        self.s_roster.setValue(int(p.roster_threshold))
        self.s_roster.blockSignals(False)
        self.lbl_dirty.setText("")

    def _fill_cats(self):
        p = self.profile
        self.t_cat.setRowCount(len(CATEGORIES))
        for r, (cid, c) in enumerate(CATEGORIES.items()):
            cs = p.cat(cid)
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if cs.enabled else Qt.Unchecked)
            chk.setData(Qt.UserRole, cid)
            self.t_cat.setItem(r, 0, chk)
            for col, txt in ((1, c.name), (2, c.group)):
                it = QTableWidgetItem(txt)
                it.setFlags(Qt.ItemIsEnabled)
                self.t_cat.setItem(r, col, it)
            rk = QComboBox()
            rk.addItem(f"標準（{RISK_ICON[c.risk.value]}）", "")
            for lv in RISK_ORDER:
                rk.addItem(RISK_ICON[lv], lv)
            rk.setCurrentIndex(max(0, rk.findData(p.risk_overrides.get(cid, ""))))
            rk.setAccessibleName(f"{c.name}のリスク")
            rk.currentIndexChanged.connect(self.mark_dirty)
            self.t_cat.setCellWidget(r, 3, rk)
            cmb = QComboBox()
            methods = CREDENTIAL_ALLOWED_METHODS if c.is_credential else list(Method)
            for m in methods:
                cmb.addItem(m.value, m.value)
            cmb.setCurrentIndex(max(0, cmb.findData(cs.method)))
            cmb.setAccessibleName(f"{c.name}のマスキング方式")
            cmb.currentIndexChanged.connect(self.mark_dirty)
            self.t_cat.setCellWidget(r, 4, cmb)
            fixed = QLineEdit(cs.fixed_text)
            fixed.textChanged.connect(self.mark_dirty)
            self.t_cat.setCellWidget(r, 5, fixed)
            custom = QLineEdit(cs.custom_text)
            custom.textChanged.connect(self.mark_dirty)
            self.t_cat.setCellWidget(r, 6, custom)
            pw = QWidget()
            ph = QHBoxLayout(pw)
            ph.setContentsMargins(2, 0, 2, 0)
            h1, h2 = QSpinBox(), QSpinBox()
            for s, val in ((h1, cs.keep_head), (h2, cs.keep_tail)):
                s.setRange(0, 20)
                s.setValue(val)
                s.valueChanged.connect(self.mark_dirty)
                ph.addWidget(s)
            self.t_cat.setCellWidget(r, 7, pw)

    def _collect_cats(self):
        p = self.profile
        for r in range(self.t_cat.rowCount()):
            cid = self.t_cat.item(r, 0).data(Qt.UserRole)
            cs = p.cat(cid)
            cs.enabled = self.t_cat.item(r, 0).checkState() == Qt.Checked
            cs.method = self.t_cat.cellWidget(r, 4).currentData()
            rv = self.t_cat.cellWidget(r, 3).currentData()
            if rv:
                p.risk_overrides[cid] = rv
            else:
                p.risk_overrides.pop(cid, None)
            cs.fixed_text = self.t_cat.cellWidget(r, 5).text()
            cs.custom_text = self.t_cat.cellWidget(r, 6).text()
            spins = self.t_cat.cellWidget(r, 7).findChildren(QSpinBox)
            cs.keep_head, cs.keep_tail = spins[0].value(), spins[1].value()
            p.set_cat(cid, cs)

    def _fill_rules(self):
        p = self.profile
        q = self.rule_search.text().strip().lower()
        self.t_rule.blockSignals(True)
        rules = [r for r in self.store.all_rules()
                 if not q or q in r.name.lower() or q in get_category(r.category).name.lower()]
        self.t_rule.setRowCount(len(rules))
        for i, r in enumerate(rules):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if self.store.rule_enabled(p, r) else Qt.Unchecked)
            chk.setData(Qt.UserRole, r.id)
            self.t_rule.setItem(i, 0, chk)
            content = r.pattern or ", ".join(r.labels or r.entries) or r.builtin
            vals = [r.name + ("" if r.builtin_rule else "（利用者定義）"), get_category(r.category).name,
                    TYPE_NAMES.get(r.type, r.type), content[:200], f"{r.confidence:.2f}"]
            for c, v in enumerate(vals, start=1):
                it = QTableWidgetItem(v)
                it.setToolTip(content if c == 4 else v)
                self.t_rule.setItem(i, c, it)
        self.t_rule.blockSignals(False)

    def _rule_toggled(self, item):
        if item.column() != 0:
            return
        self.profile.rule_overrides[item.data(Qt.UserRole)] = item.checkState() == Qt.Checked
        self.mark_dirty()

    def _current_rule(self):
        r = self.t_rule.currentRow()
        if r < 0:
            return None
        rid = self.t_rule.item(r, 0).data(Qt.UserRole)
        return next((x for x in self.store.all_rules() if x.id == rid), None)

    def _rule_add(self):
        dlg = RuleDialog(self, self.store, self.profile)
        if dlg.exec() == QDialog.Accepted:
            try:
                self.store.add_rule(dlg.build())
            except ValueError as e:
                QMessageBox.warning(self, "登録できません", str(e))
                return
            self._fill_rules()
            self.mark_dirty()

    def _rule_edit(self):
        r = self._current_rule()
        if r is None:
            return
        if r.builtin_rule:
            QMessageBox.information(self, "組み込みルール", "組み込みルールは編集できません。チェックで有効/無効を切り替えるか、同様のルールを追加してください。")
            return
        dlg = RuleDialog(self, self.store, self.profile, r)
        if dlg.exec() == QDialog.Accepted:
            try:
                self.store.update_rule(dlg.build())
            except ValueError as e:
                QMessageBox.warning(self, "保存できません", str(e))
                return
            self._fill_rules()
            self.mark_dirty()

    def _rule_del(self):
        r = self._current_rule()
        if r is None:
            return
        try:
            if QMessageBox.question(self, "確認", f"ルール「{r.name}」を削除しますか？") == QMessageBox.Yes:
                self.store.delete_rule(r.id)
                self._fill_rules()
                self.mark_dirty()
        except ValueError as e:
            QMessageBox.information(self, "削除できません", str(e))

    def _fill_dict(self):
        d = self.profile.dictionary
        self.t_dict.setRowCount(len(d))
        for i, e in enumerate(d):
            self.t_dict.setItem(i, 0, QTableWidgetItem(e.get("text", "")))
            self.t_dict.setItem(i, 1, QTableWidgetItem(get_category(e.get("category", "CUSTOM")).name))

    def _dict_add(self):
        t = self.d_text.text().strip()
        if t:
            self.profile.dictionary.append({"text": t, "category": self.d_cat.currentData()})
            self.d_text.clear()
            self._fill_dict()
            self.mark_dirty()

    def _dict_del(self):
        rows = sorted({i.row() for i in self.t_dict.selectedIndexes()}, reverse=True)
        for r in rows:
            del self.profile.dictionary[r]
        self._fill_dict()
        self.mark_dirty()

    def _dict_import(self):
        path, _ = QFileDialog.getOpenFileName(self, "辞書ファイル（1行1語）", "", "テキスト/CSV (*.txt *.csv)")
        if not path:
            return
        try:
            words = import_word_list(path)
        except Exception as e:
            QMessageBox.warning(self, "読み込めません", f"辞書を読み込めませんでした（{type(e).__name__}）")
            return
        cat = self.d_cat.currentData()
        known = {e["text"] for e in self.profile.dictionary}
        added = [w for w in words if w not in known]
        self.profile.dictionary += [{"text": w, "category": cat} for w in added]
        self._fill_dict()
        self.mark_dirty()
        QMessageBox.information(self, "インポート", f"{len(added)} 語を「{get_category(cat).name}」として追加しました。")

    def _fill_excl(self):
        self.l_excl.clear()
        self.l_excl.addItems(self.profile.exclusions)
        self.l_gexcl.clear()
        self.l_gexcl.addItems(self.store.global_exclusions)

    def _excl_add(self):
        t = self.e_text.text().strip()
        if not t:
            return
        if t.startswith("re:"):
            try:
                re.compile(t[3:])
            except re.error as e:
                QMessageBox.warning(self, "正規表現の誤り", str(e))
                return
        (self.store.global_exclusions if self.e_global.isChecked() else self.profile.exclusions).append(t)
        self.e_text.clear()
        self._fill_excl()
        self.mark_dirty()

    def _excl_del(self):
        for lw, lst in ((self.l_excl, self.profile.exclusions), (self.l_gexcl, self.store.global_exclusions)):
            for it in lw.selectedItems():
                if it.text() in lst:
                    lst.remove(it.text())
        self._fill_excl()
        self.mark_dirty()

    def _excl_import(self):
        path, _ = QFileDialog.getOpenFileName(self, "除外辞書（1行1語）", "", "テキスト/CSV (*.txt *.csv)")
        if path:
            words = import_word_list(path)
            target = self.store.global_exclusions if self.e_global.isChecked() else self.profile.exclusions
            target += [w for w in words if w not in target]
            self._fill_excl()
            self.mark_dirty()

    def _pick_tess(self):
        path, _ = QFileDialog.getOpenFileName(self, "tesseract 実行ファイル", "", "実行ファイル (tesseract*)")
        if path:
            self.s_tess.setText(path)

    # ------------------------------------------------------------ プロファイル操作
    def _new(self, duplicate):
        name, ok = QInputDialog.getText(self, "プロファイル名", "新しいプロファイルの名前：")
        if ok and name.strip():
            p = self.store.new_profile(name.strip(), self.profile if duplicate else self.store.profile("external"))
            self.reload_profiles()
            self.cmb.setCurrentIndex(self.cmb.findData(p.id))
            self.mark_dirty()
            self.profiles_changed.emit()

    def _rename(self):
        p = self.profile
        if p.builtin_profile:
            QMessageBox.information(self, "変更できません", "初期設定のプロファイル名は変更できません。複製してから変更してください。")
            return
        name, ok = QInputDialog.getText(self, "名前変更", "プロファイル名：", text=p.name)
        if ok and name.strip():
            p.name = name.strip()
            self.reload_profiles()
            self.mark_dirty()
            self.profiles_changed.emit()

    def _delete(self):
        try:
            if QMessageBox.question(self, "確認", f"プロファイル「{self.profile.name}」を削除しますか？") == QMessageBox.Yes:
                self.store.delete_profile(self.profile.id)
                self.reload_profiles()
                self.mark_dirty()
                self.profiles_changed.emit()
        except ValueError as e:
            QMessageBox.information(self, "削除できません", str(e))

    def save(self):
        p = self.profile
        self._collect_cats()
        p.min_confidence = self.s_min.value()
        p.review_below = self.s_review.value()
        p.ocr = self.s_ocr.isChecked()
        p.description = self.s_desc.toPlainText().strip()
        p.roster_threshold = self.s_roster.value()
        self.store.settings["tesseract_cmd"] = self.s_tess.text().strip()
        self._collect_ai()
        try:
            self.store.save()
        except OSError as e:
            QMessageBox.warning(self, "保存できません", f"設定を保存できませんでした（{type(e).__name__}）")
            return
        self.lbl_dirty.setText("")
        self.banner.show_message("ok", "保存しました。新しい設定は、次に「検出を開始する」を押したときから使われます。")
        self.profiles_changed.emit()

    def _export(self):
        self._collect_cats()
        path, _ = QFileDialog.getSaveFileName(self, "設定をエクスポート", "secmask_settings.json", "JSON (*.json)")
        if path:
            self.store.export_to(path)
            QMessageBox.information(self, "エクスポート", "設定（ルール・辞書・プロファイル）を書き出しました。\n※辞書に機密語句が含まれる場合は取り扱いに注意してください。")

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "設定をインポート", "", "JSON (*.json)")
        if not path:
            return
        try:
            self.store.import_from(path)
        except Exception as e:
            QMessageBox.warning(self, "インポートできません", str(e) if isinstance(e, ValueError) else f"読み込めませんでした（{type(e).__name__}）")
            return
        self.reload_profiles()
        self.mark_dirty()
        self.profiles_changed.emit()
