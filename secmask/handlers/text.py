"""テキスト系（.txt/.md/.json/.xml/.yaml/.yml/.log/.jsonl/.ndjson）と CSV のハンドラ。

テキスト系は元の書式（インデント・コメント・改行・文字コード）を完全に維持するため、
構造を再シリアライズせず原文上の位置で置換し、出力後に構文として正しく読めるか検証する。
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from typing import Optional

import yaml

from ..core.masking import apply_to_text
from ..core.models import FileJob, Finding, Issue, Location, Segment
from ..core.safety import LIMITS, UnsafeFileError, atomic_write, check_file_size, parse_xml
from ..core.textio import TextInfo, decode_bytes, encode_text
from .base import Handler, HandlerContext


@dataclass
class TextState:
    text: str
    info: TextInfo
    line_starts: list


def _line_starts(text: str) -> list[int]:
    starts = [0]
    for m in re.finditer(r"\r\n|\r|\n", text):
        starts.append(m.end())
    return starts


def _is_ndjson(text: str) -> bool:
    """1行に1つの JSON（JSON Lines / NDJSON。Splunk・Elasticsearch 等のエクスポート形式）か。"""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False
    try:
        for ln in lines:
            json.loads(ln)
    except ValueError:
        return False
    return True


def validate_structure(fmt: str, text: str) -> Optional[str]:
    try:
        if fmt in ("jsonl", "ndjson"):
            if text.strip() and not _is_ndjson(text):
                raise ValueError("JSON Lines")
        elif fmt == "json":
            try:
                json.loads(text)
            except ValueError:
                if not _is_ndjson(text):  # v1.4.0: 1行1JSON の .json も正しい形式として扱う
                    raise
        elif fmt in ("yaml", "yml"):
            if text.count("&") > 1000:
                return "YAMLのアンカーが多すぎます（展開爆弾の疑い）"
            list(yaml.safe_load_all(text))
        elif fmt == "xml":
            parse_xml(text.encode("utf-8") if not text.lstrip().startswith("<?xml") else
                      re.sub(r"^\s*<\?xml[^>]*\?>", "", text).encode("utf-8"))
    except UnsafeFileError as e:
        return str(e)
    except Exception as e:  # 構文エラー種別のみ（内容は含めない）
        name = "JSON Lines" if fmt in ("jsonl", "ndjson") else fmt.upper()
        return f"{name}として解析できません（{type(e).__name__}）"
    return None


STRUCTURED = ("json", "jsonl", "ndjson", "xml", "yaml", "yml")


class TextHandler(Handler):
    name = "text"
    # v1.4.0: ログ（.log）と JSON Lines（.jsonl / .ndjson）を追加
    extensions = (".txt", ".md", ".json", ".xml", ".yaml", ".yml", ".log", ".jsonl", ".ndjson")

    def extract(self, job: FileJob, ctx: HandlerContext) -> None:
        check_file_size(job.path)
        with open(job.path, "rb") as fh:
            data = fh.read()
        if len(data) > LIMITS.max_text_bytes:
            raise UnsafeFileError("テキストファイルが大きすぎます")
        text, info = decode_bytes(data)
        job.doc_state = TextState(text, info, _line_starts(text))
        fmt = job.fmt
        if fmt in STRUCTURED:
            err = validate_structure(fmt, text)
            if err:
                job.issues.append(Issue(job.display_name, "警告", f"元ファイルの構文検査: {err}。テキストとして処理します。"))
        job.segments.append(Segment(text=text, location=Location(file=job.display_name, element="本文")))

    _ls_cache: dict = {}

    def locate(self, seg: Segment, start: int) -> Location:
        import bisect
        starts = self._ls_cache.get(seg.id)
        if starts is None:
            self._ls_cache.clear()
            starts = self._ls_cache[seg.id] = _line_starts(seg.text)
        line = bisect.bisect_right(starts, start)
        return Location(file=seg.location.file, line=line, element=seg.location.element)

    def write(self, job: FileJob, by_seg: dict[int, list[Finding]], out_path: str, ctx: HandlerContext) -> list[Issue]:
        st: TextState = job.doc_state
        seg = job.segments[0]
        fs = by_seg.get(seg.id, [])
        if job.fmt in ("yaml", "yml"):
            _yaml_safe_replacements(st.text, fs)
        new = apply_to_text(st.text, fs)
        issues = []
        fmt = job.fmt
        if fmt in STRUCTURED and validate_structure(fmt, st.text) is None:
            err = validate_structure(fmt, new)
            if err:
                raise RuntimeError(f"マスキング後のファイルが{fmt.upper()}として不正になりました（置換文字列に記号が含まれていないか確認してください）")
        info = TextInfo(st.info.encoding, st.info.bom, st.info.newline)
        atomic_write(out_path, encode_text(new, info))
        if info.encoding != st.info.encoding:
            issues.append(Issue(job.display_name, "情報", "置換文字列を元の文字コードで表現できないため UTF-8 で出力しました"))
        return issues

    def open_check(self, path: str, structure: bool = True) -> Optional[str]:
        """structure=False：元ファイル自体が構文として正しくなかった場合（テキストとして処理）は構文検査をしない。"""
        try:
            with open(path, "rb") as fh:
                text, _ = decode_bytes(fh.read())
        except Exception as e:
            return f"出力ファイルを読み込めません（{type(e).__name__}）"
        ext = path.rsplit(".", 1)[-1].lower()
        return validate_structure(ext, text) if structure and ext in STRUCTURED else None


_YAML_INDICATORS = set("*&!|>%@`{[#?,'\"")


def _yaml_safe_replacements(text: str, fs: list[Finding]) -> None:
    """YAMLの値の先頭に置換文字列が入る場合、記号（*等）で構文が壊れないよう引用符で囲む。"""
    for f in fs:
        r = f.replacement
        if not r or r[0] not in _YAML_INDICATORS and not r.startswith("- "):
            continue
        before = text[:f.start].rstrip(" \t")
        if before.endswith((":", "- ")) or before.endswith("-") or before.endswith("\n") or not before:
            line_rest = text[f.end:].split("\n", 1)[0]
            if not line_rest.strip() or line_rest.lstrip().startswith("#"):
                f.replacement = "'" + r.replace("'", "''") + "'"


def col_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


@dataclass
class CsvState:
    rows: list
    info: TextInfo
    delimiter: str
    quotechar: str


class CsvHandler(Handler):
    name = "csv"
    extensions = (".csv",)

    def extract(self, job: FileJob, ctx: HandlerContext) -> None:
        check_file_size(job.path)
        with open(job.path, "rb") as fh:
            data = fh.read()
        if len(data) > LIMITS.max_text_bytes:
            raise UnsafeFileError("CSVファイルが大きすぎます")
        text, info = decode_bytes(data)
        sample = text[:20000]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
            delim, quote = dialect.delimiter, dialect.quotechar or '"'
        except csv.Error:
            delim, quote = ",", '"'
        csv.field_size_limit(10 * 1024 * 1024)
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim, quotechar=quote))
        job.doc_state = CsvState(rows, info, delim, quote)
        header = rows[0] if rows else []
        header_like = bool(header) and all(h.strip() and not re.fullmatch(r"[\d\s.,\-+]+", h) for h in header)
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                if not val.strip():
                    continue
                ctxs = []
                if header_like and r > 0 and c < len(header):
                    ctxs.append(header[c])
                elif c > 0 and r > 0 and not header_like:
                    ctxs.append(row[c - 1])  # 「項目名,値」形式の縦持ちCSV
                job.segments.append(Segment(
                    text=val, context=ctxs, handler_ref=(r, c),
                    location=Location(file=job.display_name, cell=f"{col_letter(c)}{r + 1}", line=r + 1,
                                      element="見出し" if (header_like and r == 0) else "セル")))

    def write(self, job: FileJob, by_seg: dict[int, list[Finding]], out_path: str, ctx: HandlerContext) -> list[Issue]:
        st: CsvState = job.doc_state
        rows = [list(r) for r in st.rows]
        for seg in job.segments:
            fs = by_seg.get(seg.id)
            if fs:
                r, c = seg.handler_ref
                rows[r][c] = apply_to_text(seg.text, fs)
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=st.delimiter, quotechar=st.quotechar, lineterminator=st.info.newline,
                       quoting=csv.QUOTE_MINIMAL)
        w.writerows(rows)
        atomic_write(out_path, encode_text(buf.getvalue(), st.info))
        return [Issue(job.display_name, "情報", "CSVは値の引用符（\"）を必要な箇所のみに付けて再出力しています")]

    def open_check(self, path: str) -> Optional[str]:
        try:
            with open(path, "rb") as fh:
                text, _ = decode_bytes(fh.read())
            list(csv.reader(io.StringIO(text, newline="")))
        except Exception as e:
            return f"CSVとして読み込めません（{type(e).__name__}）"
        return None
