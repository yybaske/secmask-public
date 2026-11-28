"""マスキング方式（要件7）と、処理単位内で一貫した仮名化。"""
from __future__ import annotations

import functools
import re
import unicodedata
from typing import Iterable

from .categories import CREDENTIAL_ALLOWED_METHODS, get_category
from .config import Profile
from .models import Finding, Method


_CORP = re.compile(r"株式会社|有限会社|合同会社|合資会社|合名会社|一般社団法人|一般財団法人|公益社団法人|"
                   r"公益財団法人|[（(]株[)）]|[（(]有[)）]|㈱|㈲|,?\s(?:inc\.|corp\.|corporation|co\.,\s?ltd\.|ltd\.|llc|k\.k\.)$",
                   re.I)


def corp_core(text: str) -> str:
    """法人格を除いた企業名の中核部分（「架空商事株式会社」→「架空商事」）。"""
    return _CORP.sub("", text).strip(" 　・")


@functools.lru_cache(maxsize=100_000)
def _key(category: str, text: str) -> str:
    t = unicodedata.normalize("NFKC", text).strip().lower()
    if category in ("PERSON", "COMPANY", "CUSTOMER", "ADDRESS"):
        t = re.sub(r"\s+", "", t)
    if category in ("COMPANY", "CUSTOMER"):
        core = corp_core(t)
        if len(core) >= 2:
            t = "org:" + core
    return t


class PseudonymMap:
    """同一処理単位（複数ファイルを含むジョブ全体）で共有する仮名対応表。

    メモリ上のみに保持し、既定では永続化しない（要件7）。
    """

    def __init__(self):
        self._map: dict[str, str] = {}
        self._counters: dict[str, int] = {}
        self._origin: dict[str, str] = {}  # key -> 最初の原文（対応表出力用）

    def get(self, category: str, text: str) -> str:
        k = _key(category, text)
        if k in self._map:
            return self._map[k]
        cat = get_category(category)
        spec = cat.pseudo or "機密"
        n = self._counters.get(spec, 0) + 1
        self._counters[spec] = n
        value = _generate(spec, n, text)
        self._map[k] = value
        self._origin[k] = text
        return value

    def items(self) -> list[tuple[str, str]]:
        return [(self._origin[k], v) for k, v in self._map.items()]

    def clear(self) -> None:
        self._map.clear()
        self._counters.clear()
        self._origin.clear()


def _generate(spec: str, n: int, original: str) -> str:
    if spec == "@email":
        return f"user{n:03d}@example.invalid"
    if spec == "@phone":
        return f"000-0000-{n:04d}"
    if spec == "@postal":
        return f"〒000-{n:04d}" if original.startswith("〒") else f"000-{n:04d}"
    if spec == "@ip":
        if ":" in original:
            return f"2001:db8::{n:x}"
        addr, _, prefix = original.partition("/")
        blocks = ["192.0.2", "198.51.100", "203.0.113"]  # RFC5737 文書用アドレス
        b, i = divmod(n - 1, 254)
        ip = f"{blocks[b % 3]}.{i + 1}"
        return f"{ip}/{prefix}" if prefix else ip
    if spec == "@mac":
        sep = "-" if "-" in original else ":"
        return sep.join(["00", "00", "5E", "00", "53", f"{n % 256:02X}"])
    if spec == "@fqdn":
        return f"host{n:03d}.example.invalid"
    if spec == "@url":
        m = re.match(r"^([a-z][a-z0-9+.\-]*)://", original, re.I)
        scheme = m.group(1) if m else "https"
        return f"{scheme}://url{n:03d}.example.invalid/"
    if spec == "@sysid":
        return f"{n:032x}"
    return f"{spec}{n:03d}"


def partial_mask(text: str, head: int, tail: int, char: str = "*") -> str:
    head, tail = max(0, head), max(0, tail)
    if len(text) <= head + tail:
        return char * len(text)
    out = []
    for i, ch in enumerate(text):
        if i < head or i >= len(text) - tail or ch in "-@.:/ 　":
            out.append(ch)
        else:
            out.append(char)
    return "".join(out)


class Masker:
    def __init__(self, profile: Profile, pseudonyms: PseudonymMap):
        self.profile = profile
        self.pseudonyms = pseudonyms
        self._cs: dict = {}

    def _cat(self, cid: str):
        # 1回の割り当て処理の中では分類設定は変わらないため、分類ごとに1回だけ読む（高速化）
        c = self._cs.get(cid)
        if c is None:
            c = self._cs[cid] = self.profile.cat(cid)
        return c

    def method_for(self, category: str) -> Method:
        cs = self._cat(category)
        m = Method(cs.method)
        if get_category(category).is_credential and m not in CREDENTIAL_ALLOWED_METHODS:
            return Method.FIXED
        return m

    def replacement(self, f: Finding) -> str:
        cs = self._cat(f.category)
        m = f.method
        if get_category(f.category).is_credential and m not in CREDENTIAL_ALLOWED_METHODS:
            m = f.method = Method.FIXED
        if m == Method.PSEUDONYM:
            return self.pseudonyms.get(f.category, f.text)
        if m == Method.FIXED:
            return cs.fixed_text or "********"
        if m == Method.PARTIAL:
            return partial_mask(f.text, cs.keep_head, cs.keep_tail, cs.mask_char or "*")
        if m == Method.DELETE:
            return ""
        if m == Method.CUSTOM:
            return f.custom_text or cs.custom_text or "[非公開]"
        return "********"

    def assign(self, findings: Iterable[Finding], reset: bool = True, keep_methods: bool = True) -> None:
        """選択済み検出結果に変換後文字列を割り当てる（出現順で仮名番号を採番）。"""
        if reset:
            self.pseudonyms.clear()
        for f in findings:
            if not keep_methods or not f.method_overridden:
                f.method = self.method_for(f.category)
            f.replacement = self.replacement(f) if f.selected else f.text


def apply_to_text(text: str, findings: list[Finding]) -> str:
    """1つのテキストに対して、重ならない検出結果を置換する。"""
    fs = sorted((f for f in findings if f.selected), key=lambda f: f.start)
    if any(fs[i].end > fs[i + 1].start for i in range(len(fs) - 1)):
        # 重なりがある場合は従来どおり後ろから置換（通常は発生しない）
        out = text
        for f in reversed(fs):
            out = out[:f.start] + f.replacement + out[f.end:]
        return out
    # v1.4.0: 前から順に部品をつなぐ（後ろから文字列を作り直す方式は検出数×文字数で大きなログが遅い）
    parts, pos = [], 0
    for f in fs:
        parts.append(text[pos:f.start])
        parts.append(f.replacement)
        pos = f.end
    parts.append(text[pos:])
    return "".join(parts)
