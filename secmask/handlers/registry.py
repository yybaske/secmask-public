"""拡張子 → ハンドラ の対応表。新形式はここに1行追加する。"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .base import Handler
from .ooxml import OOXMLHandler
from .pdf import PdfHandler
from .text import CsvHandler, TextHandler

_HANDLERS: list[Handler] = [OOXMLHandler(), PdfHandler(), CsvHandler(), TextHandler()]

SUPPORTED = {ext: h for h in _HANDLERS for ext in h.extensions}

# 判定のみ行い、未対応として警告する形式
UNSUPPORTED_NOTICE = {
    ".xls": "旧Excel形式（.xls）は未対応です。Excelで .xlsx 形式に保存し直してください",
    ".doc": "旧Word形式（.doc）は未対応です。Wordで .docx 形式に保存し直してください",
    ".ppt": "旧PowerPoint形式（.ppt）は未対応です。.pptx 形式に保存し直してください",
    ".xlsm": "マクロ付きブック（.xlsm）は安全のため未対応です。マクロを除いた .xlsx で保存してください",
    ".docm": "マクロ付き文書（.docm）は安全のため未対応です。.docx で保存してください",
    ".pptm": "マクロ付きプレゼンテーション（.pptm）は安全のため未対応です。.pptx で保存してください",
    ".xlsb": "バイナリ形式ブック（.xlsb）は未対応です。.xlsx で保存してください",
    ".rtf": "RTF形式は未対応です", ".odt": "OpenDocument形式は未対応です", ".ods": "OpenDocument形式は未対応です",
    ".zip": "ZIPアーカイブは未対応です。展開してから個別に処理してください",
    ".msg": "Outlookメッセージ形式は未対応です", ".eml": "メール形式は未対応です",
    ".png": "画像ファイル単体は未対応です（Office/PDF内の画像はOCRで検査します）",
    ".jpg": "画像ファイル単体は未対応です", ".jpeg": "画像ファイル単体は未対応です",
}


def handler_for(path: str) -> Optional[Handler]:
    return SUPPORTED.get(Path(path).suffix.lower())


def unsupported_reason(path: str) -> str:
    ext = Path(path).suffix.lower()
    return UNSUPPORTED_NOTICE.get(ext, f"未対応のファイル形式です（{ext or '拡張子なし'}）")
