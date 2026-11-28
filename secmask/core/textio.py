"""テキストファイルの文字コード判定と、元の文字コード・改行・BOMを維持した書き出し。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

ENCODINGS = ("utf-8", "cp932", "euc_jp", "iso2022_jp", "utf-16")


@dataclass
class TextInfo:
    encoding: str = "utf-8"
    bom: bool = False
    newline: str = "\n"


def decode_bytes(data: bytes) -> tuple[str, TextInfo]:
    info = TextInfo()
    if data.startswith(b"\xef\xbb\xbf"):
        info.bom = True
        text = data[3:].decode("utf-8")
        info.encoding = "utf-8"
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
        info.encoding = "utf-16"
    else:
        for enc in ENCODINGS:
            try:
                text = data.decode(enc)
                info.encoding = enc
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("文字コードを判定できません（UTF-8 / Shift_JIS / EUC-JP / JIS / UTF-16 に対応）")
    if "\r\n" in text:
        info.newline = "\r\n"
    elif "\r" in text:
        info.newline = "\r"
    return text, info


def read_text_file(path: str) -> tuple[str, TextInfo]:
    return decode_bytes(Path(path).read_bytes())


def encode_text(text: str, info: TextInfo) -> bytes:
    try:
        data = text.encode(info.encoding)
    except UnicodeEncodeError:
        # 置換文字列が元の文字コードで表現できない場合は UTF-8(BOM付) へ切替
        info.encoding, info.bom = "utf-8", True
        data = text.encode("utf-8")
    if info.bom and info.encoding == "utf-8":
        data = b"\xef\xbb\xbf" + data
    return data
