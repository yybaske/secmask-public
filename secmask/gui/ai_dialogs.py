"""クラウドAI（Amazon Bedrock）への送信確認画面（v1.4.0）。

送信の直前に、ファイルごとの送信量（文字数・概算トークン数）・推定料金・送信する文字列（冒頭）を表示し、
利用者が許可した場合だけ送信する。送信禁止の文書は一覧に理由を表示し、送信しない。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QHeaderView, QLabel,
                               QPlainTextEdit, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..core.detectors.llm import MODE_LABELS, ai_mode
from ..core.usage import DISCLAIMER, UsageMeter
from .widgets import Banner, heading, muted


class AwsSendDialog(QDialog):
    def __init__(self, parent, job):
        super().__init__(parent)
        self.job = job
        self.setWindowTitle("クラウドAIへの送信の確認")
        self.setMinimumWidth(640)
        scr = parent.screen().availableGeometry() if parent is not None and parent.screen() else None
        if scr is not None:
            self.resize(min(1000, int(scr.width() * 0.85)), min(720, int(scr.height() * 0.85)))
        st = job.store.settings
        b = st.get("llm", {}).get("bedrock", {})
        mode = ai_mode(st)
        self.rows = job.aws_send_preview()
        meter = UsageMeter(st, job.store.dir)
        month = meter.summary()
        lay = QVBoxLayout(self)
        lay.addWidget(heading("Amazon Bedrock へ文書の一部を送信します", 2))
        ban = Banner()
        ban.close_btn.setVisible(False)
        ban.show_message("warn", "許可すると、下の表の文書から取り出した文字列（ファイルそのものではありません）が AWS へ送信されます。"
                                 "ルールで検出済みの" + ("認証情報" if b.get("redact_before_send", "credentials") == "credentials"
                                                    else "情報" if b.get("redact_before_send") == "detected" else "") +
                         ("は「■」に伏せてから送信します。" if b.get("redact_before_send", "credentials") != "none"
                          else "も伏せずに送信します（設定で変更できます）。"))
        lay.addWidget(ban)
        lay.addWidget(muted(f"利用モード：{MODE_LABELS.get(mode, mode)}　／　リージョン：{b.get('region', '')}　／　"
                            f"一次検出：{b.get('primary_model', '')}　／　追加検査：{b.get('secondary_model', '') if mode != 'aws_standard' else '（使わない）'}"))
        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(len(self.rows), 5)
        self.table.setHorizontalHeaderLabels(["ファイル", "送信", "文字数", "概算トークン", "推定料金（円）"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAccessibleName("送信するファイルの一覧")
        total = total_max = 0.0
        for i, r in enumerate(self.rows):
            send = f"送信しない（{r['blocked']}）" if r["blocked"] else "送信する"
            cost = "-" if r["blocked"] else (f"{r['cost_jpy']:,.1f}" if r["cost_max_jpy"] == r["cost_jpy"]
                                             else f"{r['cost_jpy']:,.1f}〜{r['cost_max_jpy']:,.1f}")
            for c, v in enumerate([r["file"], send, f"{r['chars']:,}", f"{r['tokens']:,}", cost]):
                it = QTableWidgetItem(v)
                if c >= 2:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(i, c, it)
            total += r["cost_jpy"]
            total_max += r["cost_max_jpy"]
        split.addWidget(self.table)
        self.sample = QPlainTextEdit()
        self.sample.setReadOnly(True)
        self.sample.setAccessibleName("送信する文字列の冒頭")
        split.addWidget(self.sample)
        split.setSizes([220, 260])
        lay.addWidget(split, 1)
        self.table.currentCellChanged.connect(lambda r, *_: self._show(r))
        if self.rows:
            self.table.setCurrentCell(0, 0)
        limit = month["monthly_limit_jpy"]
        est = f"{total:,.1f} 円" if total == total_max else f"{total:,.1f}〜{total_max:,.1f} 円（追加検査の量により変動）"
        lay.addWidget(QLabel(f"今回の推定料金：{est}　／　今月の累計（推定）：{month['month_jpy']:,.1f} 円"
                             + (f"（上限 {limit:,.0f} 円）" if limit else "")))
        lay.addWidget(muted(DISCLAIMER, small=True))
        self.chk_deep = QCheckBox("今回はすべての区間を追加検査する（詳細検査・料金が増えます）")
        self.chk_deep.setVisible(mode == "aws_precise")
        self.chk_deep.setChecked(bool(b.get("deep_scan")))
        lay.addWidget(self.chk_deep)
        bb = QDialogButtonBox()
        self.btn_send = bb.addButton("送信して確認する", QDialogButtonBox.AcceptRole)
        self.btn_no = bb.addButton("送信しない（ルールの結果だけで進む）", QDialogButtonBox.RejectRole)
        self.btn_send.setEnabled(any(not r["blocked"] for r in self.rows))
        self.btn_no.setDefault(True)  # 誤って Enter で送信しないよう、既定は「送信しない」
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _show(self, row: int):
        if 0 <= row < len(self.rows):
            r = self.rows[row]
            self.sample.setPlainText(f"（{r['file']}：送信しません。理由：{r['blocked']}）" if r["blocked"] else
                                     r["sample"] + ("\n…（以下省略）" if r["chars"] > len(r["sample"]) else ""))
