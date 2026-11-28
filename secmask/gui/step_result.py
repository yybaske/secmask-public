"""手順③ 保存と結果：ファイルごとの結果を「状態・意味・次にすること」の文章で示す。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QScrollArea, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from ..core.categories import get_category
from ..core.models import Status
from ..report import export_mapping_encrypted, preview, write_csv, write_html, write_json
from ..verify import DISCLAIMER
from .theme import RISK_ICON
from . import icons
from . import widgets as W
from .widgets import Banner, Stat, button, elevate, heading, muted, set_role

STATUS_TEXT = {
    Status.VERIFIED: ("ok", "✔ 自動検証完了", "保存したファイルを再検査し、問題は見つかりませんでした。念のため内容を開いて確認してから共有してください。"),
    Status.NEEDS_REVIEW: ("warn", "⚠ 要確認", "検査できない部分や、残っている可能性のある情報があります。下の「確認が必要な点」を見て、保存したファイルを目視で確認してください。"),
    Status.FAILED: ("danger", "✖ 処理失敗", "このファイルは保存されていません。共有しないでください。"),
    Status.MASKED: ("info", "■ マスキング済み", "保存しましたが、再検査はまだです。"),
}
# 一般公開版: 「要確認」のうち、検査できなかった部分（未検査の要素・AI検査未完了）があるものを区別して示す
INCOMPLETE_TEXT = ("warn", "⚠ 検査未完了あり",
                   "このファイルには検査できなかった部分があります（例：画像・埋め込みファイル・AIの確認が途中で終了した箇所）。"
                   "機密情報が残っている可能性があるため、下の「確認が必要な点」を見て、保存したファイルを必ず目視で確認してください。")


def unscanned_count(fj) -> int:
    """検査できなかった要素の数（未検査の要素・AI検査未完了）。"""
    return sum(1 for i in fj.issues if i.level == "要確認" and ("未検査" in i.message or "AI検査未完了" in i.message))


def status_text(fj) -> tuple[str, str, str]:
    if fj.status == Status.NEEDS_REVIEW and unscanned_count(fj):
        return INCOMPLETE_TEXT
    return STATUS_TEXT.get(fj.status, ("info", fj.status.value, ""))


class FileCard(QFrame):
    """ファイルごとの結果（白いカード＋状態の札。状態は札の色・記号・文字の3つで示す）。"""

    def __init__(self, fj, on_open, on_preview):
        super().__init__()
        kind, label, meaning = status_text(fj)
        self.setProperty("role", "card")
        elevate(self, blur=18, dy=2, alpha=14)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("file", W.PAL.muted, 22))
        top.addWidget(ic, 0, Qt.AlignVCenter)
        name = QLabel(fj.display_name)
        name.setProperty("role", "h2")
        name.setWordWrap(True)
        top.addWidget(name, 1)
        top.addWidget(W.pill(label, kind), 0, Qt.AlignVCenter)
        if fj.risk:
            r = W.pill(f"リスク {RISK_ICON[fj.risk.value]}", "danger" if fj.risk.is_high else "muted")
            r.setToolTip("／".join(fj.risk_reasons))
            top.addWidget(r, 0, Qt.AlignVCenter)
        lay.addLayout(top)
        detail = meaning
        if fj.status == Status.FAILED and fj.error:
            detail += f"（理由：{fj.error}）"
        masked = sum(1 for x in fj.findings if x.status == Status.MASKED)
        if fj.output_path:
            detail += f"\n保存先：{os.path.basename(fj.output_path)}　／　置き換えた箇所：{masked} 箇所"
        if fj.ai_assessment:
            detail += f"\nAIの評価：{fj.ai_assessment['level']}（{'、'.join(fj.ai_assessment.get('reasons', []))}）"
        if fj.ai_status:
            # v1.4.0: 「AI検査完了（指摘0件）」と「AI検査未完了」を区別して表示
            mark = {"完了": "✔", "未完了": "⚠", "対象外": "－"}.get(fj.ai_status, "")
            detail += f"\n{mark} AI検査：{fj.ai_status}（{fj.ai_detail}）"
        if fj.ai_usage and fj.ai_usage.get("calls"):
            u = fj.ai_usage
            detail += (f"\nクラウドAI利用：{u['calls']} 回・入力 {u['input_tokens']:,}／出力 {u['output_tokens']:,} トークン・"
                       f"推定 {u.get('cost_jpy', 0):,.1f} 円")
        d = muted(detail)
        d.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(d)
        if fj.output_path:
            row = QHBoxLayout()
            row.addStretch()
            pv_btn = button("プレビュー", kind="ghost", icon="eye", tip="保存した内容を変更前と並べて確認します",
                            name=f"{fj.display_name} のプレビュー")
            pv_btn.clicked.connect(lambda: on_preview(fj))
            b = button("フォルダで表示", kind="ghost", icon="folder", tip=f"{os.path.basename(fj.output_path)} がある場所を開きます",
                       name=f"{fj.display_name} の保存先フォルダを開く")
            b.clicked.connect(lambda: on_open(fj.output_path))
            row.addWidget(pv_btn)
            row.addWidget(b)
            lay.addLayout(row)
        self.setAccessibleName(f"{fj.display_name}：{label}。{meaning}")


class ResultPage(QWidget):
    back_requested = Signal()
    restart_requested = Signal()

    def __init__(self, win):
        super().__init__()
        self.win = win
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        self.lay = QVBoxLayout(body)
        self.lay.setContentsMargins(32, 24, 32, 24)
        self.lay.setSpacing(12)
        from .step_select import centered
        scroll.setWidget(centered(body))
        outer.addWidget(scroll, 1)

        self.title = heading("保存が完了しました")
        self.lay.addWidget(self.title)
        self.headline = QLabel("")
        self.headline.setProperty("role", "big")
        self.headline.setWordWrap(True)
        self.lay.addWidget(self.headline)
        disc = Banner()
        disc.close_btn.setVisible(False)
        disc.show_message("warn", DISCLAIMER)
        self.lay.addWidget(disc)
        self.banner = Banner()
        self.lay.addWidget(self.banner)

        stats = QHBoxLayout()
        self.s_files, self.s_masked, self.s_ok, self.s_review, self.s_fail = (
            Stat("処理したファイル", "file", "info"), Stat("置き換えた箇所", "shield", "info"),
            Stat("✔ 自動検証完了", "check", "ok"), Stat("⚠ 要確認", "warn", "warn"), Stat("✖ 処理失敗", "error", "danger"))
        for s in (self.s_files, self.s_masked, self.s_ok, self.s_review, self.s_fail):
            stats.addWidget(s)
        self.lay.addLayout(stats)

        self.lay.addWidget(heading("ファイルごとの結果", 2))
        self.cards = QVBoxLayout()
        self.lay.addLayout(self.cards)

        self.lay.addWidget(heading("確認が必要な点", 2))
        self.tabs = QTabWidget()
        self.t_issue = QTextBrowser()
        self.t_issue.setAccessibleName("確認が必要な点・警告")
        self.t_res = QTextBrowser()
        self.t_res.setAccessibleName("再検査で残っていた候補")
        self.tabs.addTab(self.t_issue, "要確認・警告")
        self.tabs.addTab(self.t_res, "再検査で残っていた候補")
        self.tabs.setMinimumHeight(200)
        self.lay.addWidget(self.tabs)

        self.lay.addWidget(heading("記録を残す（任意）", 2))
        row = QHBoxLayout()
        self.chk_orig = QCheckBox("レポートに元の文字列を含める（通常は伏せ字。取り扱い注意）")
        self.btn_report = button("処理結果レポートを保存", icon="report", tip="HTML・CSV・JSON 形式で保存できます")
        self.btn_map = button("置き換え表を暗号化して保存", icon="key", tip="元の文字列と仮名の対応表。パスワード付きで保存します")
        row.addWidget(self.btn_report)
        row.addWidget(self.btn_map)
        row.addWidget(self.chk_orig)
        row.addStretch()
        self.lay.addLayout(row)
        self.lay.addStretch()

        bar = QFrame()
        bar.setProperty("role", "actionbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(32, 12, 32, 12)
        self.btn_back = button("内容を修正してやり直す", kind="ghost", icon="arrow_left", tip="確認画面に戻ります")
        self.btn_open = button("保存先フォルダを開く", icon="folder")
        self.btn_new = button("別のファイルを処理する", kind="primary", icon="refresh")
        bl.addWidget(self.btn_back)
        bl.addStretch()
        bl.addWidget(self.btn_open)
        bl.addWidget(self.btn_new)
        outer.addWidget(bar)

        self.btn_back.clicked.connect(self.back_requested.emit)
        self.btn_new.clicked.connect(self.restart_requested.emit)
        self.btn_open.clicked.connect(lambda: self._open(self.win.job.output_dir))
        self.btn_report.clicked.connect(self._report)
        self.btn_map.clicked.connect(self._mapping)

    def load(self):
        job = self.win.job
        s = job.summary()
        self.s_files.set(s["files"])
        self.s_masked.set(s["masked"])
        self.s_ok.set(s["verified_files"])
        self.s_review.set(s["review_files"])
        self.s_fail.set(s["failed_files"])
        n = s["files"]
        if s["failed_files"]:
            self.title.setText("一部のファイルを保存できませんでした")
        elif s["review_files"]:
            self.title.setText("保存しました（確認が必要なファイルがあります）")
        else:
            self.title.setText("保存が完了しました")
        head = (f"{n} 件中、自動検証完了 {s['verified_files']} 件・要確認 {s['review_files']} 件・処理失敗 {s['failed_files']} 件です。"
                f"保存先：{job.output_dir}")
        u = job.ai_usage_summary()
        if u and u["job"]["calls"]:
            from ..core.usage import DISCLAIMER
            head += (f"\nクラウドAI（今回）：{u['job']['calls']} 回・推定 {u['job_jpy']:,.1f} 円　／　今月の累計（推定）：{u['month_jpy']:,.1f} 円"
                     + (f"（上限 {u['monthly_limit_jpy']:,.0f} 円）" if u["monthly_limit_jpy"] else "") + f"\n{DISCLAIMER}")
        self.headline.setText(head)
        while self.cards.count():
            w = self.cards.takeAt(0).widget()
            if w:
                w.deleteLater()
        order = {Status.FAILED: 0, Status.NEEDS_REVIEW: 1, Status.MASKED: 2, Status.VERIFIED: 3}
        for fj in sorted(job.files, key=lambda f: order.get(f.status, 9)):
            self.cards.addWidget(FileCard(fj, self._open, self._preview))
        from html import escape as e
        icon = {"要確認": "⚠ 要確認", "警告": "⚠ 注意", "情報": "ℹ お知らせ", "エラー": "✖ エラー"}
        rows = []
        for fj in job.files:
            for i in fj.issues:
                if i.level in ("要確認", "警告"):
                    rows.append(f"<li><b>{e(icon.get(i.level, i.level))}</b>　{e(fj.display_name)}：{e(i.message)}</li>")
        info = [f"<li>{e(fj.display_name)}：{e(i.message)}</li>" for fj in job.files for i in fj.issues if i.level == "情報"]
        self.t_issue.setHtml(("<ul>" + "".join(rows) + "</ul>" if rows else "<p>✔ 確認が必要な点はありません。</p>")
                             + (f"<p><b>参考情報</b></p><ul>{''.join(info)}</ul>" if info else ""))
        res = [f"<li>{e(fj.display_name)} ／ {e(x.location.display() if x.location else '')}："
               f"{e(get_category(x.category).name)} {e(preview(x.text))}（{e(x.note)}）</li>"
               for fj in job.files for x in fj.residual]
        self.t_res.setHtml("<ul>" + "".join(res) + "</ul>" if res else "<p>✔ 再検査で残っていた候補はありません。</p>")
        self.tabs.setTabText(0, f"要確認・警告（{len(rows)}）")
        self.tabs.setTabText(1, f"再検査で残っていた候補（{len(res)}）")
        self.btn_open.setEnabled(bool(job.output_dir) and os.path.isdir(job.output_dir))
        self.title.setFocus()

    def _preview(self, fj):
        from .preview_widget import PreviewDialog
        PreviewDialog(self, self.win.job, fj).exec()

    def _open(self, path):
        if not path:
            return
        d = path if os.path.isdir(path) else os.path.dirname(path)
        if os.path.isdir(d):
            QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def _report(self):
        job = self.win.job
        default = os.path.join(job.output_dir or os.path.expanduser("~"), "処理結果レポート.html")
        path, _ = QFileDialog.getSaveFileName(self, "レポートの保存先", default, "HTMLレポート (*.html);;CSV (*.csv);;JSON (*.json)")
        if not path:
            return
        inc = self.chk_orig.isChecked()
        if inc and QMessageBox.warning(self, "確認", "レポートに元の機密情報が含まれます。取り扱いに注意してください。続けますか？",
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        ext = os.path.splitext(path)[1].lower()
        try:
            {".csv": write_csv, ".json": write_json}.get(ext, write_html)(job, path, inc)
        except OSError as ex:
            self.banner.show_message("danger", f"レポートを保存できませんでした（{type(ex).__name__}）。")
            return
        self.banner.show_message("ok", f"レポートを保存しました：{path}", "開く", lambda: self._open(path))

    def _mapping(self):
        if QMessageBox.question(self, "置き換え表の保存", "置き換え表には元の機密情報が含まれます。必要な場合だけ、パスワードで暗号化して保存します。続けますか？") != QMessageBox.Yes:
            return
        pw, ok = QInputDialog.getText(self, "パスワード", "暗号化パスワード（12文字以上）：", QLineEdit.Password)
        if not ok:
            return
        pw2, ok = QInputDialog.getText(self, "パスワード（確認）", "もう一度入力してください：", QLineEdit.Password)
        if not ok or pw != pw2:
            self.banner.show_message("warn", "パスワードが一致しないため保存しませんでした。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "保存先", "置き換え表.secmask", "暗号化置き換え表 (*.secmask)")
        if not path:
            return
        try:
            export_mapping_encrypted(self.win.job, path, pw)
        except ValueError as ex:
            self.banner.show_message("warn", str(ex))
            return
        self.banner.show_message("ok", "暗号化した置き換え表を保存しました。パスワードを忘れると元に戻せません。")
