"""時間のかかる処理（検出・マスキング・検証）を別スレッドで実行し、画面を固まらせない。"""
from __future__ import annotations

import logging

from PySide6.QtCore import QThread, Signal

from ..pipeline import CancelledError, MaskJob

log = logging.getLogger(__name__)

# 実行中のスレッドへの参照。完了通知（done/succeeded 等）はスレッドの run() が終わる前に届くため、
# その時点で参照を捨てると「QThread: Destroyed while thread is still running」で異常終了する。
# Qt の finished（run() の終了後に届く）まで必ず保持する。
_ALIVE: set = set()


def keep_alive(th: QThread) -> QThread:
    _ALIVE.add(th)

    def _done():
        _ALIVE.discard(th)
        th.deleteLater()
    th.finished.connect(_done)
    return th


def wait_all(timeout_ms: int = 5000) -> bool:
    """終了時に実行中のスレッドを待つ。待ちきれなければ False。"""
    ok = True
    for th in list(_ALIVE):
        if th.isRunning():
            cancel = getattr(th, "cancel", None)
            if cancel:
                cancel()
            ok = th.wait(timeout_ms) and ok
    return ok


class JobWorker(QThread):
    progress = Signal(int, int, str)
    succeeded = Signal()
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, job: MaskJob, mode: str, out_dir: str = ""):
        super().__init__()
        self.job = job
        self.mode = mode  # "scan" / "mask" / "ai"（送信確認後のクラウドAI確認）
        self.out_dir = out_dir
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            if self.mode == "scan":
                self.job.scan(self._prog, lambda: self._cancel)
            elif self.mode == "ai":
                self.job.run_ai(self._prog, lambda: self._cancel)
            else:
                self.job.apply(self.out_dir, self._prog, lambda: self._cancel)
                self.progress.emit(0, 1, "マスキング後の再検証中…")
                self.job.verify(self._prog)
            self.succeeded.emit()
        except CancelledError:
            self.cancelled.emit()
        except Exception as e:
            log.exception("処理中にエラーが発生しました")
            self.failed.emit(f"処理中にエラーが発生しました（{type(e).__name__}）")

    def _prog(self, i, n, name):
        self.progress.emit(i, n, name)


class CallWorker(QThread):
    """通信を伴う短い処理（AIの接続テスト等）を別スレッドで実行し、画面を固まらせない（v1.4.0）。

    結果・エラーの文言だけを返す。例外の詳細（値を含み得る）は画面・ログに出さない。
    """
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn())
        except Exception as e:
            from ..core.detectors.llm import LLMError
            self.failed.emit(str(e) if isinstance(e, LLMError) else f"失敗しました（{type(e).__name__}）")


def run_in_background(fn, on_done, on_failed) -> CallWorker:
    th = keep_alive(CallWorker(fn))
    th.done.connect(on_done)
    th.failed.connect(on_failed)
    th.start()
    return th
