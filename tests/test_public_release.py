"""一般公開版で追加したテスト：マスキング品質の評価・状態表示・公開前チェック・ライセンス文書。"""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- マスキング品質（架空データ・5形式）
@pytest.fixture(scope="module")
def quality(tmp_path_factory):
    ev = _load("eval_masking_quality", "tools/eval_masking_quality.py")
    return ev.evaluate(tmp_path_factory.mktemp("quality"))


@pytest.mark.parametrize("fmt", ["txt", "docx", "xlsx", "pptx", "pdf"])
def test_quality_per_format(quality, fmt):
    r = quality["formats"][fmt]
    assert r["opened"], f"{fmt}: 出力ファイルを開けない"
    assert r["residual"] == [], f"{fmt}: マスキング対象が残存 {r['residual']}"
    assert r["recall"] == 1.0
    assert r["false_positive_rate"] <= 0.10, r["false_positive"]
    assert r["status"] != "処理失敗"


def test_quality_summary(quality):
    s = quality["summary"]
    assert s["residual_total"] == 0 and s["all_opened"]
    assert s["recall"] == 1.0 and s["false_positive_rate"] <= 0.05


def test_project_name_stops_before_parenthesis(engine):
    from conftest import detect
    fs = detect(engine, "プロジェクト名：オリオン計画（第3四半期に要件定義を完了する）")
    texts = [f.text for f in fs if f.category == "PROJECT"]
    assert "オリオン計画" in texts
    assert not any("要件定義" in t for t in texts)


def test_pseudonym_is_not_redetected_as_project(engine):
    from conftest import detect
    fs = detect(engine, "顧客001\nPJ001")
    assert not [f for f in fs if f.category == "PROJECT"]


# ---------------------------------------------------------------- 状態表示（検査未完了を区別する）
class _FJ:
    def __init__(self, status, issues):
        self.status, self.issues = status, issues


def test_incomplete_is_distinguished_from_review():
    pytest.importorskip("PySide6")
    from secmask.core.models import Issue, Status
    from secmask.gui.step_result import status_text
    ok = status_text(_FJ(Status.VERIFIED, []))
    review = status_text(_FJ(Status.NEEDS_REVIEW, [Issue("a", "要確認", "再検査で 1 件の候補が残存")]))
    inc = status_text(_FJ(Status.NEEDS_REVIEW, [Issue("a", "要確認", "AI検査未完了：タイムアウト")]))
    inc2 = status_text(_FJ(Status.NEEDS_REVIEW, [Issue("a", "要確認", "画像 x.png はOCR無効のため未検査です")]))
    failed = status_text(_FJ(Status.FAILED, []))
    labels = {ok[1], review[1], inc[1], failed[1]}
    assert len(labels) == 4                      # 正常完了・要確認・検査未完了・処理失敗の4つを区別
    assert inc[1] == inc2[1] and "未完了" in inc[1]
    assert "完了" in ok[1] and ok[0] == "ok" and inc[0] != "ok"


# ---------------------------------------------------------------- 公開前の機密情報チェック
def test_audit_detects_planted_secret(tmp_path):
    audit = _load("audit_public_tree", "tools/audit_public_tree.py")
    (tmp_path / "secmask").mkdir()
    key = "AKIA" + "Q" * 16                       # 実在しない形式だけのキー（テスト用）
    user_path = "C:" + "\\Users\\" + "someone\\Desktop"   # 文字列を分けて、このテスト自体が検査に掛からないようにする
    (tmp_path / "secmask" / "x.py").write_text(f'KEY = "{key}"\nP = r"{user_path}"\n', encoding="utf-8")
    kinds = {k for _, _, k, _ in audit.scan(tmp_path)}
    assert {"aws_access_key", "user_path"} <= kinds
    assert audit.main([str(tmp_path)]) == 1


def test_audit_passes_on_public_tree():
    audit = _load("audit_public_tree", "tools/audit_public_tree.py")
    found = audit.scan(ROOT)
    assert found == [], found


def test_portable_config_dir(tmp_path):
    from secmask.core.config import PORTABLE_MARKER, portable_config_dir
    assert portable_config_dir(tmp_path) is None                 # 目印がなければインストーラー版と同じ（%APPDATA%）
    (tmp_path / PORTABLE_MARKER).write_text("portable", encoding="utf-8")
    assert portable_config_dir(tmp_path) == tmp_path / "data"
    assert portable_config_dir() is None                          # 開発環境（frozen でない）では無効


def test_license_files_present():
    lic = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in lic
    for f in ("AGPL-3.0.txt", "LGPL-3.0.txt", "GPL-3.0.txt"):
        assert (ROOT / "licenses" / f).stat().st_size > 5000
    for f in ("THIRD_PARTY_NOTICES.md", "LICENSES.md", "PRIVACY.md", "SECURITY.md", "CONTRIBUTING.md", "CHANGELOG.md"):
        assert (ROOT / f).exists(), f


def test_cli_output_on_non_japanese_codepage(tmp_path):
    """英語版 Windows でパイプ・ファイルへ出力した場合（cp1252）でも、CLI が日本語の出力で異常終了しない。"""
    import os
    import subprocess
    env = dict(os.environ, PYTHONIOENCODING="cp1252", SECMASK_CONFIG_DIR=str(tmp_path / "cfg"))
    env.pop("PYTHONUTF8", None)
    r = subprocess.run([sys.executable, "-X", "utf8=0", "-m", "secmask", "profiles"], cwd=ROOT, env=env,
                       capture_output=True, timeout=120)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert "社外共有用" in r.stdout.decode("utf-8")


def _scanned_job(store, tmp_path):
    from secmask.pipeline import MaskJob
    p = tmp_path / "t.txt"
    p.write_text("担当は山田太郎様、連絡先 taro.yamada@kakuu-shoji.example\n", encoding="utf-8")
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    job.scan()
    assert job.all_findings()
    return job


def test_set_method_accepts_string(store, tmp_path):
    from secmask.core.models import Method
    job = _scanned_job(store, tmp_path)
    ids = [f.id for f in job.all_findings() if f.category == "EMAIL"]
    assert job.set_method(ids, "完全削除") == len(ids)
    assert all(f.method is Method.DELETE for f in job.all_findings() if f.id in ids)


def test_change_method_button(store, tmp_path):
    """確認画面の「置き換え方を変更」で AttributeError にならない（PySide6 が Method を str で返す問題, v1.6.0）。"""
    pytest.importorskip("PySide6")
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QComboBox
    from secmask.core.models import Method
    from secmask.gui.step_review import ReviewPage
    QApplication.instance() or QApplication([])
    job = _scanned_job(store, tmp_path)
    ids = [f.id for f in job.all_findings() if f.category == "EMAIL"]
    cmb = QComboBox()
    for m in Method:                                   # 画面と同じ作り方
        cmb.addItem(m.value, m)
    cmb.setCurrentIndex(cmb.findText(Method.DELETE.value))
    messages = []
    page = SimpleNamespace(cmb_method=cmb, win=SimpleNamespace(job=job), _selected_ids=lambda: ids,
                           _refresh_texts=lambda: None, _reveal_selection=lambda: None,
                           banner=SimpleNamespace(show_message=lambda kind, msg: messages.append((kind, msg))))
    ReviewPage._change_method(page)
    assert messages and messages[-1][0] == "ok" and Method.DELETE.value in messages[-1][1]
    assert "メールアドレス 1 種類・1 か所" in messages[-1][1]          # どこに適用したかを表示する（v1.6.2）
    assert all(f.method is Method.DELETE for f in job.all_findings() if f.id in ids)


def test_describe_targets_groups_by_category():
    from types import SimpleNamespace as F
    from secmask.gui.step_review import describe_targets
    fs = [F(id=1, category="PERSON", text="小山"), F(id=2, category="PERSON", text="小山"),
          F(id=3, category="PERSON", text="小林"), F(id=4, category="EMAIL", text="a@example.com"),
          F(id=5, category="EMAIL", text="b@example.com")]
    s = describe_targets(fs, [1, 2, 3, 4])
    assert "氏名 2 種類・3 か所" in s and "メールアドレス 1 種類・1 か所" in s


def test_bulk_actions_need_highlighted_rows():
    """行を選んでいないとき、最後にクリックした行へ黙って適用しない（v1.6.2）。"""
    pytest.importorskip("PySide6")
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QTreeWidget, QTreeWidgetItem
    from secmask.gui.step_review import ROLE_IDS, ReviewPage
    QApplication.instance() or QApplication([])
    tree = QTreeWidget()
    a, b = QTreeWidgetItem(["山形市"]), QTreeWidgetItem(["氏名"])
    a.setData(0, ROLE_IDS, [1])
    b.setData(0, ROLE_IDS, [2, 3])
    tree.addTopLevelItems([a, b])
    tree.setCurrentItem(a)
    tree.clearSelection()                                  # 「現在の行」はあるが、選択（強調表示）はない
    page = SimpleNamespace(tree=tree)
    assert ReviewPage._selected_ids(page) == []
    b.setSelected(True)
    assert ReviewPage._selected_ids(page) == [2, 3]


def test_review_selection_bar_flow(store, tmp_path):
    """確認画面：最初は何も選ばれていない → 分類の行を選ぶと選択バーに内容が出る → 一括変更しても選択が残る（v1.6.2）。"""
    pytest.importorskip("PySide6")
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from secmask.core.models import Method
    from secmask.gui.app import MainWindow
    QApplication.instance() or QApplication([])
    w = MainWindow(store)
    w.job = _scanned_job(store, tmp_path)
    w.review.preview.set_job(w.job)
    w.review.load()
    rv = w.review
    assert rv.tree.selectedItems() == []                       # 先頭の行を勝手に選択しない
    assert not rv.btn_method.isEnabled() and "行をクリック" in rv.sel_label.text()
    group = next(rv.tree.topLevelItem(i) for i in range(rv.tree.topLevelItemCount())
                 if rv.tree.topLevelItem(i).text(0).startswith("メールアドレス"))
    group.setSelected(True)
    assert rv.btn_method.isEnabled() and "選択中：メールアドレス" in rv.sel_label.text()
    rv.cmb_method.setCurrentIndex(rv.cmb_method.findText(Method.DELETE.value))
    rv._change_method()
    assert group.isSelected()                                  # 操作のあとも選択したまま
    ids = group.data(0, 0x0100 + 1)
    assert all(f.method is Method.DELETE for f in w.job.all_findings() if f.id in ids)
    rv.search.setText("taro")                                  # 絞り込みで作り直しても選択を保つ
    rv.rebuild()
    assert any(it.text(0).startswith("メールアドレス") for it in rv.tree.selectedItems())
    w.close()


def test_ensure_unicode_output_keeps_japanese_capable_streams():
    import io
    from secmask.cli import ensure_unicode_output
    cp1252 = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    cp932 = io.TextIOWrapper(io.BytesIO(), encoding="cp932")
    ensure_unicode_output([cp1252, cp932])
    assert cp1252.encoding.lower().replace("-", "") == "utf8"
    assert cp932.encoding == "cp932"                              # 日本語を表せる文字コードはそのまま

