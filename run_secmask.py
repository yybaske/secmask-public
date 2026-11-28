"""PyInstaller 用の起動スクリプト（引数なし→GUI、引数あり→CLI）。"""
import sys

from secmask.__main__ import run

if __name__ == "__main__":
    sys.exit(run())
