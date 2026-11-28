"""ダッシュボード画面（v1.5.0）：利用状況・AI分析・コスト・運用。

- 集計（core/dashboard_data.load）は別スレッドで実行し、画面を固まらせない。
- 期間・形式・状態・分類・モデルの絞り込みは3つのタブ（KPI・グラフ・一覧）に共通で適用される。
- 重要な指標を上部に、詳細（グラフ・表・一覧）を下に配置する。数値は文字でも示し、色だけに頼らない。
"""
from __future__ import annotations

import datetime as _dt
import json

from PySide6.QtCore import QDate, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSpinBox, QTableWidget,
                               QTabWidget, QVBoxLayout, QWidget, QComboBox as _QCB)

from ..core import dashboard_data as DD
from ..core.categories import get_category
from ..core.history import history_settings, store_for
from . import widgets as W
from .charts import ChartCard, NumItem, fill_table, fmt_num

PCT = lambda v: "—" if v is None else f"{v * 100:.1f}%"
YEN = lambda v: "—" if v is None else f"{v:,.0f}円"


def _scroll(inner: QWidget) -> QScrollArea:
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QFrame.NoFrame)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    sc.setWidget(inner)
    return sc


class Reflow:
    """部品を画面幅に応じた列数で並べ直すグリッド（狭い画面では列を減らし、横にはみ出さない）。"""

    def __init__(self, widgets: list, wide: int = 3, steps=((1100, 3), (700, 2), (0, 1))):
        self.grid = QGridLayout()
        self.grid.setSpacing(12)
        self.widgets, self.steps, self.cols = widgets, [s for s in steps if s[1] <= wide], 0
        for wdg in widgets:
            wdg.setMinimumWidth(0)
        self.apply(10_000)

    def apply(self, width: int) -> None:
        cols = next(c for w, c in self.steps if width >= w)
        if cols == self.cols:
            return
        self.cols = cols
        for wdg in self.widgets:
            self.grid.removeWidget(wdg)
        for i, wdg in enumerate(self.widgets):
            self.grid.addWidget(wdg, i // cols, i % cols)
        for c in range(3):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)


def set_stat(stat, value: str, label: str = "") -> None:
    """KPI カードの数値（短く）と説明（補足を含む・折り返し可）を設定する。"""
    stat.set(value)
    if label:
        stat.lbl.setText(label)
        stat.label = label
        stat.setAccessibleName(f"{label} {value}")


class DashboardPage(QWidget):
    close_requested = Signal()

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.data: DD.DashboardData | None = None
        self._loading = False
        self._pending = False
        self._review_offset = 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 16, 28, 12)
        outer.setSpacing(10)
        # ---------------- 見出し・操作
        self._reflows: list[Reflow] = []
        top = QHBoxLayout()
        title = W.heading("ダッシュボード", 1)
        title.setWordWrap(False)
        top.addWidget(title)
        top.addStretch(1)
        self.status_lbl = W.muted("", small=True)
        self.btn_refresh = W.button("更新", kind="ghost", icon="refresh", tip="最新の履歴で集計し直します（F5）")
        self.btn_csv = W.button("CSV出力", kind="ghost", icon="download", tip="表示中の条件の集計結果を CSV で保存します")
        self.btn_xlsx = W.button("Excel出力", kind="ghost", icon="download", tip="表示中の条件の集計結果を Excel で保存します")
        self.btn_manage = W.button("履歴の管理", kind="ghost", icon="settings", tip="保持期間の設定・履歴の削除")
        self.btn_back = W.button("戻る", kind="primary", icon="arrow_left", tip="元の画面に戻ります（Esc）")
        for b in (self.btn_refresh, self.btn_csv, self.btn_xlsx, self.btn_manage, self.btn_back):
            top.addWidget(b)
        outer.addLayout(top)
        outer.addWidget(self.status_lbl)
        # ---------------- 共通の絞り込み（2段：期間／その他の条件）
        fbar = QHBoxLayout()
        fbar.setSpacing(8)
        fbar2 = QHBoxLayout()
        fbar2.setSpacing(8)
        self.cmb_period = QComboBox()
        self.cmb_period.setAccessibleName("期間")
        for key, label in DD.PERIODS:
            self.cmb_period.addItem(label, key)
        self.cmb_period.setCurrentIndex(2)
        self.d_from = QDateEdit(QDate.currentDate().addDays(-29))
        self.d_to = QDateEdit(QDate.currentDate())
        for d, name in ((self.d_from, "開始日"), (self.d_to, "終了日")):
            d.setCalendarPopup(True)
            d.setDisplayFormat("yyyy-MM-dd")
            d.setAccessibleName(name)
            d.setEnabled(False)
        self.cmb_fmt = self._combo("ファイル形式")
        self.cmb_status = self._combo("処理状態")
        self.cmb_cat = self._combo("機密情報の分類")
        self.cmb_model = self._combo("AIモデル")
        fbar.addWidget(QLabel("期間："))
        fbar.addWidget(self.cmb_period)
        fbar.addWidget(self.d_from)
        fbar.addWidget(QLabel("〜"))
        fbar.addWidget(self.d_to)
        fbar.addStretch(1)
        self.btn_clear = W.button("条件を解除", kind="link")
        fbar.addWidget(self.btn_clear)
        for d in (self.d_from, self.d_to):
            d.setMinimumWidth(QLabel("2026-12-31").sizeHint().width() + 48)
        for lbl, c in (("形式：", self.cmb_fmt), ("状態：", self.cmb_status), ("分類：", self.cmb_cat), ("モデル：", self.cmb_model)):
            fbar2.addWidget(QLabel(lbl))
            fbar2.addWidget(c, 1)
        outer.addLayout(fbar)
        outer.addLayout(fbar2)
        self.banner = W.Banner()
        outer.addWidget(self.banner)
        self.warn_box = QVBoxLayout()
        outer.addLayout(self.warn_box)
        # ---------------- タブ
        self.tabs = QTabWidget()
        self.tabs.setAccessibleName("ダッシュボードの表示内容")
        self.tabs.addTab(_scroll(self._build_usage()), "利用状況")
        self.tabs.addTab(_scroll(self._build_ai()), "AI分析")
        self.tabs.addTab(_scroll(self._build_cost()), "コスト・運用")
        outer.addWidget(self.tabs, 1)
        # ---------------- 接続
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self.refresh)
        self.cmb_period.currentIndexChanged.connect(self._period_changed)
        for w in (self.d_from, self.d_to):
            w.dateChanged.connect(lambda *_: self._debounce.start())
        for c in (self.cmb_fmt, self.cmb_status, self.cmb_cat, self.cmb_model):
            c.currentIndexChanged.connect(lambda *_: self._filter_changed())
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_csv.clicked.connect(lambda: self.export("csv"))
        self.btn_xlsx.clicked.connect(lambda: self.export("xlsx"))
        self.btn_manage.clicked.connect(self.manage_history)
        self.btn_back.clicked.connect(self.close_requested.emit)
        self.btn_clear.clicked.connect(self.clear_filters)
        QShortcut(QKeySequence("F5"), self, activated=self.refresh)
        QShortcut(QKeySequence("Escape"), self, activated=self.close_requested.emit)

    def _reflow(self, widgets: list, wide: int = 3) -> QGridLayout:
        r = Reflow(widgets, wide)
        self._reflows.append(r)
        return r.grid

    def resizeEvent(self, e):
        super().resizeEvent(e)
        for r in getattr(self, "_reflows", []):
            r.apply(self.width())

    def _combo(self, name: str) -> QComboBox:
        c = QComboBox()
        c.setAccessibleName(name)
        c.addItem("すべて", None)
        c.setMinimumContentsLength(8)
        c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        return c

    # ------------------------------------------------------------ タブ：利用状況
    def _build_usage(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(14)
        self.k_files = W.Stat("処理ファイル数", "file", "info")
        self.k_find = W.Stat("機密情報検出数", "search", "info")
        self.k_masked = W.Stat("マスキング実施数", "shield", "ok")
        self.k_rate = W.Stat("検証完了率", "check", "ok")
        self.k_review = W.Stat("要確認ファイル数", "warn", "warn")
        self.k_failed = W.Stat("処理失敗数", "error", "danger")
        v.addLayout(self._reflow([self.k_files, self.k_find, self.k_masked, self.k_rate, self.k_review, self.k_failed]))
        self.empty_lbl = W.muted("")
        self.empty_lbl.setAlignment(Qt.AlignCenter)
        self.empty_lbl.setWordWrap(True)
        v.addWidget(self.empty_lbl)
        self.c_daily_files = ChartCard("日別の処理ファイル数", ["日付", "処理ファイル数"], unit="件")
        self.c_daily_find = ChartCard("日別の機密情報検出数", ["日付", "検出数"], unit="件")
        self.c_cat = ChartCard("機密情報の分類別の検出件数", ["分類", "検出件数", "マスキング件数"], horizontal=True, unit="件",
                               note="項目をダブルクリック（または Enter）でその分類に絞り込みます。")
        self.c_status = ChartCard("処理状態別のファイル数", ["処理状態", "ファイル数"], horizontal=True, unit="件",
                                  note="「要確認」「処理失敗」は成功として数えません。ダブルクリックで絞り込み。")
        v.addLayout(self._reflow([self.c_daily_files, self.c_daily_find, self.c_cat, self.c_status], wide=2))
        self.c_cat.chart.activated.connect(self._drill_category)
        self.c_status.chart.activated.connect(self._drill_status)
        # 要確認一覧
        card = W.Card(shadow=False, margins=14, spacing=8)
        head = QHBoxLayout()
        head.addWidget(W.heading("確認が必要なファイル（要確認・処理失敗・AI検査未完了）", 3), 1)
        self.e_search = QLineEdit()
        self.e_search.setPlaceholderText("一覧を検索（名前・形式・状態）")
        self.e_search.setAccessibleName("確認が必要なファイルの検索")
        self.e_search.setClearButtonEnabled(True)
        head.addWidget(self.e_search)
        card.lay.addLayout(head)
        card.lay.addWidget(W.muted("元のファイル名・場所は記録していません（既定は「ファイル#番号」。「履歴の管理」でマスキング後の出力ファイル名にもできます）。"
                                   "行をダブルクリック（または Enter）で詳細を表示します。", small=True))
        self.t_review = QTableWidget(0, 8)
        self.t_review.setHorizontalHeaderLabels(["処理日時", "ファイル", "形式", "状態", "残存候補", "要確認事項",
                                                 "AI検査", "エラー"])
        hh = self.t_review.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(7, QHeaderView.Interactive)
        self.t_review.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t_review.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.t_review.verticalHeader().setVisible(False)
        self.t_review.setSortingEnabled(True)
        self.t_review.setWordWrap(False)
        self.t_review.setTextElideMode(Qt.ElideMiddle)
        self.t_review.setMinimumHeight(220)
        self.t_review.setAccessibleName("確認が必要なファイルの一覧")
        card.lay.addWidget(self.t_review)
        more = QHBoxLayout()
        self.review_count = W.muted("", small=True)
        more.addWidget(self.review_count, 1)
        self.btn_more = W.button("さらに表示", kind="link")
        more.addWidget(self.btn_more)
        card.lay.addLayout(more)
        v.addWidget(card)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(300)
        self._search_timer.timeout.connect(self.refresh)
        self.e_search.textChanged.connect(lambda *_: self._search_timer.start())
        self.t_review.cellDoubleClicked.connect(lambda r, _c: self.show_detail(r))
        QShortcut(QKeySequence(Qt.Key_Return), self.t_review, activated=lambda: self.show_detail(self.t_review.currentRow()))
        self.btn_more.clicked.connect(self._more)
        v.addStretch()
        return w

    # ------------------------------------------------------------ タブ：AI分析
    def _build_ai(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(14)
        self.a_cand = W.Stat("AIの検出候補数（原文に実在したもの）", "sparkle", "info")
        self.a_added = W.Stat("ルールでは検出されなかった追加候補", "plus", "info")
        self.a_ok = W.Stat("採用（対象として残した）", "check", "ok")
        self.a_ng = W.Stat("除外（対象外にした）", "x", "warn")
        self.a_dict = W.Stat("辞書登録候補数", "list", "info")
        self.a_reg = W.Stat("辞書登録済み（期間内に承認・AI由来）", "lock", "ok")
        v.addLayout(self._reflow([self.a_cand, self.a_added, self.a_ok, self.a_ng, self.a_dict, self.a_reg]))
        self.a_rate = QLabel("")
        self.a_rate.setWordWrap(True)
        v.addWidget(self.a_rate)
        ev = W.Card(shadow=False, margins=14, spacing=6)
        evh = QHBoxLayout()
        evh.addWidget(W.heading("検出精度（Precision / Recall / F1）", 3), 1)
        self.btn_eval = W.button("評価結果を取り込む…", kind="link",
                                 tip="正解付き評価データの集計結果（JSON）を取り込みます（tools/eval_log_masking.py の evaluation.json など）")
        evh.addWidget(self.btn_eval)
        ev.lay.addLayout(evh)
        self.eval_lbl = QLabel("")
        self.eval_lbl.setWordWrap(True)
        ev.lay.addWidget(self.eval_lbl)
        v.addWidget(ev)
        self.c_models = ChartCard("モデル別の呼び出し回数", ["モデル", "呼び出し回数"], horizontal=True, unit="回")
        v.addWidget(self.c_models)
        card = W.Card(shadow=False, margins=14, spacing=6)
        card.lay.addWidget(W.heading("モデル別の処理状況", 3))
        self.t_models = QTableWidget(0, 10)
        self.t_models.setHorizontalHeaderLabels(["モデル", "種類", "ファイル数", "呼び出し回数", "平均処理時間(秒)", "エラー",
                                                 "候補数", "追加候補", "採用", "除外"])
        self.t_models.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.t_models.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.t_models.verticalHeader().setVisible(False)
        self.t_models.setSortingEnabled(True)
        self.t_models.setAccessibleName("モデル別の処理状況")
        self.t_models.setMinimumHeight(150)
        card.lay.addWidget(self.t_models)
        v.addWidget(card)
        self.btn_eval.clicked.connect(self.import_evaluation)
        v.addStretch()
        return w

    # ------------------------------------------------------------ タブ：コスト・運用
    def _build_cost(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(14)
        self.m_month = W.Stat("当月の推定利用料金", "coin", "info")
        self.m_limit = W.Stat("予算上限（月間）", "lock", "info")
        self.m_rest = W.Stat("残予算", "check", "ok")
        self.m_actual = W.Stat("当月の実請求額（手入力）", "report", "info")
        self.m_calls = W.Stat("API呼び出し回数（期間内）", "refresh", "info")
        self.m_err = W.Stat("APIエラー件数（期間内）", "error", "danger")
        v.addLayout(self._reflow([self.m_month, self.m_limit, self.m_rest, self.m_actual, self.m_calls, self.m_err]))
        brow = QHBoxLayout()
        brow.addWidget(QLabel("予算消化率："))
        self.bud_bar = QProgressBar()
        self.bud_bar.setRange(0, 100)
        self.bud_bar.setAccessibleName("予算消化率")
        self.bud_bar.setFormat("%p%")
        brow.addWidget(self.bud_bar, 1)
        self.btn_actual = W.button("実請求額を入力…", kind="link", tip="AWS の請求ダッシュボードで確認した当月の金額を記録します")
        brow.addWidget(self.btn_actual)
        v.addLayout(brow)
        self.cost_detail = QLabel("")
        self.cost_detail.setWordWrap(True)
        v.addWidget(self.cost_detail)
        v.addWidget(W.muted("推定利用料金は、トークン数×設定した単価×為替レートから計算した推定値です。実際の AWS の請求額（税・為替・割引・"
                            "料金改定を含む）とは異なる場合があります。実請求額は AWS から自動取得せず、入力した場合だけ表示します。", small=True))
        self.c_cost_daily = ChartCard("日別の推定料金", ["日付", "推定料金（円）", "呼び出し回数"], unit="円")
        self.c_cost_model = ChartCard("モデル別の推定料金", ["モデル", "推定料金（円）"], horizontal=True, unit="円")
        v.addLayout(self._reflow([self.c_cost_daily, self.c_cost_model], wide=2))
        card = W.Card(shadow=False, margins=14, spacing=6)
        card.lay.addWidget(W.heading("モデル別のAPI利用量", 3))
        self.t_cost = QTableWidget(0, 6)
        self.t_cost.setHorizontalHeaderLabels(["モデル", "呼び出し回数", "入力トークン", "出力トークン", "推定料金（円）", "エラー"])
        self.t_cost.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.t_cost.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.t_cost.verticalHeader().setVisible(False)
        self.t_cost.setSortingEnabled(True)
        self.t_cost.setAccessibleName("モデル別のAPI利用量")
        self.t_cost.setMinimumHeight(140)
        card.lay.addWidget(self.t_cost)
        v.addWidget(card)
        self.btn_actual.clicked.connect(self.input_actual)
        v.addStretch()
        return w

    # ------------------------------------------------------------ 絞り込み
    def current_filter(self) -> DD.Filter:
        kind = self.cmb_period.currentData()
        qd = lambda d: _dt.date(d.date().year(), d.date().month(), d.date().day())
        return DD.Filter.period(kind, start=qd(self.d_from), end=qd(self.d_to),
                                fmt=self.cmb_fmt.currentData(), status=self.cmb_status.currentData(),
                                category=self.cmb_cat.currentData(), model=self.cmb_model.currentData())

    def _period_changed(self, *_):
        custom = self.cmb_period.currentData() == "custom"
        self.d_from.setEnabled(custom)
        self.d_to.setEnabled(custom)
        if not custom:
            f = DD.Filter.period(self.cmb_period.currentData())
            for d, v in ((self.d_from, f.start), (self.d_to, f.end)):
                d.blockSignals(True)
                d.setDate(QDate(v.year, v.month, v.day))
                d.blockSignals(False)
        self._filter_changed()

    def _filter_changed(self):
        self._review_offset = 0
        self._debounce.start()

    def clear_filters(self):
        for c in (self.cmb_fmt, self.cmb_status, self.cmb_cat, self.cmb_model):
            c.blockSignals(True)
            c.setCurrentIndex(0)
            c.blockSignals(False)
        self.e_search.blockSignals(True)
        self.e_search.clear()
        self.e_search.blockSignals(False)
        self._filter_changed()

    def _set_options(self, opts: dict):
        def fill(c, values, label=lambda x: x):
            cur = c.currentData()
            c.blockSignals(True)
            c.clear()
            c.addItem("すべて", None)
            for x in values:
                c.addItem(label(x), x)
            i = c.findData(cur)
            c.setCurrentIndex(i if i >= 0 else 0)
            c.blockSignals(False)
        fill(self.cmb_fmt, opts.get("fmt", []), lambda x: f".{x}")
        fill(self.cmb_status, [s for s in DD.STATUS_ORDER if s in opts.get("status", [])] + ["AI検査未完了"])
        fill(self.cmb_cat, opts.get("category", []), lambda x: get_category(x).name)
        fill(self.cmb_model, opts.get("model", []))

    def _drill_category(self, i: int):
        if self.data and 0 <= i < len(self.data.by_category):
            idx = self.cmb_cat.findData(self.data.by_category[i][0])
            if idx >= 0:
                self.cmb_cat.setCurrentIndex(idx)

    def _drill_status(self, i: int):
        if self.data and 0 <= i < len(self.data.by_status):
            idx = self.cmb_status.findData(self.data.by_status[i][0])
            if idx >= 0:
                self.cmb_status.setCurrentIndex(idx)

    # ------------------------------------------------------------ 集計（別スレッド）
    def refresh(self):
        if self._loading:
            self._pending = True
            return
        from .workers import run_in_background
        self._loading = True
        self.btn_refresh.setEnabled(False)
        self.status_lbl.setText("集計しています…")
        flt = self.current_filter()
        cfg_dir, settings = self.win.store.dir, self.win.store.settings
        search, offset = self.e_search.text().strip(), self._review_offset
        limit = 200 + offset

        def work():
            return DD.load(cfg_dir, settings, flt, review_limit=limit, review_offset=0, review_search=search)
        self._th = run_in_background(work, self._loaded, self._failed)

    def _failed(self, msg: str):
        self._loading = False
        self.btn_refresh.setEnabled(True)
        self.status_lbl.setText("")
        self.banner.show_message("danger", f"履歴を集計できませんでした：{msg}（マスキング機能には影響ありません）")
        self._again()

    def _again(self):
        if self._pending:
            self._pending = False
            self.refresh()

    def _loaded(self, d: DD.DashboardData):
        self._loading = False
        self.btn_refresh.setEnabled(True)
        self.data = d
        self._set_options(d.options)
        self.status_lbl.setText(f"{d.filter.describe()}　（{_dt.datetime.now():%H:%M:%S} 更新）")
        self._render_warnings(d.warnings)
        self._render_usage(d)
        self._render_ai(d)
        self._render_cost(d)
        W.announce(self.status_lbl, f"集計しました。処理ファイル {d.kpi.get('files', 0)} 件。")
        self._again()

    def _render_warnings(self, warnings):
        while self.warn_box.count():
            it = self.warn_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for kind, text in warnings:
            b = W.Banner()
            b.show_message(kind, ("⚠ " if kind == "warn" else "✖ ") + text)
            self.warn_box.addWidget(b)

    def _render_usage(self, d: DD.DashboardData):
        k = d.kpi
        self.k_files.set(fmt_num(k["files"]))
        self.k_find.set(fmt_num(k["findings"]))
        self.k_masked.set(fmt_num(k["masked"]))
        set_stat(self.k_rate, PCT(k["verified_rate"]),
                 f"検証完了率（保存した {k['saved']} 件のうち自動検証完了 {k['verified']} 件）" if k["saved"] else
                 "検証完了率（保存したファイルなし）")
        set_stat(self.k_review, fmt_num(k["review"]),
                 f"要確認ファイル数（うちAI検査未完了 {k['ai_incomplete']} 件）" if k["ai_incomplete"] else "要確認ファイル数")
        self.k_failed.set(fmt_num(k["failed"]))
        self.empty_lbl.setText("" if not d.empty else
                               "この条件で表示できるデータはありません。期間・絞り込みを変更するか、ファイルを処理すると表示されます。")
        self.c_daily_files.set_rows([(x[0], x[1]) for x in d.daily], [[x[0], x[1]] for x in d.daily])
        self.c_daily_find.set_rows([(x[0], x[2]) for x in d.daily], [[x[0], x[2]] for x in d.daily])
        self.c_cat.set_rows([(x[1], x[2]) for x in d.by_category], [[x[1], x[2], x[3]] for x in d.by_category])
        self.c_status.set_rows([(x[0], x[1]) for x in d.by_status], [[x[0], x[1]] for x in d.by_status])
        rows = [[r["finished_at"], r["label"], r["fmt"], ("⚠ " if r["status"] == "要確認" else "✖ " if r["status"] == "処理失敗" else "") + r["status"],
                 r["residual"], r["review_items"], ("⚠ 未完了" if r["ai_incomplete"] else (r["ai_status"] or "-")), r["error_kind"] or ""]
                for r in d.review]
        fill_table(self.t_review, rows)
        for i, r in enumerate(d.review):
            self.t_review.item(i, 0).setData(Qt.UserRole, r["id"])
            self.t_review.item(i, 1).setToolTip(r["label"])
        self.review_count.setText(f"{len(d.review)} / {d.review_total} 件を表示" if d.review_total else "該当するファイルはありません")
        self.btn_more.setVisible(len(d.review) < d.review_total)

    def _render_ai(self, d: DD.DashboardData):
        a = d.ai
        for s, key in ((self.a_cand, "candidates"), (self.a_added, "added"), (self.a_ok, "approved"),
                       (self.a_ng, "excluded"), (self.a_dict, "dict_candidates"), (self.a_reg, "dict_registered_ai")):
            s.set(fmt_num(a.get(key, 0)))
        self.a_rate.setText(f"採用率：{PCT(a.get('adoption_rate'))}（採用 {a.get('approved', 0)}／採用＋除外 "
                            f"{a.get('approved', 0) + a.get('excluded', 0)}）　※採用率は利用者が対象として残した割合で、検出精度ではありません。"
                            f"　誤検出の報告 {a.get('false_positives', 0)} 件・辞書登録済み（全体） {a.get('dict_registered_all', 0)} 件")
        ev = a.get("evaluation")
        if ev:
            self.eval_lbl.setText(f"Precision {PCT(ev['precision'])}　Recall {PCT(ev['recall'])}　F1 {PCT(ev['f1'])}"
                                  f"（評価 {ev['runs']} 回分・TP {ev['tp']} / FP {ev['fp']} / FN {ev['fn']}。正解付き評価データにもとづく値）")
        else:
            self.eval_lbl.setText("未評価：この期間に正解付き評価データがないため、Precision・Recall・F1 は表示しません"
                                  "（採用率から精度は推定できません）。")
        self.c_models.set_rows([(m["model"], m.get("calls", 0)) for m in d.ai_models],
                               [[m["model"], m.get("calls", 0)] for m in d.ai_models])
        fill_table(self.t_models, [[m["model"], m["kind"], m["files"], m.get("calls", 0),
                                    None if m.get("avg_ms") is None else round(m["avg_ms"] / 1000, 2), m.get("errors", 0),
                                    m["candidates"], m["added"], m["approved"], m["excluded"]] for m in d.ai_models])

    def _render_cost(self, d: DD.DashboardData):
        c = d.cost
        set_stat(self.m_month, YEN(c["month_jpy"]), f"当月（{c['month_key']}）の推定利用料金（推定値）")
        self.m_limit.set(YEN(c["monthly_limit_jpy"]) if c["monthly_limit_jpy"] else "上限なし")
        self.m_rest.set(YEN(c["remaining_jpy"]))
        self.m_actual.set("未入力" if c["actual_jpy"] is None else YEN(c["actual_jpy"]))
        self.m_calls.set(fmt_num(c["calls"]))
        self.m_err.set(fmt_num(c["errors"]))
        rate = c["budget_rate"]
        self.bud_bar.setValue(0 if rate is None else min(100, int(round(rate * 100))))
        self.bud_bar.setFormat("—" if rate is None else f"{rate * 100:.1f}%" + ("（上限到達）" if rate >= 1 else "（80%超）" if rate >= 0.8 else ""))
        avg = "—" if c["avg_ms"] is None else f"{c['avg_ms'] / 1000:.2f}秒"
        self.cost_detail.setText(f"期間内：推定料金 {c['cost_jpy']:,.1f}円・入力 {c['input_tokens']:,}／出力 {c['output_tokens']:,} トークン・"
                                 f"平均応答時間 {avg}（{c['month_key']} の累計はアプリの料金管理の値。為替 {c['usd_jpy']:.2f}円/ドル）")
        self.c_cost_daily.set_rows([(x[0], round(x[1], 2)) for x in d.cost_daily],
                                   [[x[0], round(x[1], 2), x[2]] for x in d.cost_daily])
        self.c_cost_model.set_rows([(m["model"], round(m["cost_jpy"], 2)) for m in d.cost_models],
                                   [[m["model"], round(m["cost_jpy"], 2)] for m in d.cost_models])
        fill_table(self.t_cost, [[m["model"], m["calls"], m["input_tokens"], m["output_tokens"], round(m["cost_jpy"], 2),
                                  m["errors"]] for m in d.cost_models])

    def _more(self):
        self._review_offset += 200
        self.refresh()

    # ------------------------------------------------------------ ドリルダウン
    def show_detail(self, row: int):
        if row < 0 or self.t_review.item(row, 0) is None:
            return
        fid = self.t_review.item(row, 0).data(Qt.UserRole)
        if fid is None:
            return
        FileDetailDialog(self, self.win.store.dir, int(fid)).exec()

    # ------------------------------------------------------------ 出力・管理
    def export(self, kind: str):
        if self.data is None:
            self.banner.show_message("info", "集計が終わってから出力してください。")
            return
        name = f"secmask_dashboard_{_dt.date.today():%Y%m%d}.{kind}"
        flt = "CSV (*.csv)" if kind == "csv" else "Excel ブック (*.xlsx)"
        path, _ = QFileDialog.getSaveFileName(self, "集計結果を保存", name, flt)
        if not path:
            return
        try:
            (DD.export_csv if kind == "csv" else DD.export_xlsx)(self.data, path)
        except Exception as e:
            self.banner.show_message("danger", f"保存できませんでした（{type(e).__name__}）")
            return
        self.banner.show_message("ok", f"集計結果を保存しました（{kind.upper()}）。集計値と、マスキング後のファイル名のみを含みます。")

    def input_actual(self):
        month = _dt.date.today().strftime("%Y-%m")
        cur = self.data.cost.get("actual_jpy") if self.data else None
        v, ok = QInputDialog.getDouble(self, "実請求額の入力", f"{month} の実請求額（円）\n（AWS の請求ダッシュボードで確認した金額。"
                                       "空にする場合は 0 を入力し「消去」を選んでください）", cur or 0.0, 0, 10_000_000, 0)
        if not ok:
            return
        try:
            store_for(self.win.store.dir).set_actual_billing(month, v if v > 0 else None)
        except Exception as e:
            self.banner.show_message("danger", f"保存できませんでした（{type(e).__name__}）")
            return
        self.refresh()

    def import_evaluation(self):
        path, _ = QFileDialog.getOpenFileName(self, "評価結果（JSON）を選ぶ", "", "JSON (*.json)")
        if not path:
            return
        try:
            data = json.loads(open(path, encoding="utf-8-sig").read())
            items = data if isinstance(data, list) else [data]
            st = store_for(self.win.store.dir)
            n = 0
            for it in items:
                if not all(k in it for k in ("tp", "fp", "fn")):
                    continue
                st.record_evaluation(str(it.get("name", "評価")), int(it["tp"]), int(it["fp"]), int(it["fn"]))
                n += 1
        except Exception as e:
            self.banner.show_message("danger", f"取り込めませんでした（{type(e).__name__}）。形式：{{\"name\":…, \"tp\":数, \"fp\":数, \"fn\":数}}")
            return
        self.banner.show_message("ok" if n else "warn", f"評価結果を {n} 件取り込みました。" if n else "tp・fp・fn を含む評価結果が見つかりませんでした。")
        self.refresh()

    def manage_history(self):
        dlg = HistoryManageDialog(self, self.win.store)
        if dlg.exec() == QDialog.Accepted:
            self.refresh()


class FileDetailDialog(QDialog):
    """要確認ファイルの詳細（分類別の件数・AI の状況）。原文は表示しない（保存していない）。"""

    def __init__(self, parent, config_dir, file_id: int):
        super().__init__(parent)
        self.setWindowTitle("ファイルの詳細")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        st = store_for(config_dir)
        with st.connect() as con:
            f = con.execute("SELECT label, fmt, status, risk, findings, masked, residual, review_items, ai_status, "
                            "ai_incomplete, error_kind, started_at, finished_at, stage FROM files WHERE id=?", (file_id,)).fetchone()
            cats = con.execute("SELECT category, method, SUM(count), SUM(masked) FROM file_categories WHERE file_id=? "
                               "GROUP BY category, method ORDER BY SUM(count) DESC", (file_id,)).fetchall()
            ai = con.execute("SELECT model, kind, candidates, added, approved, excluded, dict_candidates, false_positives "
                             "FROM ai_stats WHERE file_id=?", (file_id,)).fetchall()
        if not f:
            lay.addWidget(QLabel("履歴が見つかりません（削除された可能性があります）。"))
        else:
            lay.addWidget(W.heading(f[0] or "-", 2))
            form = QFormLayout()
            for k, v in (("形式", f".{f[1]}"), ("状態", f[2]), ("リスク", f[3] or "-"), ("検出数", f[4]), ("マスキング数", f[5]),
                         ("残存候補", f[6]), ("要確認事項", f[7]),
                         ("AI検査", ("⚠ 未完了" if f[9] else (f[8] or "AI未使用"))), ("エラー", f[10] or "なし"),
                         ("処理日時", f"{f[11]} 〜 {f[12]}"), ("記録した段階", "保存・検証まで" if f[13] == "verify" else "検出まで（未保存）")):
                lbl = QLabel(str(v))
                lbl.setWordWrap(True)
                form.addRow(f"{k}：", lbl)
            lay.addLayout(form)
            method_name = {"rule": "ルール", "ai_local": "ローカルAI", "ai_cloud": "クラウドAI", "propagation": "同一文字列", "manual": "手動"}
            t = QTableWidget(0, 4)
            t.setHorizontalHeaderLabels(["分類", "見つけ方", "検出数", "マスキング数"])
            t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
            t.setEditTriggers(QAbstractItemView.NoEditTriggers)
            t.verticalHeader().setVisible(False)
            fill_table(t, [[get_category(c[0]).name, method_name.get(c[1], c[1]), c[2], c[3]] for c in cats])
            t.setAccessibleName("分類別の検出数")
            lay.addWidget(t)
            if ai:
                t2 = QTableWidget(0, 7)
                t2.setHorizontalHeaderLabels(["モデル", "候補数", "追加候補", "採用", "除外", "辞書候補", "誤検出報告"])
                t2.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
                t2.setEditTriggers(QAbstractItemView.NoEditTriggers)
                t2.verticalHeader().setVisible(False)
                fill_table(t2, [[a[0], a[2], a[3], a[4], a[5], a[6], a[7]] for a in ai])
                t2.setAccessibleName("AIの指摘")
                lay.addWidget(t2)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("閉じる")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class HistoryManageDialog(QDialog):
    """保持期間・ファイル名の記録方法の設定と、履歴の削除。"""

    def __init__(self, parent, store):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("処理履歴の管理")
        self.setMinimumWidth(520)
        h = history_settings(store.settings)
        lay = QVBoxLayout(self)
        lay.addWidget(W.muted("処理履歴（ダッシュボード用）には、件数・状態・分類・モデル・推定料金だけを記録します。機密情報の原文・文書本文・"
                              "ファイルの場所（パス）・元のファイル名は記録しません。"))
        form = QFormLayout()
        self.chk = QComboBox()
        self.chk.addItem("記録する", True)
        self.chk.addItem("記録しない", False)
        self.chk.setCurrentIndex(0 if h.get("enabled", True) else 1)
        self.chk.setAccessibleName("処理履歴の記録")
        self.names = QComboBox()
        self.names.addItem("記録しない（ファイル#番号で表示・推奨）", "none")
        self.names.addItem("マスキング後の出力ファイル名", "masked")
        self.names.setCurrentIndex(max(0, self.names.findData(h.get("store_names", "none"))))
        self.names.setAccessibleName("一覧に表示する名前")
        self.days = QSpinBox()
        self.days.setRange(0, 3650)
        self.days.setSuffix(" 日")
        self.days.setSpecialValueText("無期限")
        self.days.setValue(int(h.get("retention_days", 365)))
        self.days.setAccessibleName("保持期間")
        form.addRow("処理履歴：", self.chk)
        form.addRow("一覧に表示する名前：", self.names)
        form.addRow("", W.muted("出力ファイル名を記録すると、ルールで検出されない語（顧客名・案件名など）がファイル名にある場合、"
                                "その語も履歴に残ります。", small=True))
        form.addRow("保持期間：", self.days)
        lay.addLayout(form)
        row = QHBoxLayout()
        b_old = W.button("保持期間より古い履歴を今すぐ削除")
        b_all = W.button("履歴をすべて削除", kind="danger")
        row.addWidget(b_old)
        row.addWidget(b_all)
        row.addStretch()
        lay.addLayout(row)
        self.msg = W.muted("", small=True)
        lay.addWidget(self.msg)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("保存する")
        bb.button(QDialogButtonBox.Cancel).setText("キャンセル")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        b_old.clicked.connect(self._purge)
        b_all.clicked.connect(self._clear)

    def _save(self):
        h = history_settings(self.store.settings)
        h.update({"enabled": bool(self.chk.currentData()), "store_names": self.names.currentData(),
                  "retention_days": self.days.value()})
        try:
            self.store.save()
        except OSError as e:
            QMessageBox.warning(self, "保存できません", f"設定を保存できませんでした（{type(e).__name__}）")
            return
        self.accept()

    def _purge(self):
        if self.days.value() <= 0:
            self.msg.setText("保持期間が「無期限」のため、削除する履歴はありません。")
            return
        try:
            n = store_for(self.store.dir).purge(self.days.value())
        except Exception as e:
            self.msg.setText(f"削除できませんでした（{type(e).__name__}）")
            return
        self.msg.setText(f"{n} 件のジョブの履歴を削除しました。")

    def _clear(self):
        if QMessageBox.question(self, "履歴をすべて削除", "処理履歴（ダッシュボードの集計元）をすべて削除します。元に戻せません。\n"
                                "（マスキングした出力ファイル・設定・辞書・料金管理の月間累計は削除されません）\n\n削除しますか？",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            store_for(self.store.dir).clear()
        except Exception as e:
            self.msg.setText(f"削除できませんでした（{type(e).__name__}）")
            return
        self.msg.setText("処理履歴をすべて削除しました。")
