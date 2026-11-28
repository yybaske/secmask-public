"""ローカルAI（Ollama）かんたんセットアップ。

① Ollama を入れる → ② 起動する → ③ AIモデルを取得する → ④ SecMask で使う
の4段階を1画面で順に進める。各段階は状態（✔ 完了 / ⚠ 未完了）を記号と文字で表示し、
次に押すボタンだけを主ボタンにする。ネット接続が必要な操作はその旨を明記する。
"""
from __future__ import annotations

import time

from PySide6.QtCore import QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QMessageBox,
                               QPlainTextEdit, QProgressBar, QScrollArea, QVBoxLayout, QWidget)

from ..core import ollama_setup as osu
from . import icons
from . import widgets as W
from .widgets import Banner, Card, button, heading, muted, set_role


class _Task(QThread):
    line = Signal(str)
    progress = Signal(str, object, object)  # バイト数は 2GB を超えるため int（32bit）にしない
    done = Signal(object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            self.done.emit(self.fn(self))
        except Exception as e:  # 画面に理由を出す（内容は固定文言＋例外種別のみ）
            self.done.emit(f"処理に失敗しました（{type(e).__name__}）")


class StepCard(Card):
    def __init__(self, num: int, title: str, desc: str):
        super().__init__(shadow=False, margins=18, spacing=8)
        top = QHBoxLayout()
        self.badge = QLabel(str(num))
        self.badge.setFixedSize(30, 30)
        self.badge.setAlignment(Qt.AlignCenter)
        self.num = num
        t = QLabel(title)
        t.setProperty("role", "h2")
        self.state = W.pill("確認中", "muted")
        top.addWidget(self.badge)
        top.addWidget(t, 1)
        top.addWidget(self.state)
        self.lay.addLayout(top)
        self.lay.addWidget(muted(desc))
        self.body = QVBoxLayout()
        self.lay.addLayout(self.body)
        self.set_state(None)

    def set_state(self, ok: bool | None, text: str = ""):
        p = W.PAL
        if ok:
            self.badge.setText("✔")
            self.badge.setStyleSheet(f"background:{p.ok}; color:{p.surface}; border-radius:15px; font-weight:700;")
            set_role(self.state, "pill-ok")
            self.state.setText(text or "✔ 完了")
        elif ok is False:
            self.badge.setText(str(self.num))
            self.badge.setStyleSheet(f"background:{p.primary}; color:{p.on_primary}; border-radius:15px; font-weight:700;")
            set_role(self.state, "pill-warn")
            self.state.setText(text or "⚠ 未完了")
        else:
            self.badge.setText(str(self.num))
            self.badge.setStyleSheet(f"border:2px solid {p.border_input}; color:{p.muted}; border-radius:15px; font-weight:700;")
            set_role(self.state, "pill-muted")
            self.state.setText(text or "－ 前の手順を先に")


class OllamaSetupDialog(QDialog):
    def __init__(self, parent, store):
        super().__init__(parent)
        self.store = store
        self.cfg = store.settings.setdefault("llm", {})
        self.url = self.cfg.get("ollama_url") or osu.DEFAULT_URL
        self.task = None
        self.setWindowTitle("ローカルAI かんたんセットアップ")
        self.resize(820, 820)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        lay.addWidget(heading("ローカルAI かんたんセットアップ"))
        lay.addWidget(muted("このPCの中で動くAI（Ollama）を準備します。AIは見落としの指摘とリスク評価に使われ、"
                            "資料の内容はこのPCの外には送られません。上から順に進めてください。"))
        self.banner = Banner()
        lay.addWidget(self.banner)

        # ① インストール
        self.s1 = StepCard(1, "Ollama を入れる", "Ollama は無料のソフトです（約1.5GB）。")
        r1 = QHBoxLayout()
        self.b_winget = button("自動でインストール", kind="primary", icon="download",
                               tip="Windows のアプリ インストーラー（winget）で Ollama を入れます。インターネットに接続します")
        self.b_site = button("公式サイトを開く", icon="arrow_right", tip="ブラウザで Ollama のダウンロードページを開きます")
        self.b_local = button("手元のインストーラーを使う", kind="ghost", icon="folder",
                              tip="社内で配布された OllamaSetup.exe などを選んで実行します（インターネット不要）")
        for b in (self.b_winget, self.b_site, self.b_local):
            r1.addWidget(b)
        r1.addStretch()
        self.s1.body.addLayout(r1)
        self.s1.body.addWidget(muted("「自動でインストール」と「公式サイトを開く」はインターネットに接続します。", small=True))
        lay.addWidget(self.s1)

        # ② 起動
        self.s2 = StepCard(2, "Ollama を起動する", "インストール後、Ollama がこのPCで動いている必要があります。")
        r2 = QHBoxLayout()
        self.b_start = button("Ollama を起動", kind="primary", icon="arrow_right")
        r2.addWidget(self.b_start)
        r2.addStretch()
        self.s2.body.addLayout(r2)
        lay.addWidget(self.s2)

        # ③ モデル
        self.s3 = StepCard(3, "AIモデルを取得する", "AIの本体（モデル）をダウンロードします。PCの性能に合わせて選んでください。")
        r3 = QHBoxLayout()
        self.cmb = QComboBox()
        self.cmb.setEditable(True)
        self.cmb.setAccessibleName("取得するモデル")
        self.cmb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb.setMinimumContentsLength(14)
        for s in osu.SUGGESTIONS:
            self.cmb.addItem(s.name, s.name)
        self.cmb.setCurrentIndex(0)
        r3.addWidget(self.cmb, 1)
        self.b_pull = button("ダウンロード", kind="primary", icon="download", tip="Ollama がインターネットからモデルを取得します")
        r3.addWidget(self.b_pull)
        self.s3.body.addLayout(r3)
        self.model_note = muted("", small=True)
        self.s3.body.addWidget(self.model_note)
        self.cmb.currentTextChanged.connect(self._note)
        self._note(self.cmb.currentText())
        self.prog = QProgressBar()
        self.prog.setVisible(False)
        self.prog.setAccessibleName("ダウンロードの進み具合")
        self.prog_lbl = muted("", small=True)
        self.prog_lbl.setVisible(False)
        self.s3.body.addWidget(self.prog)
        self.s3.body.addWidget(self.prog_lbl)
        r3b = QHBoxLayout()
        self.b_gguf = button("GGUFファイルから登録", kind="ghost", icon="folder",
                             tip="インターネットに接続できない場合、社内で配布されたモデルファイル（.gguf）を登録します")
        self.b_cancel = button("中止", kind="ghost", icon="x")
        self.b_cancel.setVisible(False)
        r3b.addWidget(self.b_gguf)
        r3b.addWidget(self.b_cancel)
        r3b.addStretch()
        self.s3.body.addLayout(r3b)
        self.models_lbl = muted("", small=True)
        self.s3.body.addWidget(self.models_lbl)
        lay.addWidget(self.s3)

        # ④ 使う
        self.s4 = StepCard(4, "SecMask で使う", "取得したモデルを選んで「このモデルで使う」を押すと設定が保存されます。")
        r4 = QHBoxLayout()
        self.cmb_use = QComboBox()
        self.cmb_use.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_use.setAccessibleName("使うモデル")
        r4.addWidget(self.cmb_use, 1)
        self.b_use = button("このモデルで使う", kind="primary", icon="check")
        r4.addWidget(self.b_use)
        self.s4.body.addLayout(r4)
        self.test_lbl = muted("", small=True)
        self.s4.body.addWidget(self.test_lbl)
        lay.addWidget(self.s4)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(120)
        self.log.setAccessibleName("処理の記録")
        self.log.setVisible(False)
        lay.addWidget(self.log)
        lay.addStretch()

        bar = QWidget()
        bar.setProperty("role", "actionbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(24, 12, 24, 12)
        self.b_refresh = button("状態を再確認", kind="ghost", icon="refresh")
        self.b_close = button("閉じる", icon="x")
        bl.addWidget(self.b_refresh)
        bl.addStretch()
        bl.addWidget(self.b_close)
        outer.addWidget(bar)

        self.b_winget.clicked.connect(self._winget)
        self.b_site.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(osu.DOWNLOAD_PAGE)))
        self.b_local.clicked.connect(self._local_installer)
        self.b_start.clicked.connect(self._start)
        self.b_pull.clicked.connect(self._pull)
        self.b_gguf.clicked.connect(self._gguf)
        self.b_cancel.clicked.connect(lambda: self.task and self.task.cancel())
        self.b_use.clicked.connect(self._use)
        self.b_refresh.clicked.connect(self.refresh)
        self.b_close.clicked.connect(self.accept)
        QTimer.singleShot(50, self.refresh)

    # ------------------------------------------------------------
    def refresh(self):
        st = osu.check(self.url, self.cfg.get("ollama_model", ""))
        self.status = st
        busy = self.task is not None and self.task.isRunning()
        self.s1.set_state(True if st.installed else False, "✔ インストール済み" if st.installed else "⚠ 未インストール")
        for b in (self.b_winget, self.b_site, self.b_local):
            b.setEnabled(not st.installed and not busy)
        self.b_winget.setEnabled(not st.installed and not busy and osu.find_winget() is not None)
        if st.installed:
            self.s2.set_state(True if st.running else False, f"✔ 起動中（v{st.version}）" if st.running else "⚠ 停止中")
        else:
            self.s2.set_state(None)
        self.b_start.setEnabled(st.installed and not st.running and bool(st.path) and not busy)
        if st.running:
            self.s3.set_state(True if st.models else False, f"✔ {len(st.models)} 個取得済み" if st.models else "⚠ 未取得")
            self.models_lbl.setText("取得済み：" + ("、".join(st.models) if st.models else "なし"))
        else:
            self.s3.set_state(None)
            self.models_lbl.setText("")
        for b in (self.b_pull, self.b_gguf):
            b.setEnabled(st.running and not busy)
        self.b_gguf.setEnabled(st.running and bool(st.path) and not busy)
        cur = self.cmb_use.currentText()
        self.cmb_use.clear()
        self.cmb_use.addItems(st.models)
        if st.configured_model in st.models:
            self.cmb_use.setCurrentText(st.configured_model)
        elif cur in st.models:
            self.cmb_use.setCurrentText(cur)
        if st.models:
            use_ok = self.cfg.get("enabled") and self.cfg.get("backend") == "ollama" and st.configured_model in st.models
            self.s4.set_state(True if use_ok else False, f"✔ {st.configured_model} を使用中" if use_ok else "⚠ 未設定")
        else:
            self.s4.set_state(None)
        self.b_use.setEnabled(bool(st.models) and not busy)

    def _on_finished(self, t):
        if self.task is t:
            self.task = None
        if getattr(self, "_closed", False):
            return
        try:
            self.refresh()
        except RuntimeError:  # 画面が既に破棄されている
            pass

    def _log(self, s: str):
        self.log.setVisible(True)
        self.log.appendPlainText(s)

    def _run(self, fn, on_done):
        from .workers import keep_alive
        t = keep_alive(_Task(fn))
        self.task = t
        t.line.connect(self._log)
        t.progress.connect(self._on_progress)
        t.done.connect(on_done)
        # 参照の解除と画面の更新は run() が本当に終わってから（finished）行う
        t.finished.connect(lambda: self._on_finished(t))
        t.start()
        self.refresh()

    def _winget(self):
        if QMessageBox.question(self, "インストール", "インターネットに接続して Ollama をインストールします（数分かかります）。よろしいですか？") != QMessageBox.Yes:
            return
        self.banner.show_message("info", "インストールしています。完了までこの画面を閉じずにお待ちください。")
        self._run(lambda t: osu.install_with_winget(t.line.emit),
                  lambda rc: self._after_install(rc == 0))

    def _after_install(self, ok: bool):
        if ok:
            self.banner.show_message("ok", "Ollama をインストールしました。続けて「Ollama を起動」を押してください。")
            time.sleep(1)
        else:
            self.banner.show_message("warn", "自動インストールできませんでした。「公式サイトを開く」からインストーラーを入手するか、IT担当者に相談してください。")

    def _local_installer(self):
        path, _ = QFileDialog.getOpenFileName(self, "Ollama のインストーラーを選ぶ", "", "インストーラー (*.exe)")
        if path and osu.run_installer(path):
            self.banner.show_message("info", "インストーラーを起動しました。画面の案内に沿って進め、終わったら「状態を再確認」を押してください。")

    def _start(self):
        st = self.status
        if osu.start_server(st.path):
            self.banner.show_message("info", "Ollama を起動しています…")
            QTimer.singleShot(2500, self._after_start)
        else:
            self.banner.show_message("danger", "Ollama を起動できませんでした。スタートメニューから「Ollama」を起動してください。")

    def _after_start(self):
        self.refresh()
        if self.status.running:
            self.banner.show_message("ok", "Ollama が起動しました。続けてAIモデルをダウンロードしてください。")
        else:
            QTimer.singleShot(3000, self.refresh)

    def _note(self, text: str):
        sug = next((x for x in osu.SUGGESTIONS if x.name == text.strip()), None)
        self.model_note.setText(f"{sug.size}・{sug.note}" if sug else "一覧にないモデル名も入力できます（例: llama3.2:3b）。")

    def _model_name(self) -> str:
        return self.cmb.currentText().strip().split()[0] if self.cmb.currentText().strip() else ""

    def _pull(self):
        name = self._model_name()
        if not name:
            return
        if QMessageBox.question(self, "ダウンロード", f"インターネットに接続してモデル「{name}」をダウンロードします。よろしいですか？") != QMessageBox.Yes:
            return
        self.prog.setVisible(True)
        self.prog.setRange(0, 0)
        self.b_cancel.setVisible(True)
        self._pulled = name
        self._run(lambda t: osu.pull_model(self.url, name, t.progress.emit, lambda: t._cancel), self._after_pull)

    def _on_progress(self, status: str, done: int, total: int):
        self.prog_lbl.setVisible(True)
        if total:
            self.prog.setRange(0, 1000)
            self.prog.setValue(int(done / total * 1000))
            self.prog_lbl.setText(f"{status}：{done / 1e9:.2f} / {total / 1e9:.2f} GB")
        else:
            self.prog_lbl.setText(status)

    def _after_pull(self, err):
        self.prog.setVisible(False)
        self.b_cancel.setVisible(False)
        self.prog_lbl.setVisible(False)
        if err:
            self.prog_lbl.setText("")
            self.banner.show_message("warn", err)
        else:
            self.prog_lbl.setText("")
            self.banner.show_message("ok", f"モデル「{self._pulled}」を取得しました。④で「このモデルで使う」を押してください。")
            self.cmb_use.setCurrentText(self._pulled)

    def _gguf(self):
        path, _ = QFileDialog.getOpenFileName(self, "モデルファイルを選ぶ", "", "GGUF モデル (*.gguf)")
        if not path:
            return
        name, ok = QInputDialog.getText(self, "モデル名", "登録する名前（半角英数字。例: company-model）：", text="secmask-model")
        if not ok or not name.strip():
            return
        name = "".join(ch for ch in name.strip().lower() if ch.isalnum() or ch in "-_.:")
        self._pulled = name
        self.prog.setVisible(True)
        self.prog.setRange(0, 0)
        work = self.store.dir / "ollama-work"
        self._run(lambda t: osu.create_from_gguf(self.status.path, name, path, work, t.line.emit),
                  lambda rc: self._after_pull(None if rc == 0 else "モデルを登録できませんでした。ファイルが正しい GGUF 形式か確認してください。"))

    def _use(self):
        model = self.cmb_use.currentText()
        if not model:
            return
        self.cfg.update({"enabled": True, "backend": "ollama", "ollama_url": self.url, "ollama_model": model})
        try:
            self.store.save()
        except OSError:
            pass
        self.test_lbl.setText("動作を確認しています…（初回は1分ほどかかることがあります）")
        self.repaint()
        from ..core.detectors import llm

        def test(t):
            try:
                be = llm.OllamaBackend(self.url, model)
                return llm.assess(be, "テスト：山田太郎の連絡先は 03-1234-5678 です。", {"PERSON": 1, "PHONE": 1})
            except llm.LLMError as e:
                return str(e)

        def done(r):
            if isinstance(r, dict):
                self.test_lbl.setText(f"✔ 使える状態です（テスト評価：{r['level']}）。次の検出からAIが使われます。")
                self.banner.show_message("ok", f"「{model}」でローカルAIを使う設定にしました。")
            else:
                self.test_lbl.setText(f"⚠ 設定は保存しましたが、動作確認に失敗しました：{r or '応答の形式が想定と異なります'}")

        self._run(test, done)

    def closeEvent(self, e):
        if self.task is not None and self.task.isRunning():
            if QMessageBox.question(self, "処理中", "処理が終わっていません。中止して閉じますか？") != QMessageBox.Yes:
                e.ignore()
                return
            self.task.cancel()
            # winget 等は途中で止められないことがあるため、スレッドは keep_alive で終了まで保持し、
            # 画面だけ閉じる（スレッドを破棄しない）
            for sig in (self.task.line, self.task.progress, self.task.done):
                try:
                    sig.disconnect()
                except (RuntimeError, TypeError):
                    pass
            self.task = None
        self._closed = True
        super().closeEvent(e)

    def accept(self):
        if self.task is not None and self.task.isRunning():
            self.close()
            return
        super().accept()
