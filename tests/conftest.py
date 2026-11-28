import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SECMASK_DISABLE_NLP", "1")
# 既定の設定フォルダ（ConfigStore() を引数なしで作るテスト・CLI）が利用者の %APPDATA% を読み書きしないようにする（v1.4.0）
import tempfile as _tempfile  # noqa: E402
os.environ.setdefault("SECMASK_CONFIG_DIR", _tempfile.mkdtemp(prefix="secmask_test_cfg_"))
os.environ.setdefault("SECMASK_NO_WELCOME", "1")


def pytest_sessionfinish(session, exitstatus):
    """GUI テストで作った画面を、Python の終了処理より先に Qt 側で破棄する。

    破棄の順番が逆になると、テストは成功していても終了時にプロセスが異常終了し（0xC0000409）、
    CI が失敗扱いになるため。
    """
    if "PySide6.QtWidgets" not in sys.modules:
        return
    import gc
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        return
    for w in QApplication.topLevelWidgets():
        w.close()
        w.deleteLater()
    for _ in range(3):
        app.processEvents()
    gc.collect()
    app.processEvents()


@pytest.fixture(scope="session")
def samples(tmp_path_factory):
    out = tmp_path_factory.mktemp("samples")
    subprocess.run([sys.executable, str(ROOT / "samples" / "generate_samples.py"), str(out)], check=True,
                   capture_output=True)
    return out


@pytest.fixture()
def store(tmp_path):
    from secmask.core.config import ConfigStore
    return ConfigStore(tmp_path / "cfg")


@pytest.fixture()
def engine(store):
    from secmask.core.engine import DetectionEngine
    return DetectionEngine(store, store.profile("external"))


def detect(engine, text, context=None):
    from secmask.core.models import Location, Segment
    seg = Segment(text=text, location=Location(file="t"), context=context or [])
    return engine.detect_segment(seg, "t")
