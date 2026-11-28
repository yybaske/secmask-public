"""機密情報検出エンジン（要件6）。

複数の検出方式（正規表現・辞書・固有表現抽出・項目名文脈・認証情報特徴・ローカルNLP）の
候補を集め、除外辞書・確信度しきい値・重なり解消を経て Finding を生成する。
"""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from .categories import get_category
from .config import ConfigStore, Profile, Rule
from .detectors import names, nlp
from .models import DetectMethod, Finding, Segment, Status
from .validators import GENERIC_USERS, VALIDATORS

log = logging.getLogger(__name__)

VALUE_PATTERNS = {
    "token": r"[^\s\"'`<>,;「」『』（）()【】\[\]{}]+",
    "name": r"[^\r\n\"'<>」』\t|,，、;；()（）\[\]{}]{1,30}",
    "line": r"[^\r\n\"'<>」』\t|,，;；{}]{1,80}",
    # 名称（プロジェクト名など）：行末までではなく、括弧書き・読点の手前で止める（補足説明まで伏せない）
    "title": r"[^\r\n\"'<>」』\t|,，、;；{}（(]{1,60}",
    "digits": r"[0-9０-９+()（）\-－‐ ]{4,24}",
    "money": r"[¥￥$＄]?\s?[0-9０-９][0-9０-９,，.]*\s?(?:億円|万円|千円|円|ドル|USD|JPY)?",
    "date": r"(?:\d{4}\s?[年/\-.]\s?\d{1,2}\s?[月/\-.]\s?\d{1,2}日?|(?:昭和|平成|令和|[SHR])\s?\d{1,2}\s?[年.]\s?\d{1,2}\s?[月.]\s?\d{1,2}日?|\d{1,2}/\d{1,2}/\d{4})",
}

# 既にマスク済み・空値を示す値（再検出しない）
_PLACEHOLDER = re.compile(r"^(?:[\*＊●○×xX#\-_ー－\s.]+|なし|無し|未定|不明|n/?a|none|null|nil|tbd|-|<redacted>|\[削除済[^\]]*\])$", re.I)

DETECT_METHOD_BY_TYPE = {
    "regex": DetectMethod.REGEX,
    "context": DetectMethod.CONTEXT,
    "dictionary": DetectMethod.DICTIONARY,
    "builtin": DetectMethod.NER,
}


def norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip().lower()


def norm_label(text: str) -> str:
    t = norm(text)
    t = re.sub(r"[（(\[【].*?[）)\]】]", "", t)  # 「氏名（漢字）」→「氏名」
    t = re.sub(r"[\s:：=＝*※\"'「」]", "", t)
    return t


_UNIX_DIR = re.compile(r"/(?:home|root|usr|var|etc|opt|tmp|srv|mnt|data|app|apps)(?:/|$)")


class SpanSet:
    """使用済みの範囲 [start, end) の集合。重なり判定を二分探索で行う（v1.4.0）。

    内部では重なる範囲を併合して互いに素な区間として保持するため、
    「既存のどれかと重なるか」の判定は隣接する1区間を見るだけでよい。
    """

    __slots__ = ("starts", "ends")

    def __init__(self, spans: Iterable[tuple[int, int]] = ()):
        self.starts: list[int] = []
        self.ends: list[int] = []
        for s, e in sorted(spans):
            if self.ends and s < self.ends[-1]:
                self.ends[-1] = max(self.ends[-1], e)
            else:
                self.starts.append(s)
                self.ends.append(e)

    def overlaps(self, s: int, e: int) -> bool:
        import bisect
        i = bisect.bisect_left(self.starts, e)  # start < e の区間は i より前
        return i > 0 and self.ends[i - 1] > s

    def add(self, s: int, e: int) -> None:
        import bisect
        i = bisect.bisect_left(self.starts, s)
        # 前後の区間と重なる・接する場合は併合
        if i > 0 and self.ends[i - 1] > s:
            i -= 1
            s = self.starts[i]
            e = max(e, self.ends[i])
            del self.starts[i], self.ends[i]
        while i < len(self.starts) and self.starts[i] < e:
            e = max(e, self.ends[i])
            del self.starts[i], self.ends[i]
        self.starts.insert(i, s)
        self.ends.insert(i, e)


@dataclass
class Candidate:
    start: int
    end: int
    category: str
    rule: Rule
    method: DetectMethod
    confidence: float

    @property
    def priority(self) -> int:
        return get_category(self.category).priority


class DetectionEngine:
    def __init__(self, store: ConfigStore, profile: Profile, extra_rules: Iterable[Rule] = ()):
        self.store = store
        self.profile = profile
        self.rules = store.active_rules(profile) + list(extra_rules)
        self._compiled: list[tuple[Rule, Callable[[str], Iterable[tuple[int, int, str, float]]]]] = []
        self._ctx_labels: list[tuple[str, Rule]] = []
        excl = store.exclusions(profile)
        self._excl_plain = {norm(e) for e in excl if not e.startswith("re:")}
        self._excl_re = []
        for e in excl:
            if e.startswith("re:"):
                try:
                    self._excl_re.append(re.compile(e[3:], re.I))
                except re.error:
                    log.warning("除外辞書の正規表現に誤りがあるため無視しました")
        self.nlp_requested = False
        self._batchable: dict[str, tuple] = {}
        for r in self.rules:
            fn = self._compile(r)
            if fn:
                self._compiled.append((r, fn))
        self._ctx_labels.sort(key=lambda x: len(x[0]), reverse=True)
        # v1.4.0 高速化（セル数の多い CSV・Excel 向け）:
        #  - 検出方式（Enum）をルールごとに1回だけ求める
        #  - 項目名ルールは、項目名の語が要素の文字列に現れる場合だけ実行する（全ルールの語を1つの正規表現で一度に探す）
        self._methods = [DetectMethod(r.detect_method) if r.detect_method else DETECT_METHOD_BY_TYPE[r.type]
                         for r, _ in self._compiled]
        self._ctx_keys: dict[str, set] = {}
        for r, _ in self._compiled:
            if r.type == "context":
                for lbl in r.labels:
                    if lbl.strip():
                        self._ctx_keys.setdefault(re.split(r"[\s_\-]", lbl.lower())[0], set()).add(r.id)
        keys = sorted((k for k in self._ctx_keys if k), key=len, reverse=True)
        self._ctx_key_rx = re.compile("|".join(re.escape(k) for k in keys)) if keys else None
        self._ctx_key_lens = sorted({len(k) for k in keys}, reverse=True)

    # ------------------------------------------------------------------
    def _compile(self, r: Rule):
        flags = 0
        for ch in r.flags:
            flags |= {"i": re.I, "m": re.M, "s": re.S}.get(ch, 0)
        if r.type == "regex":
            rx = re.compile(r.pattern, flags)
            validator = _make_validator(r.validator)
            kws = [k.lower() for k in r.keywords if k]
            # v1.4.0: 組み込みの正規表現で、文字列の先頭・末尾に依存しないものは、要素をまとめて一括照合できる
            anchored = any(t in r.pattern for t in ("\\A", "\\Z")) or \
                (("^" in r.pattern.replace("[^", "") or "$" in r.pattern) and "(?m)" not in r.pattern)
            if getattr(r, "builtin_rule", False) and not anchored:
                def brun(text, rx=rx, r=r, validator=validator):
                    for m in rx.finditer(text):
                        s, e = _pick_group(m, r.group)
                        if s is None or s == e:
                            continue
                        if validator and not validator(text[s:e]):
                            continue
                        yield s, e, r.category, r.confidence
                self._batchable[r.id] = (brun, kws)

            def run(text, rx=rx, r=r, validator=validator, kws=kws):
                if kws:
                    low = text.lower()
                    if not any(k in low for k in kws):
                        return
                for m in rx.finditer(text):
                    s, e = _pick_group(m, r.group)
                    if s is None or s == e:
                        continue
                    if validator and not validator(text[s:e]):
                        continue
                    yield s, e, r.category, r.confidence
            return run
        if r.type == "dictionary":
            words = sorted({w for w in r.entries if w and w.strip()}, key=len, reverse=True)
            if not words:
                return None
            if len(words) > 2000:  # 大規模辞書（法人名一覧等）は集合照合で高速化
                matcher = LargeDictMatcher(words)
                return lambda text, r=r, m=matcher: ((s, e, r.category, r.confidence) for s, e in m.find(text))
            if len(words) > 300:
                # v1.4.0: 数百語以上は正規表現の巨大な選択肢が遅いため一括索引で照合（再検査で数千件の原文を探す場合など）
                idx = TermIndex((w, w) for w in words)
                return lambda text, r=r, ix=idx: ((s, e, r.category, r.confidence) for s, e, _ in ix.find(text))
            rx = re.compile("|".join(re.escape(w) for w in words), re.I)

            def run(text, rx=rx, r=r):
                for m in rx.finditer(text):
                    yield m.start(), m.end(), r.category, r.confidence
            return run
        if r.type == "context":
            for lbl in r.labels:
                self._ctx_labels.append((norm_label(lbl), r))
            return self._context_runner(r)
        if r.type == "builtin":
            if r.builtin == "ja_person":
                extra = self.store.pack_surnames()
                fn = lambda text, r=r, x=extra: ((s, e, r.category, c) for s, e, c in names.detect_ja_person(text, x))
                self._batchable[r.id] = (fn, [])  # 氏名の照合は改行・NUL をまたがないため一括照合できる
                return fn
            if r.builtin == "en_person":
                fn = lambda text, r=r: ((s, e, r.category, c) for s, e, c in names.detect_en_person(text))
                self._batchable[r.id] = (fn, [])
                return fn
            if r.builtin == "nlp_ner":
                self.nlp_requested = True
                if nlp.available():
                    return lambda text: nlp.detect(text)
                return None
        return None

    def _context_runner(self, r: Rule):
        ascii_l = [l for l in r.labels if l.isascii()]
        ja_l = [l for l in r.labels if not l.isascii()]

        def alt(labels):
            parts = sorted(labels, key=len, reverse=True)
            return "|".join(re.escape(p).replace(r"\ ", r"[\s_\-]?") for p in parts)

        value = VALUE_PATTERNS.get(r.value, VALUE_PATTERNS["token"])
        # v1.4.0: JSON 文字列内の「devname=\"値\"」のようにエスケープされた引用符（\"）も区切りとして扱う
        sep = r"\\?[\"']?[ \t　]*(?:[（(][^）)\n]{0,12}[）)])?[ \t　]*(?:[:：=＝]|=>)[ \t　]*(?:\\?[\"'`「『])?|\t+"
        pats = []
        if ascii_l:
            pats.append(re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z0-9]+[_.\-])*(?:" + alt(ascii_l) + r")(?![A-Za-z0-9])"
                                   + "(?:" + sep + ")" + r"(?P<v>" + value + ")", re.I))
            pats.append(re.compile(r"<(?:[\w.\-]+:)?(?:" + alt(ascii_l) + r")(?:\s[^>]*)?>\s*(?P<v>[^<\r\n]{1,200}?)\s*</", re.I))
        if ja_l:
            pats.append(re.compile(r"(?:" + alt(ja_l) + r")" + "(?:" + sep + ")" + r"(?P<v>" + value + ")"))

        # v1.4.0: 項目名がどれも本文に現れないルールは正規表現を走らせない（大きなログで全ルール×全位置の照合を避ける）
        keys = {re.split(r"[\s_\-]", lbl.lower())[0] for lbl in r.labels if lbl.strip()}

        def run(text, pats=pats, r=r, keys=keys):
            low = text.lower()
            if not any(k in low for k in keys):
                return
            for rx in pats:
                for m in rx.finditer(text):
                    s, e = m.span("v")
                    v = text[s:e]
                    # 末尾の「\」は JSON 等のエスケープ（\"）の一部のため値に含めない（置換で構文が壊れるのを防ぐ）
                    stripped = v.rstrip(" \t　。．.、,\\")
                    e = s + len(stripped)
                    lead = len(stripped) - len(stripped.lstrip(" \t　"))
                    s += lead
                    val = text[s:e]
                    if not val or _PLACEHOLDER.match(val) or norm_label(val) in self._label_set():
                        continue
                    if r.category == "PERSON" and not plausible_person(val):
                        continue
                    if r.category == "USER_ID" and val.lower() in GENERIC_USERS:
                        continue  # v1.4.0: root・admin 等の一般的なユーザー名は機密ではない（ログの USER=root 等）
                    if get_category(r.category).is_credential and _UNIX_DIR.match(val):
                        continue  # v1.4.0: 「PWD=/home/…」は作業ディレクトリ（パスはファイルパスのルールで検出）
                    yield s, e, r.category, r.confidence
        return run

    def _label_set(self) -> set:
        if not hasattr(self, "_lblset"):
            self._lblset = {l for l, _ in self._ctx_labels}
        return self._lblset

    # ------------------------------------------------------------------
    def context_category(self, labels: list[str]) -> Optional[Rule]:
        """列見出し・キー名などの項目名ヒントから分類ルールを推定する（同じ見出しの結果は再利用）。"""
        key = tuple(labels)
        cache = self.__dict__.setdefault("_ctx_cache", {})
        if key in cache:
            return cache[key]
        r = self._context_category(labels)
        if len(cache) < 50_000:
            cache[key] = r
        return r

    def _context_category(self, labels: list[str]) -> Optional[Rule]:
        for raw in labels:
            ctx = norm_label(raw)
            if not ctx or len(ctx) > 40:
                continue
            # 3桁以上の数字を含むものは項目名ではなく値（例: マスキング後の隣のセル「顧客001」、ID「CUST-100000」）
            if _DIGITS3.search(ctx):
                continue
            tokens = set(re.split(r"[_\-.\s/]+", ctx))
            for lbl, rule in self._ctx_labels:
                if not lbl:
                    continue
                if lbl.isascii():
                    if ctx == lbl or lbl in tokens or ctx.replace("_", "") == lbl.replace("_", ""):
                        return rule
                elif ctx == lbl or ctx.endswith(lbl) or ctx.startswith(lbl):
                    return rule
        return None

    def is_excluded(self, text: str) -> bool:
        n = norm(text)
        if n in self._excl_plain:
            return True
        return any(rx.search(text.strip()) for rx in self._excl_re)

    def detect_segment(self, seg: Segment, file: str, skip: Optional[set] = None,
                       pre: Optional[list] = None) -> list[Finding]:
        """skip: 一括照合済みのルールID（ここでは実行しない） / pre: 一括照合で得た候補。"""
        text = seg.text
        if not text or not text.strip():
            return []
        cands: list[Candidate] = list(pre) if pre else []
        ctx_ok: set = set()
        if self._ctx_key_rx is not None:
            low = text.lower()
            pos = 0
            seen_keys: set = set()
            while len(seen_keys) < len(self._ctx_keys):  # 重なる語も拾うため、一致位置から1文字ずつ進めて探す
                m = self._ctx_key_rx.search(low, pos)
                if not m:
                    break
                p = m.start()
                for L in self._ctx_key_lens:
                    k = low[p:p + L]
                    if k in self._ctx_keys and k not in seen_keys:
                        seen_keys.add(k)
                        ctx_ok |= self._ctx_keys[k]
                pos = p + 1
        for (r, fn), method in zip(self._compiled, self._methods):
            if r.type == "context" and r.id not in ctx_ok:
                continue
            if skip and r.id in skip:
                continue
            try:
                for s, e, cat, conf in fn(text):
                    cands.append(Candidate(s, e, cat, r, method, conf))
            except Exception:  # 1ルールの失敗で全体を止めない（内容はログに出さない）
                log.exception("検出ルールの実行に失敗しました: %s", r.id)
        # 項目名ヒント（CSV列見出し・Excel見出し・JSONキー等）による値全体の検出
        if seg.context:
            r = self.context_category(seg.context)
            if r is not None:
                stripped = text.strip()
                if stripped and len(stripped) <= 300 and not _PLACEHOLDER.match(stripped) \
                        and norm_label(stripped) not in self._label_set() \
                        and (r.category != "PERSON" or plausible_person(stripped)):
                    s = text.index(stripped)
                    cands.append(Candidate(s, s + len(stripped), r.category, r, DetectMethod.CONTEXT,
                                           min(0.99, r.confidence)))
        return self._resolve(cands, seg, file)

    def _resolve(self, cands: list[Candidate], seg: Segment, file: str) -> list[Finding]:
        p = self.profile
        cands = [c for c in cands if c.confidence >= p.min_confidence]
        cands.sort(key=lambda c: (-c.priority, -c.confidence, -(c.end - c.start), c.start))
        accepted: list[Candidate] = []
        taken = SpanSet()  # v1.4.0: 重なり判定を二分探索に（ログ等で候補が数千件ある場合の O(n²) を解消）
        for c in cands:
            if taken.overlaps(c.start, c.end):
                continue
            if self.is_excluded(seg.text[c.start:c.end]):
                continue
            accepted.append(c)
            taken.add(c.start, c.end)
        accepted.sort(key=lambda c: c.start)
        out = []
        for c in accepted:
            cat = get_category(c.category)
            f = Finding(segment_id=seg.id, start=c.start, end=c.end, text=seg.text[c.start:c.end],
                        category=c.category, rule_id=c.rule.id, detect_method=c.method,
                        confidence=round(c.confidence, 2), risk=cat.risk, file=file, location=seg.location)
            if c.confidence < p.review_below or not seg.maskable:
                f.status = Status.NEEDS_REVIEW
            if not seg.maskable:
                f.note = "この要素は自動マスキングできません（手動確認が必要）"
            out.append(f)
        return out

    BATCH_MIN_SEGMENTS = 200
    _SEP = "\n\x00\n"  # 要素の区切り（組み込みの正規表現は改行・NUL をまたがない）

    def detect(self, segments: Iterable[Segment], file: str) -> list[Finding]:
        segs = list(segments)
        out: list[Finding] = []
        if len(segs) < self.BATCH_MIN_SEGMENTS or not self._batchable:
            for seg in segs:
                out.extend(self.detect_segment(seg, file))
            return out
        # v1.4.0: 要素（セル）が多いファイルは、組み込みの正規表現を全要素の連結文字列に1回ずつ適用し、
        # 一致を各要素へ戻す（要素ごと×ルールごとの呼び出しが数十万回になるのを避ける）。
        # 要素の境目をまたぐ一致は捨て、キーワード条件は要素ごとに確認するため、結果は要素ごとの照合と同じ。
        import bisect
        starts, parts, pos = [], [], 0
        for seg in segs:
            starts.append(pos)
            parts.append(seg.text)
            pos += len(seg.text) + len(self._SEP)
        joined = self._SEP.join(parts)
        lows: dict[int, str] = {}
        pre: dict[int, list] = {}
        rules = {r.id: (r, m) for (r, _), m in zip(self._compiled, self._methods)}
        joined_low = None
        for rid, (fn, kws) in self._batchable.items():
            if rid not in rules:
                continue
            r, method = rules[rid]
            if kws:
                if joined_low is None:
                    joined_low = joined.lower()
                if not any(k in joined_low for k in kws):
                    continue
            for s, e, cat, conf in fn(joined):
                i = bisect.bisect_right(starts, s) - 1
                base = starts[i]
                if e > base + len(parts[i]):
                    continue  # 要素の境目をまたぐ
                if kws:
                    low = lows.get(i)
                    if low is None:
                        low = lows[i] = parts[i].lower()
                    if not any(k in low for k in kws):
                        continue
                pre.setdefault(i, []).append(Candidate(s - base, e - base, cat, r, method, conf))
        skip = set(self._batchable)
        for i, seg in enumerate(segs):
            out.extend(self.detect_segment(seg, file, skip=skip, pre=pre.get(i)))
        return out


def _make_validator(spec: str):
    if not spec:
        return None
    m = re.fullmatch(r"entropy>=([\d.]+)", spec)
    if m:
        from .validators import entropy
        th = float(m.group(1))
        return lambda t: entropy(t) >= th
    return VALIDATORS.get(spec)


_DIGITS3 = re.compile(r"\d{3,}")


class LargeDictMatcher:
    """数千〜数百万語の辞書を、長さ別の集合照合で検索する（正規表現の巨大化を避ける）。"""

    def __init__(self, words):
        self.words = {w.lower() for w in words if len(w) >= 2}
        self.lengths = sorted({len(w) for w in self.words}, reverse=True)

    def find(self, text: str):
        low = text.lower()
        if len(low) != len(text):
            low = text
        n, i = len(text), 0
        while i < n:
            hit = 0
            for L in self.lengths:
                if i + L <= n and low[i:i + L] in self.words:
                    w = text[i:i + L]
                    # 英数字語は単語の途中に一致させない
                    if w[0].isascii() and w[0].isalnum() and i > 0 and text[i - 1].isascii() and text[i - 1].isalnum():
                        continue
                    if w[-1].isascii() and w[-1].isalnum() and i + L < n and text[i + L].isascii() and text[i + L].isalnum():
                        continue
                    hit = L
                    break
            if hit:
                yield i, i + hit
                i += hit
            else:
                i += 1


class TermIndex:
    """多数の語（数千〜数万）を1回の走査で探す。先頭文字ごとに候補の長さを持ち、最左最長一致で返す。

    find_all_occurrences を語の数だけ繰り返す方式（セル数×語数）は大きな表で極端に遅くなるため、
    同一文字列の伝播ではこちらを使う。照合規則（大文字小文字の無視・英数字語の途中一致禁止）は同じ。
    """

    def __init__(self, terms):
        self.map: dict[str, object] = {}
        self.first: dict[str, list[int]] = {}
        for key, val in terms:
            if len(key) < 2:
                continue
            k = key.lower() if len(key.lower()) == len(key) else key
            if k in self.map:
                continue
            self.map[k] = val
            self.first.setdefault(k[0], set()).add(len(k))
        self.first = {c: sorted(ls, reverse=True) for c, ls in self.first.items()}

    def __bool__(self) -> bool:
        return bool(self.map)

    def find(self, text: str):
        low = text.lower()
        if len(low) != len(text):
            low = text
        n, i, first, mp = len(text), 0, self.first, self.map
        while i < n:
            lens = first.get(low[i])
            hit = 0
            if lens:
                for L in lens:
                    if i + L > n:
                        continue
                    k = low[i:i + L]
                    if k not in mp:
                        continue
                    if text[i].isascii() and text[i].isalnum() and i > 0 and text[i - 1].isascii() and text[i - 1].isalnum():
                        continue
                    e = i + L
                    if text[e - 1].isascii() and text[e - 1].isalnum() and e < n and text[e].isascii() and text[e].isalnum():
                        continue
                    hit = L
                    yield i, e, mp[k]
                    break
            i += hit or 1


def plausible_person(val: str) -> bool:
    """項目名「name」等で取れた値が氏名らしいか（識別子・URL等を除外）。"""
    v = val.strip()
    if any(ord(c) > 0x2E7F for c in v):
        return len(v) <= 30
    if re.fullmatch(r"[A-Z][a-zA-Z'\-]+(?:[ .]+[A-Z][a-zA-Z'\-]*\.?){0,3}", v):
        return True
    if re.fullmatch(r"[a-z]+[._][a-z]+", v):  # taro.yamada 形式（アカウント名＝氏名）
        return True
    return False


def _pick_group(m: re.Match, group) -> tuple[Optional[int], Optional[int]]:
    if group == "any":
        for i in range(1, (m.re.groups or 0) + 1):
            if m.group(i) is not None:
                return m.span(i)
        return m.span(0)
    g = int(group or 0)
    if g and m.group(g) is None:
        return None, None
    return m.span(g)


def find_all_occurrences(text: str, needle: str) -> list[tuple[int, int]]:
    """同一文字列伝播用。大文字小文字を区別せずに全出現位置を返す。"""
    if not needle or len(needle) < 2:
        return []
    out = []
    low, n = text.lower(), needle.lower()
    if len(low) != len(text):
        low, n = text, needle
    ascii_edges = (needle[0].isascii() and needle[0].isalnum(), needle[-1].isascii() and needle[-1].isalnum())
    i = low.find(n)
    while i >= 0:
        j = i + len(needle)
        ok = True
        # 英数字の語は単語の途中に一致させない（例: "sa" が "sales" に一致しない）
        if ascii_edges[0] and i > 0 and text[i - 1].isascii() and text[i - 1].isalnum():
            ok = False
        if ascii_edges[1] and j < len(text) and text[j].isascii() and text[j].isalnum():
            ok = False
        if ok:
            out.append((i, j))
        i = low.find(n, j if ok else i + 1)
    return out
