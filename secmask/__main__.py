"""エントリーポイント。

- python -m secmask / secmask-cli.exe : 引数なし → GUI、引数あり → CLI
- SecMask.exe（画面版）: 常に GUI。ファイルをアイコンにドラッグした場合や「送る」メニューから
  渡された場合は、そのファイルを選択した状態で起動する（コンソールが無いため CLI にはしない）。
"""
import os
import sys


def _is_gui_exe() -> bool:
    if not getattr(sys, "frozen", False):
        return False
    name = sys.executable.replace("\\", "/").rsplit("/", 1)[-1]
    return not name.lower().startswith("secmask-cli")


def run() -> int:
    if _is_gui_exe():
        from .gui.app import main as gui_main
        return gui_main([a for a in sys.argv[1:] if os.path.exists(a)])
    if len(sys.argv) > 1:
        from .cli import main
        return main()
    from .gui.app import main as gui_main
    return gui_main()


if __name__ == "__main__":
    sys.exit(run())
