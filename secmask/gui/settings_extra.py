"""設定画面の追加項目：学習候補・ルールパック（差分承認つき取り込み）・AI連携（ローカルAI / Amazon Bedrock）・表示とアクセシビリティ。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QRadioButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from ..core.categories import get_category
from ..core.rulepack import PackError, diff, read_pack, verify
from .widgets import Banner, Card, button, heading, muted

SIG_ICON = {"署名検証済み": "✔ 署名検証済み", "署名なし": "⚠ 署名なし", "未登録の鍵で署名": "⚠ 未登録の鍵で署名",
            "署名不正": "✖ 署名不正"}


class PackImportDialog(QDialog):
    """取り込み前の差分確認。検出を弱める変更（除外語・ルール無効化）は個別に承認する。"""

    def __init__(self, parent, store, pack: dict):
        super().__init__(parent)
        self.store, self.pack = store, pack
        self.setWindowTitle("ルールパックの取り込み")
        self.resize(900, 680)
        self.check = verify(pack, store.settings.get("trusted_pack_keys", []))
        old = store.packs.installed(pack["pack_id"])
        self.d = diff(old, pack)
        lay = QVBoxLayout(self)
        lay.addWidget(heading(f"{pack.get('name', pack['pack_id'])}　{self.d['old_version'] or '（新規）'} → {self.d['new_version']}", 2))
        ok = self.check.ok
        b = Banner()
        b.close_btn.setVisible(False)
        if not ok:
            b.show_message("danger", f"このパックは取り込めません（内容の検査：{self.check.integrity}／署名：{self.check.signature or '-'}）。")
        elif self.check.trusted:
            b.show_message("ok", "内容の検査：問題なし／署名：信頼する鍵で署名されています。")
        else:
            b.show_message("warn", f"内容の検査：問題なし／署名：{self.check.signature}。作成元を確認できないため、内容をよく確認してください。")
        lay.addWidget(b)
        src = "、".join(f"{s.get('name')}（{s.get('license', '')}）" for s in self.d["sources"]) or "-"
        lay.addWidget(muted(f"取得元：{src}"))
        summary = (f"追加されるルール {len(self.d['rules_added'])} 件・変更 {len(self.d['rules_changed'])} 件・削除 {len(self.d['rules_removed'])} 件／"
                   f"辞書 {len(self.d['dictionaries'])} 種類（" + "、".join(f"{x['name']} {x['total']:,}語（+{x['added']:,} −{x['removed']:,}）" for x in self.d["dictionaries"]) +
                   f"）／姓辞書 +{self.d['surnames_added']:,} 語")
        s = QLabel(summary)
        s.setWordWrap(True)
        lay.addWidget(s)
        tabs = QTabWidget()
        t1 = QTableWidget(0, 3)
        t1.setHorizontalHeaderLabels(["区分", "ルール名", "分類"])
        t1.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        rows = [("追加", r) for r in self.d["rules_added"]] + [("変更", r) for r in self.d["rules_changed"]] + \
               [("削除", r) for r in self.d["rules_removed"]]
        t1.setRowCount(len(rows))
        for i, (k, r) in enumerate(rows):
            for c, v in enumerate([k, r.get("name", r.get("id")), get_category(r.get("category", "CUSTOM")).name]):
                t1.setItem(i, c, QTableWidgetItem(v))
        t1.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tabs.addTab(t1, f"ルール（{len(rows)}）")
        dic = QTextBrowser()
        dic.setHtml("".join(f"<p><b>{x['name']}</b>（{get_category(x['category']).name}）全 {x['total']:,} 語<br>"
                            f"追加例：{'、'.join(x['added_sample'][:20]) or '-'}<br>削除例：{'、'.join(x['removed_sample'][:20]) or '-'}</p>"
                            for x in self.d["dictionaries"]) or "<p>辞書の変更はありません。</p>")
        tabs.addTab(dic, "辞書")
        weak = QWidget()
        wl = QVBoxLayout(weak)
        wl.addWidget(muted("次の変更は検出を弱めます（マスキングされなくなる情報が増えます）。必要なものだけチェックしてください。既定ではすべて取り込みません。"))
        self.weak_list = QListWidget()
        self.weak_list.setAccessibleName("検出を弱める変更")
        for e in self.d["exclusions"]:
            it = QListWidgetItem(f"除外語を追加：{e}")
            it.setData(Qt.UserRole, ("excl", e))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.weak_list.addItem(it)
        for rid in self.d["disable_rules"]:
            it = QListWidgetItem(f"ルールを無効化：{rid}")
            it.setData(Qt.UserRole, ("dis", rid))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.weak_list.addItem(it)
        wl.addWidget(self.weak_list)
        tabs.addTab(weak, f"⚠ 検出を弱める変更（{self.weak_list.count()}）")
        rej = QTextBrowser()
        rej.setHtml("".join(f"<li>{rid}：{why}</li>" for rid, why in self.check.rejected_rules) or "<p>なし</p>")
        tabs.addTab(rej, f"取り込まないルール（{len(self.check.rejected_rules)}）")
        lay.addWidget(tabs, 1)
        self.chk_unsigned = QCheckBox("署名で作成元を確認できないことを理解したうえで取り込む")
        self.chk_unsigned.setVisible(ok and not self.check.trusted)
        lay.addWidget(self.chk_unsigned)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok_btn = bb.button(QDialogButtonBox.Ok)
        self.ok_btn.setText("取り込む")
        bb.button(QDialogButtonBox.Cancel).setText("キャンセル")
        self.ok_btn.setEnabled(ok and self.check.trusted)
        self.chk_unsigned.toggled.connect(lambda on: self.ok_btn.setEnabled(ok and (self.check.trusted or on)))
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def approved(self) -> tuple[list[str], list[str]]:
        ex, dis = [], []
        for i in range(self.weak_list.count()):
            it = self.weak_list.item(i)
            if it.checkState() == Qt.Checked:
                k, v = it.data(Qt.UserRole)
                (ex if k == "excl" else dis).append(v)
        return ex, dis


class SettingsExtraMixin:
    # ------------------------------------------------------------ 学習候補
    def _build_feedback_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(muted("確認画面で手動追加したもの・対象外にしたものが「候補」として溜まります。"
                          "承認すると、その用途の辞書（必ずマスキング）または除外辞書（対象外）に登録され、次回から自動で反映されます。"
                          "パスワード等の認証情報は除外候補になりません。"))
        self.t_fb = QTableWidget(0, 5)
        self.t_fb.setHorizontalHeaderLabels(["候補の種類", "文字列", "分類", "用途", "回数・最終日時"])
        self.t_fb.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.t_fb.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t_fb.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.t_fb.verticalHeader().setVisible(False)
        self.t_fb.setAccessibleName("学習候補の一覧")
        v.addWidget(self.t_fb)
        row = QHBoxLayout()
        b_ok = button("選んだ候補を承認する")
        b_ng = button("選んだ候補を却下する", kind="danger")
        b_all = button("すべて選ぶ")
        for b in (b_all, b_ok, b_ng):
            row.addWidget(b)
        row.addStretch()
        v.addLayout(row)
        b_all.clicked.connect(self.t_fb.selectAll)
        b_ok.clicked.connect(lambda: self._fb_act(True))
        b_ng.clicked.connect(lambda: self._fb_act(False))
        self.tabs.addTab(w, "学習候補（手動対応の反映）")

    def _fill_feedback(self):
        fb = self.store.settings.get("feedback", [])
        self.t_fb.setRowCount(len(fb))
        for i, c in enumerate(fb):
            kind = "辞書に追加（必ずマスキング）" if c["kind"] == "dictionary" else "除外辞書に追加（対象外）"
            vals = [kind, c["text"], get_category(c.get("category", "CUSTOM")).name,
                    self.store.profile(c.get("profile", "external")).name, f"{c.get('count', 1)} 回・{c.get('last', '')}"]
            for col, val in enumerate(vals):
                self.t_fb.setItem(i, col, QTableWidgetItem(val))
        idx = [self.tabs.nav.item(i).text() for i in range(self.tabs.nav.count())].index("学習候補（手動対応の反映）")
        self.tabs.nav.item(idx).setText("学習候補（手動対応の反映）")
        self.tabs.nav.item(idx).setToolTip(f"承認待ち {len(fb)} 件")

    def _fb_act(self, approve: bool):
        rows = sorted({i.row() for i in self.t_fb.selectedIndexes()})
        if not rows:
            self.banner.show_message("info", "一覧で候補を選んでから押してください。")
            return
        from .app import record_learning
        fb = self.store.settings.get("feedback", [])
        picked = [fb[i] for i in rows if 0 <= i < len(fb)]
        record_learning(self.store, "approved" if approve else "rejected", picked)  # v1.5.0: ダッシュボード用の件数
        if approve:
            n = self.store.approve_feedback(rows)
            self.banner.show_message("ok", f"{n} 件を辞書に反映しました。「保存する」で確定します。")
        else:
            self.store.reject_feedback(rows)
            self.banner.show_message("info", f"{len(rows)} 件の候補を却下しました。")
        self._fill_feedback()
        self._fill_dict()
        self._fill_excl()
        self.mark_dirty()

    # ------------------------------------------------------------ ルールパック
    def _build_pack_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(muted("インターネットに接続できるPCで作成したルールパック（公開データのシークレット形式・人名・法人名、組織の顧客名簿など）を取り込みます。"
                          "取り込む前に差分を確認でき、問題があれば前の版に戻せます。手動で設定した辞書・除外語は上書きされません。"))
        self.t_pack = QTableWidget(0, 6)
        self.t_pack.setHorizontalHeaderLabels(["使う", "名前", "版", "署名", "ルール・辞書", "取り込み日時"])
        self.t_pack.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.t_pack.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t_pack.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.t_pack.verticalHeader().setVisible(False)
        self.t_pack.setAccessibleName("取り込み済みのルールパック")
        v.addWidget(self.t_pack)
        row = QHBoxLayout()
        b_imp = button("ルールパックを取り込む…", kind="")
        b_inbox = button("受信フォルダを確認")
        b_back = button("前の版に戻す")
        b_del = button("削除", kind="danger")
        for b in (b_imp, b_inbox, b_back, b_del):
            row.addWidget(b)
        row.addStretch()
        v.addLayout(row)
        form = QFormLayout()
        ib = QHBoxLayout()
        self.e_inbox = QLineEdit(self.store.settings.get("pack_inbox", ""))
        self.e_inbox.setAccessibleName("受信フォルダ")
        self.e_inbox.setPlaceholderText("例: \\\\fileserver\\secmask\\rulepacks（新しいパックを起動時にお知らせ）")
        b_ib = button("参照…")
        ib.addWidget(self.e_inbox)
        ib.addWidget(b_ib)
        form.addRow("受信フォルダ：", ib)
        self.e_keys = QPlainTextEdit("\n".join(self.store.settings.get("trusted_pack_keys", [])))
        self.e_keys.setMaximumHeight(70)
        self.e_keys.setAccessibleName("信頼する署名鍵")
        self.e_keys.setPlaceholderText("作成ツールの keygen で表示された公開鍵（1行に1つ）")
        form.addRow("信頼する署名鍵：", self.e_keys)
        v.addLayout(form)
        self.tabs.addTab(w, "ルールパック（自動更新）")
        b_imp.clicked.connect(self._pack_import_file)
        b_inbox.clicked.connect(self.check_inbox)
        b_back.clicked.connect(self._pack_rollback)
        b_del.clicked.connect(self._pack_delete)
        b_ib.clicked.connect(self._pick_inbox)
        self.t_pack.itemChanged.connect(self._pack_toggled)
        self.e_inbox.textChanged.connect(self.mark_dirty)
        self.e_keys.textChanged.connect(self.mark_dirty)

    def _fill_packs(self):
        reg = self.store.settings.get("packs", {})
        self.t_pack.blockSignals(True)
        self.t_pack.setRowCount(len(reg))
        for i, (pid, info) in enumerate(reg.items()):
            pk = self.store.packs.installed(pid) or {}
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if info.get("enabled", True) else Qt.Unchecked)
            chk.setData(Qt.UserRole, pid)
            self.t_pack.setItem(i, 0, chk)
            dict_words = sum(len(d.get("entries", [])) for d in pk.get("dictionaries", []))
            vals = [info.get("name", pid), f"{info.get('active')}（保持 {len(info.get('history', []))} 版）",
                    SIG_ICON.get(info.get("signature", ""), info.get("signature", "")),
                    f"ルール {len(pk.get('rules', []))}・辞書 {dict_words:,}語・姓 {len(pk.get('surnames', [])):,}",
                    info.get("installed_at", "")]
            for c, val in enumerate(vals, start=1):
                self.t_pack.setItem(i, c, QTableWidgetItem(val))
        self.t_pack.blockSignals(False)

    def _pack_toggled(self, item):
        if item.column() == 0:
            self.store.packs.set_enabled(item.data(Qt.UserRole), item.checkState() == Qt.Checked)
            self.mark_dirty()

    def _current_pack(self):
        r = self.t_pack.currentRow()
        return self.t_pack.item(r, 0).data(Qt.UserRole) if r >= 0 and self.t_pack.item(r, 0) else None

    def import_pack_path(self, path: str) -> bool:
        try:
            pack = read_pack(path)
        except (PackError, OSError) as e:
            self.banner.show_message("danger", f"ルールパックを読み込めません：{e}")
            return False
        self.store.settings["trusted_pack_keys"] = [k.strip() for k in self.e_keys.toPlainText().splitlines() if k.strip()]
        dlg = PackImportDialog(self, self.store, pack)
        if dlg.exec() != QDialog.Accepted:
            return False
        ex, dis = dlg.approved()
        try:
            self.store.packs.install(pack, dlg.check, ex, dis)
            self.store.save()
        except (PackError, OSError) as e:
            self.banner.show_message("danger", f"取り込めませんでした：{e}")
            return False
        self._fill_packs()
        self._fill_rules()
        self.banner.show_message("ok", f"「{pack.get('name', pack['pack_id'])}」v{pack.get('pack_version')} を取り込みました。次の検出から使われます。")
        return True

    def _pack_import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "ルールパックを選ぶ", self.e_inbox.text(), "ルールパック (*.smpack *.smpack.gz)")
        if path:
            self.import_pack_path(path)

    def check_inbox(self):
        self.store.settings["pack_inbox"] = self.e_inbox.text().strip()
        new = self.store.packs.inbox_new()
        if not new:
            self.banner.show_message("info", "受信フォルダに新しいルールパックはありません。")
            return
        for path, pk in new:
            self.import_pack_path(path)

    def _pack_rollback(self):
        pid = self._current_pack()
        if not pid:
            self.banner.show_message("info", "一覧でルールパックを選んでください。")
            return
        try:
            ver = self.store.packs.rollback(pid)
            self.store.save()
        except PackError as e:
            self.banner.show_message("info", str(e))
            return
        self._fill_packs()
        self._fill_rules()
        self.banner.show_message("ok", f"版 {ver} に戻しました（検出を弱める変更は再承認が必要なため解除しています）。")

    def _pack_delete(self):
        pid = self._current_pack()
        if pid and QMessageBox.question(self, "確認", "このルールパックを削除しますか？") == QMessageBox.Yes:
            self.store.packs.remove(pid)
            self.store.save()
            self._fill_packs()
            self._fill_rules()

    def _pick_inbox(self):
        d = QFileDialog.getExistingDirectory(self, "受信フォルダ", self.e_inbox.text())
        if d:
            self.e_inbox.setText(d)

    # ------------------------------------------------------------ AI連携設定（ローカルAI / Amazon Bedrock）
    AI_TAB = "AI連携設定"
    MODES = [("off", "AI無効（ルール・辞書のみ）"), ("local", "ローカルAI（Ollama / llama.cpp）"),
             ("aws_standard", "AWS標準（一次検出モデル：Amazon Nova 等）"),
             ("aws_precise", "AWS高精度（一次検出＋条件付きで追加検査：Nova＋Claude）"),
             ("aws_claude", "AWS 追加検査モデルのみ（Claude 単体）")]

    def _build_ai_tab(self):
        from PySide6.QtWidgets import QDoubleSpinBox, QFrame, QScrollArea, QSizePolicy
        from ..core.categories import CATEGORIES
        from ..core.detectors.llm import ai_mode
        from ..core.usage import DEFAULT_BUDGET, DEFAULT_PRICING, DISCLAIMER
        cfg = self.store.settings.get("llm", {})
        bcfg = cfg.get("bedrock", {})
        budget = {**DEFAULT_BUDGET, **(cfg.get("budget") or {})}
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(muted("AI（大規模言語モデル）が、ルールでは見つけにくい情報（敬称のない氏名、法人格のない社名、コードネーム、未公表の計画など）を指摘し、"
                          "ファイルのリスクを評価します。AIの指摘はすべて「要確認」として表示され、ルールによる検出結果を削除することはありません。"
                          "リスクは引き上げにだけ使われます（AIがリスクを下げることはありません）。"))
        # ---- 利用モード
        v.addWidget(heading("利用モード", 3))
        mrow = QHBoxLayout()
        self.ai_mode_cmb = QComboBox()
        self.ai_mode_cmb.setAccessibleName("AI検出の利用モード")
        for key, label in self.MODES:
            self.ai_mode_cmb.addItem(label, key)
        self.ai_mode_cmb.setCurrentIndex(max(0, self.ai_mode_cmb.findData(ai_mode(self.store.settings))))
        mrow.addWidget(self.ai_mode_cmb)
        mrow.addStretch()
        v.addLayout(mrow)
        self.ai_on = QCheckBox()  # 旧版互換（利用モードから自動で設定）
        self.ai_on.setVisible(False)
        self.ai_mode_note = muted("", small=True)
        v.addWidget(self.ai_mode_note)

        # ---- ローカルAI
        self.box_local = QWidget()
        lv = QVBoxLayout(self.box_local)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(heading("ローカルAI（このPCの中だけで動作・通信なし）", 3))
        easy = Card(shadow=False, margins=16, spacing=8)
        easy.lay.addWidget(muted("Ollama（無料のローカルAI実行ソフト）のインストールからモデルの取得、設定までを画面の案内に沿って進められます。"))
        b_easy = button("かんたんセットアップを開く", kind="primary", icon="sparkle")
        r_easy = QHBoxLayout()
        r_easy.addWidget(b_easy)
        r_easy.addStretch()
        easy.lay.addLayout(r_easy)
        easy.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        lv.addWidget(easy)
        b_easy.clicked.connect(self._open_ollama_setup)
        grp = QButtonGroup(w)
        self.ai_llama = QRadioButton("アプリ内で実行（llama.cpp・通信なし）")
        self.ai_ollama = QRadioButton("このPCの Ollama を使う（127.0.0.1 のみ）")
        grp.addButton(self.ai_llama)
        grp.addButton(self.ai_ollama)
        import importlib.util
        self._has_llama = importlib.util.find_spec("llama_cpp") is not None
        if not self._has_llama:
            self.ai_llama.setText("アプリ内で実行（llama.cpp）— この版には含まれていません。Ollama をお使いください")
            self.ai_llama.setEnabled(False)
        use_ollama = cfg.get("backend") == "ollama" or not self._has_llama
        (self.ai_ollama if use_ollama else self.ai_llama).setChecked(True)
        lv.addWidget(self.ai_llama)
        f1 = QHBoxLayout()
        self.ai_model = QLineEdit(cfg.get("model_path", ""))
        self.ai_model.setPlaceholderText("モデルファイル（.gguf）")
        self.ai_model.setAccessibleName("モデルファイル")
        b_m = button("参照…")
        self.ai_model.setEnabled(self._has_llama)
        b_m.setEnabled(self._has_llama)
        f1.addSpacing(28)
        f1.addWidget(self.ai_model)
        f1.addWidget(b_m)
        lv.addLayout(f1)
        lv.addWidget(self.ai_ollama)
        f2 = QHBoxLayout()
        self.ai_url = QLineEdit(cfg.get("ollama_url", "http://127.0.0.1:11434"))
        self.ai_url.setAccessibleName("Ollama の接続先")
        self.ai_omodel = QLineEdit(cfg.get("ollama_model", ""))
        self.ai_omodel.setPlaceholderText("モデル名（例: qwen3:4b）")
        self.ai_omodel.setAccessibleName("Ollama のモデル名")
        f2.addSpacing(28)
        f2.addWidget(self.ai_url)
        f2.addWidget(self.ai_omodel)
        lv.addLayout(f2)
        row = QHBoxLayout()
        self.b_ai_test = button("ローカルAIの接続テスト")
        row.addWidget(self.b_ai_test)
        self.ai_result = QLabel("")
        self.ai_result.setWordWrap(True)
        row.addWidget(self.ai_result, 1)
        lv.addLayout(row)
        v.addWidget(self.box_local)

        # ---- Amazon Bedrock
        self.box_aws = QWidget()
        av = QVBoxLayout(self.box_aws)
        av.setContentsMargins(0, 0, 0, 0)
        av.addWidget(heading("Amazon Bedrock（AWS）", 3))
        av.addWidget(muted("認証には AWS の標準の仕組み（AWS CLI のプロファイル・SSO・環境変数・IAM ロール）を使います。"
                           "アクセスキーをこのアプリに入力・保存することはありません。設定手順と IAM ポリシー例は docs/15 を参照してください。", small=True))
        self.aws_allow = QCheckBox("文書から取り出した文字列を AWS（Amazon Bedrock）へ送信することを許可する")
        self.aws_allow.setChecked(bool(bcfg.get("allow_external_send")))
        self.aws_allow.setAccessibleName("AWSへの送信を許可")
        av.addWidget(self.aws_allow)
        av.addWidget(muted("許可していても、検出のたびに送信内容（文字数・推定料金・送信する文字列）を確認する画面が表示され、"
                           "そこで「送信して確認する」を押した場合だけ送信されます。", small=True))
        fa = QFormLayout()
        self.aws_profile = QLineEdit(bcfg.get("profile", ""))
        self.aws_profile.setPlaceholderText("空欄なら既定（環境変数・default プロファイル・IAM ロール）")
        self.aws_profile.setAccessibleName("AWS プロファイル名")
        self.aws_region = QComboBox()
        self.aws_region.setEditable(True)
        self.aws_region.setAccessibleName("AWS リージョン")
        for r in ("ap-northeast-1", "ap-northeast-3", "us-east-1", "us-west-2", "eu-central-1"):
            self.aws_region.addItem(r)
        self.aws_region.setCurrentText(bcfg.get("region", "ap-northeast-1"))
        self.aws_primary = QComboBox()
        self.aws_primary.setEditable(True)
        self.aws_primary.setAccessibleName("一次検出モデルのID")
        for m in ("jp.amazon.nova-2-lite-v1:0", "global.amazon.nova-2-lite-v1:0", "amazon.nova-lite-v1:0",
                  "apac.amazon.nova-lite-v1:0"):
            self.aws_primary.addItem(m)
        self.aws_primary.setCurrentText(bcfg.get("primary_model", "jp.amazon.nova-2-lite-v1:0"))
        self.aws_secondary = QComboBox()
        self.aws_secondary.setEditable(True)
        self.aws_secondary.setAccessibleName("追加検査モデルのID")
        for m in ("jp.anthropic.claude-sonnet-4-6", "global.anthropic.claude-sonnet-4-6",
                  "jp.anthropic.claude-haiku-4-5-20251001-v1:0"):
            self.aws_secondary.addItem(m)
        self.aws_secondary.setCurrentText(bcfg.get("secondary_model", "jp.anthropic.claude-sonnet-4-6"))
        fa.addRow("AWS プロファイル：", self.aws_profile)
        fa.addRow("リージョン：", self.aws_region)
        fa.addRow("一次検出モデル：", self.aws_primary)
        fa.addRow("追加検査モデル：", self.aws_secondary)
        self.aws_redact = QComboBox()
        self.aws_redact.setAccessibleName("送信前の伏せ字化")
        for label, key in (("ルールで検出した認証情報を伏せて送る（推奨）", "credentials"),
                           ("ルールで検出した情報をすべて伏せて送る（AIの判断材料は減ります）", "detected"),
                           ("伏せずに送る", "none")):
            self.aws_redact.addItem(label, key)
        self.aws_redact.setCurrentIndex(max(0, self.aws_redact.findData(bcfg.get("redact_before_send", "credentials"))))
        fa.addRow("送信前の伏せ字：", self.aws_redact)
        self.aws_markers = QLineEdit("、".join(bcfg.get("blocked_markers") or []))
        self.aws_markers.setAccessibleName("AWS送信禁止の表示")
        self.aws_markers.setPlaceholderText("この語を含む文書は送信しない（「、」区切り）")
        fa.addRow("送信禁止の表示：", self.aws_markers)
        self.aws_local_blocked = QCheckBox("送信禁止の文書は、ローカルAI（設定済みの場合）で確認する")
        self.aws_local_blocked.setChecked(bool(bcfg.get("local_for_blocked", True)))
        fa.addRow("", self.aws_local_blocked)
        av.addLayout(fa)
        trow = QHBoxLayout()
        self.b_aws_test = button("AWS の接続テスト")
        trow.addWidget(self.b_aws_test)
        self.aws_result = QLabel("")
        self.aws_result.setWordWrap(True)
        trow.addWidget(self.aws_result, 1)
        av.addLayout(trow)
        av.addWidget(muted("接続テストでは機密情報を含まない短い文を1回だけ送信します（ごく少額の料金が発生します）。", small=True))

        # ---- 解析設定
        av.addWidget(heading("解析設定", 3))
        self.aws_deep = QCheckBox("詳細検査：すべての区間を追加検査モデルでも検査する（料金が増えます）")
        self.aws_deep.setChecked(bool(bcfg.get("deep_scan")))
        av.addWidget(self.aws_deep)
        av.addWidget(muted("AWS高精度モードでは、次のいずれかに当てはまる区間を追加検査します（一次検出の確信度が高いことだけを理由に省略はしません）：", small=True))
        self.aws_esc_risk = QCheckBox("高リスクの情報（個人情報・認証情報等）を含む")
        self.aws_esc_risk.setChecked(bool(bcfg.get("escalate_high_risk", True)))
        er = QHBoxLayout()
        self.aws_esc_amb = QCheckBox("一次検出に確信度が低い（曖昧な）候補がある　しきい値：")
        self.aws_esc_amb.setChecked(bool(bcfg.get("escalate_ambiguous", True)))
        self.aws_amb_th = QDoubleSpinBox()
        self.aws_amb_th.setRange(0.1, 1.0)
        self.aws_amb_th.setSingleStep(0.05)
        self.aws_amb_th.setValue(float(bcfg.get("ambiguous_below", 0.7)))
        self.aws_amb_th.setAccessibleName("曖昧とみなす確信度のしきい値")
        er.addWidget(self.aws_esc_amb)
        er.addWidget(self.aws_amb_th)
        er.addStretch()
        av.addWidget(self.aws_esc_risk)
        av.addLayout(er)
        fk = QFormLayout()
        self.aws_kw = QLineEdit("、".join(bcfg.get("escalate_keywords") or []))
        self.aws_kw.setPlaceholderText("例：極秘、M&A、買収（「、」区切り）")
        self.aws_kw.setAccessibleName("追加検査する語")
        fk.addRow("この語を含む区間：", self.aws_kw)
        self.aws_sample = QSpinBox()
        self.aws_sample.setRange(0, 100)
        self.aws_sample.setSuffix(" %")
        self.aws_sample.setValue(int(round(float(bcfg.get("sample_rate", 0.1)) * 100)))
        self.aws_sample.setAccessibleName("見落とし評価の抽出検査の割合")
        fk.addRow("見落とし評価の抽出検査：", self.aws_sample)
        av.addLayout(fk)
        av.addWidget(muted("抽出検査：指定した割合の文書を、条件に関係なく追加検査モデルでも独立に検査し、一次検出の見落としを評価します。", small=True))
        av.addWidget(QLabel("AIに探させる分類（何も選ばなければすべて）："))
        self.aws_cats = QListWidget()
        self.aws_cats.setAccessibleName("AIに探させる分類")
        self.aws_cats.setMaximumHeight(140)
        sel = set(bcfg.get("categories") or [])
        for cid, c in CATEGORIES.items():
            it = QListWidgetItem(f"{c.name}（{c.group}）")
            it.setData(Qt.UserRole, cid)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if cid in sel else Qt.Unchecked)
            self.aws_cats.addItem(it)
        av.addWidget(self.aws_cats)

        # ---- コスト設定
        av.addWidget(heading("コスト設定（推定料金）", 3))
        self.cost_now = QLabel("")
        self.cost_now.setWordWrap(True)
        av.addWidget(self.cost_now)
        fc = QFormLayout()

        def yen(val, mx=1_000_000, step=100):
            sb = QDoubleSpinBox()
            sb.setRange(0, mx)
            sb.setDecimals(0)
            sb.setSingleStep(step)
            sb.setSuffix(" 円")
            sb.setValue(float(val))
            return sb
        self.bud_month = yen(budget["monthly_jpy"])
        self.bud_month.setAccessibleName("月間の予算上限")
        self.bud_job = yen(budget["per_job_jpy"])
        self.bud_job.setAccessibleName("1回の検出あたりの上限")
        self.bud_file = yen(budget["per_file_jpy"], step=10)
        self.bud_file.setAccessibleName("1ファイルあたりの上限")
        self.bud_fx = QDoubleSpinBox()
        self.bud_fx.setRange(1, 1000)
        self.bud_fx.setDecimals(2)
        self.bud_fx.setSuffix(" 円/ドル")
        self.bud_fx.setValue(float(budget["usd_jpy"]))
        self.bud_fx.setAccessibleName("為替レート")
        self.bud_on_limit = QComboBox()
        self.bud_on_limit.setAccessibleName("上限到達時の動作")
        self.bud_on_limit.addItem("AIの呼び出しを止め、ルールの結果で続行する（未確認のファイルは「AI検査未完了」）", "stop_ai")
        self.bud_on_limit.addItem("検出そのものを中止する", "cancel")
        self.bud_on_limit.setCurrentIndex(max(0, self.bud_on_limit.findData(budget.get("on_limit", "stop_ai"))))
        fc.addRow("月間の予算上限：", self.bud_month)
        fc.addRow("1回の検出あたりの上限：", self.bud_job)
        fc.addRow("1ファイルあたりの上限：", self.bud_file)
        fc.addRow("為替レート：", self.bud_fx)
        fc.addRow("上限に達したとき：", self.bud_on_limit)
        av.addLayout(fc)
        av.addWidget(muted("単価（USD / 100万トークン）。料金は改定されるため、AWS の料金ページで確認して更新してください：", small=True))
        prices = {**DEFAULT_PRICING, **(cfg.get("pricing") or {})}
        self.t_price = QTableWidget(len(prices), 3)
        self.t_price.setHorizontalHeaderLabels(["モデルID", "入力", "出力"])
        self.t_price.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.t_price.verticalHeader().setVisible(False)
        self.t_price.setAccessibleName("モデルごとの単価")
        self.t_price.setMaximumHeight(200)
        for i, (mid, p) in enumerate(prices.items()):
            self.t_price.setItem(i, 0, QTableWidgetItem(mid))
            self.t_price.setItem(i, 1, QTableWidgetItem(str(p.get("input", ""))))
            self.t_price.setItem(i, 2, QTableWidgetItem(str(p.get("output", ""))))
        av.addWidget(self.t_price)
        prow = QHBoxLayout()
        b_padd = button("行を追加")
        prow.addWidget(b_padd)
        prow.addStretch()
        av.addLayout(prow)
        av.addWidget(muted(DISCLAIMER + " 単価が未登録のモデルは、安全のため高めの単価で見積もります。", small=True))
        v.addWidget(self.box_aws)

        # ---- 共通
        v.addWidget(heading("共通", 3))
        self.ai_detect = QCheckBox("見落としの指摘（候補の追加）")
        self.ai_detect.setChecked(cfg.get("detect", True))
        self.ai_assess = QCheckBox("ファイルのリスク評価")
        self.ai_assess.setChecked(cfg.get("assess", True))
        v.addWidget(self.ai_detect)
        v.addWidget(self.ai_assess)
        rb = QHBoxLayout()
        rb.addWidget(QLabel("1ファイルあたりのAI確認の上限時間："))
        self.ai_budget = QComboBox()
        self.ai_budget.setAccessibleName("1ファイルあたりのAI確認の上限時間")
        for label, sec in (("1分", 60), ("3分", 180), ("5分（標準）", 300), ("10分", 600), ("30分", 1800)):
            self.ai_budget.addItem(label, sec)
        self.ai_budget.setCurrentIndex(max(0, self.ai_budget.findData(int(cfg.get("max_seconds_per_file", 300)))))
        rb.addWidget(self.ai_budget)
        rb.addStretch()
        v.addLayout(rb)
        v.addWidget(muted("上限時間・推定料金の上限に達した場合や、AIの応答を解析できなかった場合、そのファイルは「AI検査未完了（要確認）」と表示されます"
                          "（ルールによる検出結果はそのまま有効です）。", small=True))
        v.addStretch()
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setWidget(w)
        self.tabs.addTab(sc, self.AI_TAB)
        b_m.clicked.connect(self._pick_model)
        self.b_ai_test.clicked.connect(self._ai_test)
        self.b_aws_test.clicked.connect(self._aws_test)
        b_padd.clicked.connect(lambda: self.t_price.insertRow(self.t_price.rowCount()))
        self.ai_mode_cmb.currentIndexChanged.connect(self._ai_mode_changed)
        self.aws_allow.toggled.connect(self._aws_allow_toggled)
        for x in (self.ai_llama, self.ai_ollama, self.ai_detect, self.ai_assess, self.aws_allow, self.aws_local_blocked,
                  self.aws_deep, self.aws_esc_risk, self.aws_esc_amb):
            x.toggled.connect(self.mark_dirty)
        for x in (self.ai_budget, self.aws_redact, self.bud_on_limit, self.aws_region, self.aws_primary, self.aws_secondary):
            x.currentIndexChanged.connect(self.mark_dirty)
        for x in (self.aws_region, self.aws_primary, self.aws_secondary):
            x.editTextChanged.connect(self.mark_dirty)
        for x in (self.ai_model, self.ai_url, self.ai_omodel, self.aws_profile, self.aws_markers, self.aws_kw):
            x.textChanged.connect(self.mark_dirty)
        for x in (self.bud_month, self.bud_job, self.bud_file, self.bud_fx, self.aws_amb_th, self.aws_sample):
            x.valueChanged.connect(self.mark_dirty)
        self.aws_cats.itemChanged.connect(self.mark_dirty)
        self.t_price.itemChanged.connect(self.mark_dirty)
        self._ai_mode_visibility()
        self._refresh_cost()

    def _ai_mode_changed(self, *_):
        self._ai_mode_visibility()
        self.mark_dirty()

    def _ai_mode_visibility(self):
        mode = self.ai_mode_cmb.currentData()
        self.box_local.setVisible(mode in ("local", "aws_standard", "aws_precise", "aws_claude"))
        self.box_aws.setVisible(mode in ("aws_standard", "aws_precise", "aws_claude"))
        notes = {"off": "AIは使いません。ルール・辞書・正規表現だけで検出します。",
                 "local": "このPCの中だけで動くAIを使います。外部への通信はありません。",
                 "aws_standard": "Amazon Nova 等の低コストなモデルで一次検出します。",
                 "aws_precise": "一次検出に加え、条件に当てはまる区間を Claude 等で追加検査します。",
                 "aws_claude": "Claude 等の追加検査モデルだけで検出します（料金は高めです）。"}
        extra = "" if mode in ("off", "local") else "　送信禁止の文書のため、ローカルAIの設定も表示しています。"
        self.ai_mode_note.setText(notes.get(mode, "") + extra)

    def _aws_allow_toggled(self, on: bool):
        if on and QMessageBox.question(
                self, "AWS への送信の許可",
                "文書から取り出した文字列が Amazon Bedrock（AWS）へ送信されるようになります。\n"
                "組織の規程で外部AIの利用が認められている資料だけに使ってください。\n\n"
                "（実際の送信は、検出のたびに送信内容を確認してから行われます）\n\n許可しますか？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            self.aws_allow.blockSignals(True)
            self.aws_allow.setChecked(False)
            self.aws_allow.blockSignals(False)

    def _refresh_cost(self):
        from ..core.usage import load_month_summary
        try:
            s = load_month_summary(self.store.settings, self.store.dir)
        except Exception:
            s = None
        if not s:
            self.cost_now.setText("")
            return
        m = s["month"]
        lim = s["monthly_limit_jpy"]
        self.cost_now.setText(f"今月（{s['month_key']}）の累計（推定）：{s['month_jpy']:,.1f} 円"
                              + (f"／上限 {lim:,.0f} 円" if lim else "") +
                              f"　呼び出し {m['calls']:,} 回・入力 {m['input_tokens']:,}・出力 {m['output_tokens']:,} トークン"
                              f"・エラー {m['errors']} 回・再試行 {m['retries']} 回")

    def _collect_ai(self):
        cfg = self.store.settings.setdefault("llm", {})
        mode = self.ai_mode_cmb.currentData()
        cfg.update({"enabled": mode != "off", "mode": mode if mode != "off" else cfg.get("mode", "local"),
                    "backend": "ollama" if self.ai_ollama.isChecked() else "llama_cpp",
                    "model_path": self.ai_model.text().strip(), "ollama_url": self.ai_url.text().strip(),
                    "ollama_model": self.ai_omodel.text().strip(), "detect": self.ai_detect.isChecked(),
                    "assess": self.ai_assess.isChecked(),
                    "max_seconds_per_file": int(self.ai_budget.currentData() or 300)})
        if mode == "off":
            cfg["mode"] = "local"  # 再度有効にしたときの既定（AI無効は enabled=False で表す）
        split = lambda s: [x.strip() for x in s.replace(",", "、").split("、") if x.strip()]
        b = cfg.setdefault("bedrock", {})
        b.update({"allow_external_send": self.aws_allow.isChecked(), "profile": self.aws_profile.text().strip(),
                  "region": self.aws_region.currentText().strip(), "primary_model": self.aws_primary.currentText().strip(),
                  "secondary_model": self.aws_secondary.currentText().strip(),
                  "redact_before_send": self.aws_redact.currentData(), "blocked_markers": split(self.aws_markers.text()),
                  "local_for_blocked": self.aws_local_blocked.isChecked(), "deep_scan": self.aws_deep.isChecked(),
                  "escalate_high_risk": self.aws_esc_risk.isChecked(), "escalate_ambiguous": self.aws_esc_amb.isChecked(),
                  "ambiguous_below": round(self.aws_amb_th.value(), 2), "escalate_keywords": split(self.aws_kw.text()),
                  "sample_rate": self.aws_sample.value() / 100.0,
                  "categories": [self.aws_cats.item(i).data(Qt.UserRole) for i in range(self.aws_cats.count())
                                 if self.aws_cats.item(i).checkState() == Qt.Checked]})
        cfg["budget"] = {"usd_jpy": self.bud_fx.value(), "per_file_jpy": self.bud_file.value(),
                         "per_job_jpy": self.bud_job.value(), "monthly_jpy": self.bud_month.value(),
                         "on_limit": self.bud_on_limit.currentData()}
        prices = {}
        for r in range(self.t_price.rowCount()):
            cells = [self.t_price.item(r, c).text().strip() if self.t_price.item(r, c) else "" for c in range(3)]
            try:
                if cells[0]:
                    prices[cells[0]] = {"input": float(cells[1]), "output": float(cells[2])}
            except ValueError:
                continue  # 数値でない行は保存しない（既定値または安全側の単価で見積もる）
        cfg["pricing"] = prices
        self.store.settings["pack_inbox"] = self.e_inbox.text().strip()
        self.store.settings["trusted_pack_keys"] = [k.strip() for k in self.e_keys.toPlainText().splitlines() if k.strip()]

    def _open_ollama_setup(self):
        from .ollama_dialog import OllamaSetupDialog
        self._collect_ai()
        OllamaSetupDialog(self, self.store).exec()
        cfg = self.store.settings.get("llm", {})
        blockers = [self.ai_mode_cmb, self.ai_ollama, self.ai_llama, self.ai_url, self.ai_omodel]
        for b in blockers:
            b.blockSignals(True)
        if cfg.get("enabled") and self.ai_mode_cmb.currentData() == "off":
            self.ai_mode_cmb.setCurrentIndex(self.ai_mode_cmb.findData("local"))
        (self.ai_ollama if cfg.get("backend") == "ollama" or not self._has_llama else self.ai_llama).setChecked(True)
        self.ai_url.setText(cfg.get("ollama_url", "http://127.0.0.1:11434"))
        self.ai_omodel.setText(cfg.get("ollama_model", ""))
        for b in blockers:
            b.blockSignals(False)
        self._ai_mode_visibility()

    def _pick_model(self):
        path, _ = QFileDialog.getOpenFileName(self, "モデルファイル", "", "GGUF モデル (*.gguf)")
        if path:
            self.ai_model.setText(path)

    def _ai_test(self):
        """ローカルAIの接続テスト（別スレッドで実行し、画面を固まらせない）。"""
        from ..core.detectors import llm
        from .workers import run_in_background
        self._collect_ai()
        settings = {"llm": dict(self.store.settings["llm"], enabled=True, mode="local")}
        self.ai_result.setText("確認しています…")
        self.b_ai_test.setEnabled(False)

        def work():
            be = llm.make_backend(settings)
            return llm.assess(be, "テスト：山田太郎の連絡先は 03-1234-5678 です。", {"PERSON": 1, "PHONE": 1})

        def ok(r):
            self.b_ai_test.setEnabled(True)
            self.ai_result.setText(f"✔ 利用できます（テスト評価：{r['level']}）" if r else
                                   "⚠ 接続できましたが、応答の形式が想定と異なります。別のモデルを試してください。")

        def ng(msg):
            self.b_ai_test.setEnabled(True)
            self.ai_result.setText(f"✖ {msg}")
        self._ai_test_th = run_in_background(work, ok, ng)

    def _aws_test(self):
        """Amazon Bedrock の接続テスト（一次検出・追加検査の両モデル）。別スレッドで実行する。"""
        from ..core.detectors import bedrock
        from ..core.usage import UsageMeter
        from .workers import run_in_background
        self._collect_ai()
        cfg = dict(self.store.settings["llm"])
        meter = UsageMeter(self.store.settings, self.store.dir)
        mode = self.ai_mode_cmb.currentData()
        roles = [("一次検出", "primary"), ("追加検査", "secondary")] if mode == "aws_precise" else \
            [("追加検査", "secondary")] if mode == "aws_claude" else [("一次検出", "primary")]
        self.aws_result.setText("AWS に接続しています…")
        self.b_aws_test.setEnabled(False)

        def work():
            out = []
            for label, role in roles:
                be = bedrock.make_bedrock(cfg, role, meter=meter)
                be.test()
                out.append(f"{label}（{be.model_id}）")
            return out

        def ok(names):
            self.b_aws_test.setEnabled(True)
            self.aws_result.setText("✔ 接続できました：" + "、".join(names))
            self._refresh_cost()

        def ng(msg):
            self.b_aws_test.setEnabled(True)
            self.aws_result.setText(f"✖ {msg}")
            self._refresh_cost()
        self._aws_test_th = run_in_background(work, ok, ng)

    # ------------------------------------------------------------ 表示
    def _build_display_tab(self):
        ui = self.store.settings.get("ui", {})
        w = QWidget()
        f = QFormLayout(w)
        self.ui_scale = QComboBox()
        self.ui_scale.setAccessibleName("文字の大きさ")
        for label, val in (("標準（100%）", 1.0), ("やや大きい（125%）", 1.25), ("大きい（150%）", 1.5), ("とても大きい（200%）", 2.0)):
            self.ui_scale.addItem(label, val)
        self.ui_scale.setCurrentIndex(max(0, self.ui_scale.findData(float(ui.get("font_scale", 1.0)))))
        self.ui_hc = QCheckBox("高コントラスト（黒地に明るい文字）")
        self.ui_hc.setChecked(bool(ui.get("high_contrast")))
        self.ui_light = QCheckBox("視覚効果を減らす（影などを表示せず、動作を軽くします。古いPC・リモートデスクトップ向け）")
        from .app import _is_remote_session
        self.ui_light.setChecked(bool(ui.get("reduce_effects", _is_remote_session())))
        f.addRow("文字の大きさ：", self.ui_scale)
        f.addRow("", self.ui_hc)
        f.addRow("", self.ui_light)
        f.addRow(muted("変更はすぐに反映され、自動で保存されます。キーボード操作：Tab で移動、Space／Enter で決定、"
                       "Ctrl+O ファイル追加、Ctrl+Enter 次へ、Ctrl+F 検索、Ctrl+, 設定、F1 使い方。"))
        self.tabs.addTab(w, "表示とアクセシビリティ")
        self.ui_scale.currentIndexChanged.connect(self._ui_apply)
        self.ui_hc.toggled.connect(self._ui_apply)
        self.ui_light.toggled.connect(self._ui_apply)

    def _ui_apply(self, *_):
        ui = self.store.settings.setdefault("ui", {})
        ui["font_scale"] = self.ui_scale.currentData()
        ui["high_contrast"] = self.ui_hc.isChecked()
        ui["reduce_effects"] = self.ui_light.isChecked()
        try:
            self.store.save()
        except OSError:
            pass
        self.ui_changed.emit()
