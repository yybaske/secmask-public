"""GUI のスモークテスト（手順①→②→③、設定画面、アクセシビリティ設定）。PySide6 未導入時はスキップ。"""
import os
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _wait(app, w, limit=120):
    t = time.time()
    while w.worker.isRunning() and time.time() - t < limit:
        app.processEvents()
        time.sleep(0.02)
    for _ in range(10):
        app.processEvents()


def test_gui_flow(store, samples, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from secmask.gui.app import MainWindow
    app = QApplication.instance() or QApplication([])
    w = MainWindow(store)
    w.apply_theme()
    w.select.add_paths([str(samples / "打合せメモ_架空商事.txt"), str(samples / "顧客一覧_架空商事.xlsx")])
    w.select.chk_ocr.setChecked(False)
    assert w.select.list.count() == 2 and w.select.btn_next.isEnabled()
    w.start_scan()
    _wait(app, w)
    assert w.stack.currentIndex() == 1
    tree = w.review.tree
    assert tree.topLevelItemCount() > 3
    # 同じ文字列は1行にまとまる
    total_rows = sum(tree.topLevelItem(i).childCount() for i in range(tree.topLevelItemCount()))
    assert total_rows < len(w.job.all_findings())
    # キーボード（Space）でチェックを外せる
    parent = tree.topLevelItem(tree.topLevelItemCount() - 1)
    parent.setExpanded(True)
    child = parent.child(0)
    tree.setCurrentItem(child)
    tree.setFocus()
    ids = child.data(0, Qt.UserRole + 1)
    QTest.keyClick(tree.viewport(), Qt.Key_Space)
    app.processEvents()
    fmap = {f.id: f for f in w.job.all_findings()}
    assert not fmap[ids[0]].selected
    # 絞り込み
    w.review.search.setText("@")
    assert 0 < tree.topLevelItemCount()
    w.review.search.setText("")
    w.start_mask(str(tmp_path / "out"))
    _wait(app, w)
    assert w.stack.currentIndex() == 2
    assert w.result.s_files.num.text() == "2"
    # 設定画面と表示設定
    w.open_settings()
    assert w.stack.currentIndex() == 3 and w.settings.tabs.nav.count() >= 9
    w.settings.ui_scale.setCurrentIndex(2)
    w.settings.ui_hc.setChecked(True)
    assert store.settings["ui"]["high_contrast"] and store.settings["ui"]["font_scale"] == 1.5
    w.settings.lbl_dirty.setText("")
    w.close_settings()
    assert w.stack.currentIndex() == 2
    w.close()


def test_preview_widget(store, samples):
    from PySide6.QtWidgets import QApplication
    from secmask.gui.preview_widget import PreviewWidget
    from secmask.pipeline import MaskJob
    app = QApplication.instance() or QApplication([])
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(samples / "打合せメモ_架空商事.txt"), str(samples / "議事録_架空商事.pdf")])
    job.scan()
    w = PreviewWidget(job)
    txt = next(f for f in job.files if f.fmt == "txt")
    w.show_file(txt)
    before, after = w.before.toPlainText(), w.after.toPlainText()
    assert "taro.yamada@kakuu-shoji.example" in before
    assert "taro.yamada@kakuu-shoji.example" not in after and "@example.invalid" in after
    # 対象外にするとプレビューにも反映される
    email = next(f for f in txt.findings if f.category == "EMAIL")
    job.set_selected([email.id], False)
    w._do_refresh()
    assert email.text in w.after.toPlainText()
    clicked = []
    w.finding_clicked.connect(clicked.append)
    from PySide6.QtCore import QUrl
    w._clicked(QUrl(f"f:{email.id}"))
    assert clicked == [email.id]
    pdf = next(f for f in job.files if f.fmt == "pdf")
    w.show_file(pdf)
    assert w.stack.currentIndex() == 1 and w.img_after.lbl.pixmap() is not None


def test_ollama_setup_dialog_offline(store):
    """Ollama 未導入・未起動でも、かんたんセットアップ画面が開き、次の手順だけが押せる。"""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from secmask.gui.ollama_dialog import OllamaSetupDialog
    store.settings.setdefault("llm", {})["ollama_url"] = "http://127.0.0.1:9"
    d = OllamaSetupDialog(None, store)
    d.refresh()
    assert not d.b_start.isEnabled() or d.status.installed
    assert not d.b_pull.isEnabled() and not d.b_use.isEnabled()
    d.close()


def test_gui_exe_with_file_args_opens_gui(monkeypatch):
    import secmask.__main__ as m
    monkeypatch.setattr(m.sys, "frozen", True, raising=False)
    monkeypatch.setattr(m.sys, "executable", r"C:\\Apps\\SecMask\\SecMask.exe")
    assert m._is_gui_exe()
    monkeypatch.setattr(m.sys, "executable", r"C:\\Apps\\SecMask\\secmask-cli.exe")
    assert not m._is_gui_exe()


def test_toggle_then_save_immediately(store, samples, tmp_path):
    """チェックを外して戻した直後（反映待ちの間）に保存しても、原文が出力に残らない。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from secmask.gui.app import MainWindow
    app = QApplication.instance() or QApplication([])
    w = MainWindow(store)
    w.select.add_paths([str(samples / "打合せメモ_架空商事.txt")])
    w.select.chk_ocr.setChecked(False)
    w.start_scan()
    _wait(app, w)
    tree = w.review.tree
    parent = tree.topLevelItem(0)
    child = parent.child(0)
    fmap = {f.id: f for f in w.job.all_findings()}
    text = fmap[child.data(0, Qt.UserRole + 1)[0]].text
    child.setCheckState(0, Qt.Unchecked)
    child.setCheckState(0, Qt.Checked)  # タイマーが動く前に保存
    assert w.review._pending.isActive()
    w.start_mask(str(tmp_path / "out"))
    _wait(app, w)
    out = w.job.files[0].output_path
    assert out and text not in open(out, encoding="utf-8").read()
    w.close()


def test_ollama_progress_over_2gb(store):
    """2GB を超えるモデルのダウンロード進捗でもエラーにならない（Qt の int は 32bit）。"""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from secmask.gui.ollama_dialog import OllamaSetupDialog, _Task
    d = OllamaSetupDialog(None, store)
    t = _Task(lambda task: None)
    t.progress.connect(d._on_progress)
    t.progress.emit("ダウンロードしています", 2_497_280_480, 5_200_000_000)
    app.processEvents()
    assert d.prog.maximum() == 1000 and d.prog.value() == 480
    assert "2.50 / 5.20 GB" in d.prog_lbl.text()
    d.close()


def test_thread_kept_until_finished(store):
    """完了通知の直後に参照を捨てても、スレッドが終わるまで破棄されない（QThread: Destroyed... の防止）。"""
    import gc
    import time
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from secmask.gui import workers
    from secmask.gui.ollama_dialog import OllamaSetupDialog
    d = OllamaSetupDialog(None, store)
    results = []

    def slow(task):
        task.done.emit("ok")  # 完了通知を出した後も少し動き続ける
        time.sleep(0.3)
        return "ok"
    d._run(slow, results.append)
    t0 = time.time()
    while (workers._ALIVE or d.task is not None) and time.time() - t0 < 5:
        app.processEvents()
        gc.collect()
        time.sleep(0.01)
    assert results and not workers._ALIVE and d.task is None
    # 実行中に閉じても、スレッドは保持されたまま終わる
    d2 = OllamaSetupDialog(None, store)
    d2._run(lambda task: time.sleep(0.3), lambda r: None)
    from PySide6.QtWidgets import QMessageBox
    import unittest.mock as um
    with um.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        d2.close()
    gc.collect()
    assert workers._ALIVE
    assert workers.wait_all(3000)
    for _ in range(20):
        app.processEvents()
    assert not workers._ALIVE
