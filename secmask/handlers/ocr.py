"""ローカルOCR（Tesseract）による画像内文字列の検出と、画素レベルの塗りつぶし。

- Tesseract はローカルの実行ファイルを subprocess（shell不使用・タイムアウト付き）で呼び出す。
- 画像は標準入出力で受け渡し、一時ファイルを作らない。
- 塗りつぶしは画素自体を書き換える（上に図形を重ねるだけの処理ではない）。
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

OCR_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")
NON_OCR_IMAGE_EXT = (".emf", ".wmf", ".svg")


@dataclass
class OcrWord:
    start: int
    end: int
    box: tuple[int, int, int, int]  # left, top, right, bottom


@dataclass
class OcrResult:
    text: str
    words: list[OcrWord]
    width: int
    height: int


@lru_cache(maxsize=4)
def find_tesseract(explicit: str = "") -> Optional[str]:
    cands = [explicit, os.environ.get("SECMASK_TESSERACT", "")]
    # 実行ファイルに同梱した Tesseract（PyInstaller の _internal 配下 / 実行ファイルと同じ階層）
    for base in (getattr(sys, "_MEIPASS", ""), os.path.dirname(sys.executable)):
        if base:
            cands.append(os.path.join(base, "tesseract", "tesseract.exe" if sys.platform.startswith("win") else "tesseract"))
    cands.append(shutil.which("tesseract") or "")
    if sys.platform.startswith("win"):
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     os.environ.get("LOCALAPPDATA", "") + r"\Programs"):
            cands.append(os.path.join(base, "Tesseract-OCR", "tesseract.exe"))
            cands.append(os.path.join(base, "tesseract.exe"))
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


@lru_cache(maxsize=4)
def available_langs(cmd: str) -> tuple[str, ...]:
    try:
        out = subprocess.run([cmd, "--list-langs"], capture_output=True, timeout=20, check=False,
                             creationflags=_no_window())
        lines = (out.stdout or out.stderr).decode("utf-8", "replace").splitlines()
        return tuple(l.strip() for l in lines[1:] if l.strip())
    except Exception:
        return ()


def _no_window() -> int:
    return 0x08000000 if sys.platform.startswith("win") else 0  # CREATE_NO_WINDOW


def pick_lang(cmd: str, wanted: str) -> str:
    langs = set(available_langs(cmd))
    chosen = [l for l in wanted.split("+") if l in langs]
    return "+".join(chosen) if chosen else ("eng" if "eng" in langs else "")


def ocr_image(data: bytes, cmd: str, lang: str = "jpn+eng", timeout: int = 120) -> Optional[OcrResult]:
    """画像を OCR し、行単位テキストと文字位置→矩形の対応を返す。失敗時は None。"""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        return None
    w, h = img.size
    if w < 32 or h < 16 or w * h > 80_000_000:
        return OcrResult("", [], w, h)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    args = [cmd, "stdin", "stdout", "--psm", "3"]
    lang = pick_lang(cmd, lang)
    if lang:
        args += ["-l", lang]
    args.append("tsv")
    try:
        proc = subprocess.run(args, input=buf.getvalue(), capture_output=True, timeout=timeout, check=False,
                              creationflags=_no_window())
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    return _parse_tsv(proc.stdout.decode("utf-8", "replace"), w, h)


def _is_ascii_word(s: str) -> bool:
    return all(ord(c) < 128 for c in s)


def _parse_tsv(tsv: str, w: int, h: int) -> OcrResult:
    lines: dict[tuple, list] = {}
    order = []
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5":
            continue
        txt = cols[11].strip()
        if not txt:
            continue
        key = (cols[1], cols[2], cols[3], cols[4])
        if key not in lines:
            lines[key] = []
            order.append(key)
        l, t, ww, hh = map(int, cols[6:10])
        lines[key].append((txt, (l, t, l + ww, t + hh)))
    text_parts, words, pos = [], [], 0
    for key in order:
        prev = None
        for txt, box in lines[key]:
            if prev is not None and (_is_ascii_word(prev) and _is_ascii_word(txt)):
                text_parts.append(" ")
                pos += 1
            words.append(OcrWord(pos, pos + len(txt), box))
            text_parts.append(txt)
            pos += len(txt)
            prev = txt
        text_parts.append("\n")
        pos += 1
    return OcrResult("".join(text_parts), words, w, h)


def blackout(data: bytes, result: OcrResult, spans: list[tuple[int, int]], fmt_hint: str = "") -> Optional[bytes]:
    """指定文字範囲に該当する単語矩形を黒で塗りつぶした画像バイト列を返す（画素を書き換える）。"""
    from PIL import Image, ImageDraw
    img = Image.open(io.BytesIO(data))
    fmt = img.format or fmt_hint or "PNG"
    if img.mode not in ("RGB", "RGBA", "L"):
        img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
    draw = ImageDraw.Draw(img)
    hit = False
    for s, e in spans:
        for wd in result.words:
            if wd.start < e and s < wd.end:
                l, t, r, b = wd.box
                draw.rectangle([l - 2, t - 2, r + 2, b + 2], fill=0 if img.mode == "L" else (0, 0, 0))
                hit = True
    if not hit:
        return None
    out = io.BytesIO()
    save_fmt = "JPEG" if fmt.upper() in ("JPEG", "JPG") else ("PNG" if fmt.upper() not in ("BMP", "GIF", "TIFF", "WEBP") else fmt.upper())
    if save_fmt == "JPEG" and img.mode == "RGBA":
        img = img.convert("RGB")
    img.save(out, format=save_fmt)
    return out.getvalue()


def blank_like(data: bytes) -> Optional[bytes]:
    """サムネイル等を同じサイズ・形式の無地画像に置き換える。"""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        fmt = img.format or "PNG"
        out = io.BytesIO()
        Image.new("RGB", img.size, (255, 255, 255)).save(out, format="JPEG" if fmt.upper() in ("JPEG", "JPG") else "PNG")
        return out.getvalue()
    except Exception:
        return None
