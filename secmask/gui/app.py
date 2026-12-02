"""GUI メインウィンドウ（PySide6）。

構成: ヘッダー（アプリ名・手順表示・設定・使い方）＋ 手順①〜③ の画面 ＋ 設定画面。
画面は業務処理（pipeline.MaskJob）を呼ぶだけで、処理ロジックは持たない（フロント／バックエンド分離）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QProgressDialog, QStackedWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from ..core.categories import get_category
from ..core.config import ConfigStore
from ..core.models import Status
from ..core.safelog import setup_logging
from ..pipeline import MaskJob
from .settings_page import SettingsPage
from .step_result import ResultPage
from .step_review import ReviewPage
from .step_select import SelectPage
from . import icons
from . import widgets as widgets_mod
from .theme import FONT_FAMILIES, build_qss, palette, qpalette
from .widgets import Stepper, announce, button

HELP = """<h3>使い方（3つの手順）</h3>
<ol>
<li><b>ファイルを選ぶ</b>：ファイルやフォルダをドラッグ＆ドロップし、用途を選んで「検出を開始する」。</li>
<li><b>内容を確認する</b>：見つかった情報を確認。機密でないものはチェックを外し、見落としは「見落としを追加」。</li>
<li><b>保存と結果</b>：「マスキングして保存」。結果が「✔ 自動検証完了」でも、共有前に内容を確認してください。</li>
</ol>
<h3>キーボード操作</h3>
<ul><li>Tab／Shift+Tab：項目の移動　Space／Enter：決定・チェック切り替え</li>
<li>Ctrl+O：ファイルを追加　Ctrl+Enter：次へ進む　Ctrl+F：検索　Ctrl+,：設定　Ctrl+S：設定を保存　F1：この説明</li></ul>
<p>元のファイルは変更されません。処理はすべてこのパソコンの中で行われ、外部には送信されません。</p>"""


class MainWindow(QMainWindow):
    def __init__(self, store: ConfigStore | None = None):
        super().__init__()
        self.store = store or ConfigStore()
        self.setWindowTitle(f"{APP_NAME}  v{__version__}")
        self._fit_to_screen()
        self.pal = palette(bool(self.store.settings.get("ui", {}).get("high_contrast")))
        self.job = self._make_job(self.store.settings.get("last_profile", "external"))
        self.worker = None
        self._prev_page = 0

        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        header = QFrame()
        header.setProperty("role", "header")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(24, 10, 24, 10)
        hl.setSpacing(10)
        self.logo = QLabel()
        self.logo.setProperty("role", "logo")
        self.logo.setFixedSize(36, 36)
        self.logo.setAlignment(Qt.AlignCenter)
        self.logo.setAccessibleName("")
        hl.addWidget(self.logo)
        tbox = QVBoxLayout()
        tbox.setSpacing(0)
        title = QLabel("SecMask")
        title.setProperty("role", "h2")
        sub_t = QLabel("")
        sub_t.setProperty("role", "small")
        self.sub_title = sub_t
        self._update_subtitle()
        tbox.addWidget(title)
        tbox.addWidget(sub_t)
        hl.addLayout(tbox)
        hl.addSpacing(28)
        self.stepper = Stepper()
        hl.addWidget(self.stepper)
        hl.addStretch(1)
        self.btn_dash = button("ダッシュボード", kind="ghost", icon="chart",
                               tip="処理実績・AIの利用状況・推定料金の集計（Ctrl+D）")
        self.btn_settings = button("設定", kind="ghost", icon="settings", tip="検出ルールや辞書、表示の設定（Ctrl+,）")
        self.btn_help = button("使い方", kind="ghost", icon="help", tip="操作方法とキーボード操作（F1）")
        hl.addWidget(self.btn_dash)
        hl.addWidget(self.btn_settings)
        hl.addWidget(self.btn_help)
        v.addWidget(header)

        self.stack = QStackedWidget()
        self.stack.setObjectName("pages")
        self.select = SelectPage(self)
        self.review = ReviewPage(self)
        self.result = ResultPage(self)
        self.settings = SettingsPage(self)
        from .dashboard import DashboardPage
        self.dashboard = DashboardPage(self)  # v1.5.0
        for w in (self.select, self.review, self.result, self.settings, self.dashboard):
            self.stack.addWidget(w)
        v.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.live = QLabel("準備ができました。ファイルは外部に送信されません。")
        self.statusBar().addWidget(self.live, 1)

        self.select.next_requested.connect(self.start_scan)
        self.review.back_requested.connect(lambda: self.goto(0))
        self.review.mask_requested.connect(self.start_mask)
        self.result.back_requested.connect(lambda: self.goto(1))
        self.result.restart_requested.connect(self.restart)
        self.settings.close_requested.connect(self.close_settings)
        self.settings.profiles_changed.connect(self.select.reload_profiles)
        self.settings.ui_changed.connect(self.apply_theme)
        self.btn_settings.clicked.connect(self.open_settings)
        self.btn_help.clicked.connect(self.show_help)
        self.btn_dash.clicked.connect(self.open_dashboard)
        self.dashboard.close_requested.connect(self.close_dashboard)
        QShortcut(QKeySequence("Ctrl+D"), self, activated=self.open_dashboard)
        QShortcut(QKeySequence("F1"), self, activated=self.show_help)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=self.open_settings)
        QShortcut(QKeySequence("Ctrl+O"), self, activated=lambda: self.stack.currentIndex() == 0 and self.select.pick_files())
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._next)
        self.goto(0)
        QTimer.singleShot(300, self._check_inbox)
        if not os.environ.get("SECMASK_NO_WELCOME"):
            QTimer.singleShot(200, self._welcome)

    # ------------------------------------------------------------ 基本
    def _make_job(self, pid):
        job = MaskJob(self.store, pid, tesseract_cmd=self.store.settings.get("tesseract_cmd", ""))
        job.ctx.ocr_lang = self.store.settings.get("ocr_lang", "jpn+eng")
        return job

    def new_job(self):
        self.job.pseudonyms.clear()
        self.job = self._make_job(self.select.profile_id() if hasattr(self, "select") else "external")

    def say(self, text: str):
        self.live.setText(text)
        announce(self.live, text)

    def goto(self, idx: int):
        self.stack.setCurrentIndex(idx)
        if idx <= 2:
            self.stepper.set_current(idx)
            self.stepper.setVisible(True)
        page = self.stack.currentWidget()
        names = ["手順1 ファイルを選ぶ", "手順2 内容を確認する", "手順3 保存と結果", "設定", "ダッシュボード"]
        self.say(f"{names[idx]} の画面です")
        target = {0: self.select.btn_files, 1: self.review.tree, 2: self.result.btn_new, 3: self.settings.tabs.nav,
                  4: self.dashboard.tabs}[idx]
        target.setFocus()

    # ------------------------------------------------------------ ダッシュボード（v1.5.0）
    def open_dashboard(self):
        if self.stack.currentIndex() == 4:
            return
        if self.stack.currentIndex() == 3:
            self.close_settings()
            if self.stack.currentIndex() == 3:
                return  # 未保存の設定変更があり、戻らなかった
        self._prev_page = self.stack.currentIndex()
        self.stepper.setVisible(False)
        self.goto(4)
        self.dashboard.refresh()

    def close_dashboard(self):
        self.goto(self._prev_page if self._prev_page <= 2 else 0)

    def _next(self):
        i = self.stack.currentIndex()
        if i == 0 and self.select.btn_next.isEnabled():
            self.start_scan()
        elif i == 1 and self.review.btn_mask.isEnabled():
            self.start_mask(self.review.out_dir.text().strip())

    def apply_theme(self):
        ui = self.store.settings.get("ui", {})
        self.pal = palette(bool(ui.get("high_contrast")))
        widgets_mod.set_palette(self.pal)
        scale = float(ui.get("font_scale", 1.0))
        from . import widgets as _W
        _W.REDUCE_EFFECTS = bool(ui.get("reduce_effects", _is_remote_session()))
        app = QApplication.instance()
        f = app.font()
        f.setFamilies(FONT_FAMILIES)
        f.setPointSizeF(10.5 * scale)
        app.setFont(f)
        app.setPalette(qpalette(self.pal))
        from .theme import ensure_assets
        assets = ensure_assets(str(self.store.dir / "ui-assets"), self.pal)
        app.setStyleSheet(build_qss(self.pal, scale, assets))
        self.logo.setPixmap(icons.pixmap("shield", self.pal.on_primary, 22))
        # テーマ切り替え時にアイコン・影を描き直す
        from .widgets import Card, DropZone, Stat, elevate
        for w in self.findChildren(Stat):
            w._paint()
            elevate(w, blur=18, dy=2, alpha=14)
        for w in self.findChildren(DropZone):
            w._paint_icon()
        for w in self.findChildren(Card):
            elevate(w)
        self.stepper.update()
        self.review.set_compact(scale >= 1.4 or self.width() < self.COMPACT_WIDTH)
        if self.job.scanned:
            self.review.rebuild()

    def _update_subtitle(self) -> None:
        """ヘッダーの説明。クラウドAI（AWS）を使う設定のときは「このPCの中だけで処理」と表示しない（v1.4.0）。"""
        from ..core.detectors.llm import AWS_MODES, ai_mode, external_send_allowed
        if ai_mode(self.store.settings) in AWS_MODES and external_send_allowed(self.store.settings):
            self.sub_title.setText("機密情報マスキング・クラウドAI（Amazon Bedrock）連携：送信前に確認します")
        else:
            self.sub_title.setText("機密情報マスキング・このPCの中だけで処理")

    # 既定の大きさ（画面に収まらない場合は作業領域に合わせて縮める）
    DEFAULT_SIZE = (1360, 900)
    MIN_SIZE = (980, 640)
    # これより狭いときは、確認画面の一覧と詳細を上下に並べる（一般的なノート PC の幅では左右に並べる, v1.6.2）
    COMPACT_WIDTH = 1100

    def _fit_to_screen(self) -> None:
        """初期ウィンドウを画面（タスクバーを除く作業領域）に収まる大きさにして中央に置く。"""
        scr = self.screen() or QApplication.primaryScreen()
        if scr is None:
            self.resize(*self.DEFAULT_SIZE)
            self.setMinimumSize(*self.MIN_SIZE)
            return
        avail = scr.availableGeometry()
        # タイトルバー・枠の分の余白を残す
        max_w, max_h = int(avail.width() * 0.92), int(avail.height() * 0.90)
        self.setMinimumSize(min(self.MIN_SIZE[0], max_w), min(self.MIN_SIZE[1], max_h))
        w, h = min(self.DEFAULT_SIZE[0], max_w), min(self.DEFAULT_SIZE[1], max_h)
        self.resize(w, h)
        self.move(avail.x() + (avail.width() - w) // 2, avail.y() + (avail.height() - h) // 2)

    def restore_window_state(self) -> None:
        """前回終了時の位置・大きさ（最大化状態を含む）を復元する。なければ画面に合わせた既定値。"""
        from PySide6.QtCore import QByteArray
        saved = self.store.settings.get("ui", {}).get("window_geometry")
        if not saved:
            return
        try:
            ok = self.restoreGeometry(QByteArray.fromBase64(saved.encode("ascii")))
        except Exception:
            ok = False
        if not ok:
            self._fit_to_screen()

    def ensure_on_screen(self) -> None:
        """表示後（枠の大きさが確定してから）作業領域からはみ出していれば既定値に戻す。
        解像度・拡大率の変更やモニターの取り外しで、前回の位置・大きさが合わなくなった場合の対策。"""
        scr = self.screen() or QApplication.primaryScreen()
        if scr is not None and not self.isMaximized():
            avail = scr.availableGeometry()
            frame = self.frameGeometry()  # タイトルバー・枠を含む大きさで判定
            off_screen = not avail.contains(frame.center()) or frame.top() < avail.top()
            too_big = frame.width() > avail.width() or frame.height() > avail.height()
            if off_screen or too_big:
                self._fit_to_screen()

    def _save_window_state(self) -> None:
        try:
            self.store.settings.setdefault("ui", {})["window_geometry"] = \
                bytes(self.saveGeometry().toBase64()).decode("ascii")
        except Exception:
            pass

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "review"):
            scale = float(self.store.settings.get("ui", {}).get("font_scale", 1.0))
            self.review.set_compact(scale >= 1.4 or self.width() < self.COMPACT_WIDTH)
        if hasattr(self, "sub_title"):
            # 狭い画面では、ヘッダーの説明文を隠して手順表示（ステッパー）が欠けないようにする（v1.6.2）
            self.sub_title.setVisible(self.width() >= 1180)

    def show_help(self):
        box = QMessageBox(self)
        box.setWindowTitle("使い方")
        box.setTextFormat(Qt.RichText)
        box.setText(HELP)
        manual = _manual_path()
        b_manual = box.addButton("詳しいマニュアルを開く", QMessageBox.ActionRole) if manual else None
        box.addButton("閉じる", QMessageBox.AcceptRole)
        box.exec()
        if b_manual is not None and box.clickedButton() is b_manual:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(manual)))

    def _welcome(self):
        """初回起動時の案内（ITに不慣れな方向け）。"""
        if self.store.settings.get("welcomed"):
            return
        box = QMessageBox(self)
        box.setWindowTitle("SecMask へようこそ")
        box.setTextFormat(Qt.RichText)
        box.setText(WELCOME)
        box.setStyleSheet("QLabel{min-width:560px;}")
        b_ai = box.addButton("ローカルAIも準備する（任意）", QMessageBox.ActionRole)
        box.addButton("はじめる", QMessageBox.AcceptRole)
        box.exec()
        self.store.settings["welcomed"] = True
        try:
            self.store.save()
        except OSError:
            pass
        if box.clickedButton() is b_ai:
            from .ollama_dialog import OllamaSetupDialog
            OllamaSetupDialog(self, self.store).exec()

    def open_settings(self):
        if self.stack.currentIndex() != 3:
            self._prev_page = self.stack.currentIndex()
        self.settings.reload_profiles()
        self.stepper.setVisible(False)
        self.goto(3)

    def close_settings(self):
        if self.settings.lbl_dirty.text() and QMessageBox.question(
                self, "保存していない変更", "保存していない変更があります。破棄して戻りますか？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if self.settings.lbl_dirty.text():
            self.store.load()  # 未保存の変更を破棄
        self._update_subtitle()
        self.goto(self._prev_page)

    def restart(self):
        self.new_job()
        self.select.refresh()
        self.select.banner.hide_banner()
        self.review.out_dir.clear()
        self.goto(0)

    def _check_inbox(self):
        new = self.store.packs.inbox_new()
        if new:
            self.select.banner.show_message("info", f"受信フォルダに新しいルールパックが {len(new)} 件あります。内容を確認して取り込めます。",
                                            "確認する", self._open_inbox)

    def _open_inbox(self):
        self.open_settings()
        idx = [self.settings.tabs.nav.item(i).text() for i in range(self.settings.tabs.nav.count())].index("ルールパック（自動更新）")
        self.settings.tabs.setCurrentIndex(idx)
        self.settings.check_inbox()

    # ------------------------------------------------------------ 実行
    def _run(self, mode, title, on_done, out_dir=""):
        from .workers import JobWorker, keep_alive
        dlg = QProgressDialog(title, "中止する", 0, 100, self)
        dlg.setWindowTitle("処理中")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setMinimumWidth(460)
        w = keep_alive(JobWorker(self.job, mode, out_dir))
        self.worker = w

        import time as _time
        state = {"label": title, "since": _time.monotonic(), "ai": False}

        def prog(i, n, name):
            ai = "ローカルAI" in (name or "") or "クラウドAI" in (name or "")
            if ai:
                dlg.setRange(0, 0)  # AIの応答待ちは長くなるため、動き続ける表示にする
            else:
                dlg.setRange(0, max(n, 1))
                dlg.setValue(i)
            if ai and not state["ai"]:
                state["since"] = _time.monotonic()
            state["ai"] = ai
            text = f"{title}（{min(i + 1, n)}/{n}）\n{name}" if name else title
            if ai:
                text += "\n「中止する」は、確認中の区間が終わった時点で反映されます。"
            state["label"] = text
            dlg.setLabelText(text)

        beat = QTimer(dlg)
        beat.setInterval(1000)

        def heartbeat():
            if state["ai"]:
                el = int(_time.monotonic() - state["since"])
                dlg.setLabelText(state["label"] + f"\n（応答待ち {el} 秒）")
        beat.timeout.connect(heartbeat)
        beat.start()

        def finish(err=None):
            beat.stop()
            dlg.close()
            if err:
                QMessageBox.critical(self, "エラー", err)
                self.say(err)
            else:
                on_done()

        w.progress.connect(prog)
        dlg.canceled.connect(w.cancel)
        w.succeeded.connect(lambda: finish())
        w.failed.connect(lambda m: finish(m))
        w.cancelled.connect(lambda: finish("処理を中止しました。"))
        self.say(title)
        w.start()

    def start_scan(self):
        if not self.job.files:
            return
        pid = self.select.profile_id()
        self.store.settings["last_profile"] = pid
        self.job.set_profile(pid)
        self.job.ctx.ocr_enabled = self.select.chk_ocr.isChecked()
        self.job.ctx.tesseract_cmd = self.store.settings.get("tesseract_cmd", "")
        self.job.aws_consent = False  # 送信はジョブごとに確認する
        self.job.deep_scan = None
        self._run("scan", "機密情報を探しています", self._scan_done)

    def _scan_done(self):
        if self.job.ai_pending:
            # v1.4.0: ルール検出が終わった時点で、クラウドAIへ送る内容と推定料金を確認してもらう
            from .ai_dialogs import AwsSendDialog
            dlg = AwsSendDialog(self, self.job)
            if dlg.exec() == AwsSendDialog.Accepted:
                self.job.deep_scan = True if dlg.chk_deep.isChecked() else None
                self._run("ai", "クラウドAIで確認しています", self._scan_finished)
                return
            self.job.decline_ai()
        self._scan_finished()

    def _scan_finished(self):
        self.review.load()
        if self.job.history_error:
            self.review.banner.show_message("warn", self.job.history_error)
        self.goto(1)
        n = len(self.job.all_findings())
        self.say(f"検出が終わりました。{n} 箇所見つかりました。")

    def start_mask(self, out_dir: str):
        self.review.flush()  # 保留中のチェック変更を必ず確定してから保存する
        job = self.job
        excluded = job.excluded_high_risk()
        if excluded:
            cats = "、".join(sorted({get_category(f.category).name for f in excluded}))
            if QMessageBox.warning(self, "重要な情報が対象外になっています",
                                   f"リスクが高い情報 {len(excluded)} 箇所（{cats}）をマスキングしない設定になっています。"
                                   "このまま保存すると、これらの情報は残ります。保存しますか？",
                                   QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        first = next((f for f in job.files if f.status != Status.FAILED), None)
        if first is None:
            self.review.banner.show_message("danger", "保存できるファイルがありません。")
            return
        out = out_dir or os.path.join(os.path.dirname(first.path), "masked_output")
        self._run("mask", "マスキングして保存し、再検査しています", self._mask_done, out)

    def _mask_done(self):
        self.result.load()
        self.goto(2)
        s = self.job.summary()
        self.say(f"保存しました。自動検証完了 {s['verified_files']} 件、要確認 {s['review_files']} 件、処理失敗 {s['failed_files']} 件です。")
        cands = self.job.feedback_candidates()
        if self.job.history_error:
            self.result.banner.show_message("warn", self.job.history_error)
        elif cands:
            self.result.banner.show_message(
                "info", f"今回の手動対応（追加・対象外）が {len(cands)} 件あります。次回から自動で反映するための「学習候補」として保存できます（設定画面で承認後に反映）。",
                "学習候補として保存", lambda: self._save_feedback(cands))

    def _save_feedback(self, cands):
        n = self.store.add_feedback(cands, self.job.profile.id)
        try:
            self.store.save()
        except OSError:
            pass
        record_learning(self.store, "candidate", cands)
        self.result.banner.show_message("ok", f"{n} 件を学習候補に保存しました。設定 →「学習候補」で承認すると次回から反映されます。")

    def closeEvent(self, e):
        from .workers import _ALIVE, wait_all
        if any(t.isRunning() for t in _ALIVE):
            if QMessageBox.question(self, "処理中", "処理が終わっていません。中止して終了しますか？",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                e.ignore()
                return
            self.say("処理を中止しています…")
            if not wait_all(10000):
                QMessageBox.information(self, "処理中", "処理の中止に時間がかかっています。少し待ってからもう一度閉じてください。")
                e.ignore()
                return
        self._save_window_state()
        try:
            self.store.save()  # 設定のみ。置き換え表は保存しない
        except OSError:
            pass
        self.job.pseudonyms.clear()
        super().closeEvent(e)


WELCOME = """<h3>SecMask へようこそ</h3>
<p>資料から個人情報やパスワードなどを見つけて、伏せ字にした<b>共有用のコピー</b>を作ります。<br>
元のファイルは変更されません。インターネットにも接続しません。</p>
<p><b>使い方は3ステップです。</b></p>
<ol>
<li><b>ファイルを選ぶ</b> … 画面にファイルをドラッグするか「ファイルを選ぶ」を押します。</li>
<li><b>内容を確認する</b> … 見つかった情報を確認し、伏せ字にしない物はチェックを外します。</li>
<li><b>保存と結果</b> … 「マスキングして保存」を押すと、元のファイルと同じ場所の「masked_output」フォルダに保存されます。</li>
</ol>
<p>「【要確認】」で始まるファイルは、そのまま共有せず中身を確認してください。<br>
わからないときは右上の「使い方」（F1キー）を押してください。</p>"""


def _is_remote_session() -> bool:
    """リモートデスクトップ接続中か（接続中は影の描画が特に重いため、既定で視覚効果を減らす）。"""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetSystemMetrics(0x1000))  # SM_REMOTESESSION
    except Exception:
        return False


def _manual_path():
    cands = []
    if getattr(sys, "frozen", False):
        cands.append(Path(sys.executable).parent / "docs" / "操作マニュアル.html")
    cands.append(Path(__file__).resolve().parents[2] / "dist" / "SecMask" / "docs" / "操作マニュアル.html")
    return next((c for c in cands if c.exists()), None)


def record_learning(store, kind: str, cands: list) -> None:
    """学習候補の追加・承認・却下の件数をダッシュボード用に記録する（文字列は記録しない）。失敗しても無視する。"""
    try:
        from ..core.history import store_for
        by_src: dict[str, int] = {}
        for c in cands:
            src = "ai" if str(c.get("source", "")).startswith("ai") else "manual"
            by_src[src] = by_src.get(src, 0) + 1
        st = store_for(store.dir)
        for src, n in by_src.items():
            st.record_learning(kind, src, n)
    except Exception:
        pass


def _install_excepthook(log_dir) -> None:
    """想定外のエラーでアプリが黙って落ちないようにする。内容（値）は表示・記録しない。"""
    import logging

    def hook(et, ev, tb):
        logging.getLogger("secmask").error("想定外のエラー", exc_info=(et, ev, tb))
        try:
            QMessageBox.critical(None, "SecMask",
                                 "想定外のエラーが発生しました。作業中のファイルは共有しないでください。\n"
                                 "アプリを再起動してもう一度お試しください。繰り返す場合は IT 担当者に連絡し、"
                                 f"次のフォルダのログを渡してください：\n{log_dir}\n（ログに資料の内容は含まれません）")
        except Exception:
            pass
    sys.excepthook = hook


def main(files: list | None = None) -> int:
    store = ConfigStore()
    setup_logging(store.dir / "logs")
    _install_excepthook(store.dir / "logs")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("SecMask")
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    ico = base / "assets" / "secmask.png"
    if ico.exists():
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(str(ico)))
    app.setStyle("Fusion")
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    app.setFont(f)
    w = MainWindow(store)
    w.apply_theme()
    w.restore_window_state()
    w.show()
    QTimer.singleShot(0, w.ensure_on_screen)
    if files:
        QTimer.singleShot(0, lambda: w.select.add_paths(files))
    return app.exec()
