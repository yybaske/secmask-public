"""悪意あるファイル・異常に大きなファイルへの安全対策（要件11）。

- ファイルサイズ上限、ZIP エントリ数・展開後サイズ・圧縮率の上限（ZIP爆弾対策）
- XML 外部実体・DTD を無効化したパーサー（XXE / Billion Laughs 対策）
- ZIP はディスクへ展開せずメモリ上で処理（パストラバーサル・一時ファイル対策）
- マクロ・外部リンクは一切実行しない（解析対象のバイト列として扱うのみ）
"""
from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass
from pathlib import Path

from lxml import etree


@dataclass
class Limits:
    max_file_bytes: int = 200 * 1024 * 1024
    max_zip_entries: int = 10000
    max_zip_total_bytes: int = 1024 * 1024 * 1024
    max_zip_ratio: int = 200            # 1MB を超えるエントリの圧縮率上限
    max_xml_part_bytes: int = 200 * 1024 * 1024
    max_text_bytes: int = 100 * 1024 * 1024
    max_pdf_pages: int = 3000
    max_embed_depth: int = 2


LIMITS = Limits()


class UnsafeFileError(Exception):
    """安全上の理由で処理を中止したファイル。"""


def secure_parser() -> etree.XMLParser:
    return etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False,
                           huge_tree=False, remove_blank_text=False, recover=False)


def parse_xml(data: bytes) -> etree._Element:
    if len(data) > LIMITS.max_xml_part_bytes:
        raise UnsafeFileError("XMLパーツが大きすぎます")
    head = data[:2048].lower()
    if b"<!doctype" in head or b"<!entity" in data[:65536].lower():
        raise UnsafeFileError("DTD/実体宣言を含むXMLは安全のため処理しません")
    return etree.fromstring(data, secure_parser())


def check_file_size(path: str) -> None:
    size = os.path.getsize(path)
    if size > LIMITS.max_file_bytes:
        raise UnsafeFileError(f"ファイルサイズが上限（{LIMITS.max_file_bytes // (1024 * 1024)}MB）を超えています")
    if size == 0:
        raise UnsafeFileError("空のファイルです")


def check_zip(zf: zipfile.ZipFile) -> None:
    infos = zf.infolist()
    if len(infos) > LIMITS.max_zip_entries:
        raise UnsafeFileError("ZIP内のファイル数が上限を超えています")
    total = 0
    for i in infos:
        if i.flag_bits & 0x1:
            raise UnsafeFileError("暗号化されたZIPエントリを含みます")
        name = i.filename
        if name.startswith("/") or ".." in Path(name).parts or ":" in name:
            raise UnsafeFileError("不正なパスを含むZIPエントリがあります")
        total += i.file_size
        if i.file_size > 1024 * 1024 and i.compress_size and i.file_size / i.compress_size > LIMITS.max_zip_ratio:
            raise UnsafeFileError("圧縮率が異常に高いエントリがあります（ZIP爆弾の疑い）")
    if total > LIMITS.max_zip_total_bytes:
        raise UnsafeFileError("展開後サイズが上限を超えています")


OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_MAGIC = b"PK\x03\x04"
PDF_MAGIC = b"%PDF-"


def sniff(path: str) -> str:
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(OLE_MAGIC):
        return "ole"
    if head.startswith(ZIP_MAGIC):
        return "zip"
    if head.startswith(PDF_MAGIC):
        return "pdf"
    return "other"


def safe_output_path(src: str, out_dir: str, new_stem: str) -> str:
    """元ファイルを上書きしない出力パスを決める（要件3・11）。"""
    ext = Path(src).suffix
    base = Path(out_dir)
    base.mkdir(parents=True, exist_ok=True)
    stem = "".join(ch if ch not in '<>:"/\\|?*' else "_" for ch in new_stem).strip() or "masked"
    cand = base / f"{stem}_masked{ext}"
    i = 2
    while cand.exists() or cand.resolve() == Path(src).resolve():
        cand = base / f"{stem}_masked({i}){ext}"
        i += 1
    return str(cand)


def atomic_write(path: str, data: bytes) -> None:
    """一時ファイルは出力先と同じフォルダに作り、成功時のみ置換する。失敗時は削除。"""
    tmp = path + ".partial"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
