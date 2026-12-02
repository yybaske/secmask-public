"""処理単位（ジョブ）の制御：ファイル収集 → 検出 → 確認・修正 → マスキング → 再検証。

GUI・CLI・テストはすべてこのクラスを通して処理を行う（画面処理と業務処理の分離）。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Callable, Iterable, Optional

from .core.categories import get_category
from .core.config import ConfigStore, Rule
from .core.engine import DetectionEngine, SpanSet, TermIndex, find_all_occurrences, norm
from .core.masking import Masker, PseudonymMap, apply_to_text, corp_core
from .core.models import (DetectMethod, FileJob, Finding, Issue, Location, Method, Risk, Segment,
                          Status)
from .core.safety import UnsafeFileError, safe_output_path
from .core.detectors import nlp
from .handlers.base import HandlerContext
from .handlers.registry import handler_for, unsupported_reason

log = logging.getLogger(__name__)

Progress = Optional[Callable[[int, int, str], None]]
Cancel = Optional[Callable[[], bool]]


class CancelledError(Exception):
    pass


def _pack_segments(segs, size: int = 2500):
    """要素の文字列を区切り（空行）でつなぎ、約 size 文字ずつのまとまりにする。

    戻り値: [(まとまりの文字列, [(segment, 開始位置, 終了位置), ...]), ...]
    1要素が size を超える場合はその要素だけで1つのまとまりにする。
    """
    out, buf, spans, n = [], [], [], 0
    for seg in segs:
        t = seg.text
        if buf and n + len(t) + 2 > size:
            out.append(("".join(buf), spans))
            buf, spans, n = [], [], 0
        if buf:
            buf.append("\n\n")
            n += 2
        spans.append((seg, n, n + len(t)))
        buf.append(t)
        n += len(t)
    if buf:
        out.append(("".join(buf), spans))
    return out


class MaskJob:
    def __init__(self, store: ConfigStore, profile_id: str = "external", ocr: Optional[bool] = None,
                 tesseract_cmd: str = ""):
        self.store = store
        self.profile = store.profile(profile_id)
        ocr_on = self.profile.ocr if ocr is None else ocr
        self.ctx = HandlerContext(ocr_enabled=ocr_on, tesseract_cmd=tesseract_cmd)
        self.files: list[FileJob] = []
        self.skipped: list[Issue] = []
        self.job_issues: list[Issue] = []
        self.pseudonyms = PseudonymMap()
        self.manual_terms: list[tuple[str, str]] = []
        self.output_dir = ""
        self.scanned = False
        self.llm = None              # LLMバックエンド（一次検出。設定で有効な場合のみ）
        self.llm_error = ""
        # v1.4.0: クラウドAI（Amazon Bedrock）
        self.llm2 = None             # 追加検査バックエンド（AWS高精度モードのみ）
        self.local_llm = None        # AWS 送信禁止の文書をローカルAIで確認する場合のバックエンド
        self.ai_mode = "off"
        self.aws_consent = False     # 今回の送信内容を利用者が確認・許可したか（GUI の確認画面 / CLI の --allow-aws）
        self.ai_pending = False      # ルール検出だけ終わり、クラウドAIの確認が送信許可待ち
        self.deep_scan: Optional[bool] = None  # このジョブだけ詳細検査（None は設定に従う）
        self.meter = None            # 使用量・推定料金（core/usage.UsageMeter）
        self._ai_failed = ""         # AI が使えなくなった理由（以降のファイルは「AI検査未完了」とする）
        # v1.5.0: 処理履歴（ダッシュボード）
        from .core.detectors.llm import CallLog
        self.job_id = ""
        self.scan_started = ""
        self.ai_calls = CallLog()    # AI 呼び出しの記録（モデル・処理時間・成否のみ）
        self._ai_fb: dict = {}       # (ファイル, モデル) → {"dict": n, "fp": n}
        self.history_error = ""      # 履歴の保存に失敗した場合の通知文
        self._history_purged = False
        self.ai_terms: list[tuple[str, str, str]] = []           # AI指摘のうち辞書登録候補にしたもの
        self.ai_false_positives: list[tuple[str, str, str]] = []  # AI指摘のうち誤検出として報告したもの

    # ------------------------------------------------------------ 入力
    def add_paths(self, paths: Iterable[str]) -> list[Issue]:
        warnings = []
        known = {os.path.abspath(f.path) for f in self.files}
        for p in paths:
            p = os.path.abspath(p)
            targets = []
            if os.path.isdir(p):
                for root, dirs, files in os.walk(p):
                    dirs[:] = [d for d in dirs if not d.startswith(".") and d != "masked_output"]
                    targets += [os.path.join(root, f) for f in sorted(files) if not f.startswith(("~$", "."))]
            elif os.path.isfile(p):
                targets.append(p)
            for t in targets:
                if t in known:
                    continue
                if handler_for(t) is None:
                    w = Issue(os.path.basename(t), "警告", unsupported_reason(t))
                    warnings.append(w)
                    self.skipped.append(w)
                    continue
                known.add(t)
                self.files.append(FileJob(path=t, display_name=os.path.basename(t),
                                          fmt=Path(t).suffix.lower().lstrip(".")))
        return warnings

    def remove_file(self, path: str) -> None:
        self.files = [f for f in self.files if f.path != path]

    def set_profile(self, profile_id: str) -> None:
        self.profile = self.store.profile(profile_id)
        self.ctx.ocr_enabled = self.profile.ocr

    def engine(self) -> DetectionEngine:
        extra = []
        if self.manual_terms:
            by_cat: dict[str, list[str]] = {}
            for t, c in self.manual_terms:
                by_cat.setdefault(c, []).append(t)
            for c, words in by_cat.items():
                extra.append(Rule(id=f"manual:{c}", name="手動追加", category=c, type="dictionary",
                                  entries=words, confidence=1.0, detect_method=DetectMethod.MANUAL.value))
        return DetectionEngine(self.store, self.profile, extra)

    # ------------------------------------------------------------ 検出
    def scan(self, progress: Progress = None, cancel: Cancel = None) -> None:
        import datetime as _dt
        import uuid
        from .core.detectors.llm import CallLog
        self.job_id = uuid.uuid4().hex     # 検出のたびに新しいジョブ（同じジョブの再保存は同じIDで上書き）
        self.scan_started = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.ai_calls = CallLog()
        self._ai_fb = {}
        eng = self.engine()
        self.job_issues = []
        if eng.nlp_requested and not nlp.available():
            self.job_issues.append(Issue("（全体）", "情報",
                                         "ローカルNLPモデル（GiNZA等）は未導入のため、規則ベースの固有表現抽出のみで検出しました"))
        self._init_llm()
        total = len(self.files)
        for i, fj in enumerate(self.files):
            if cancel and cancel():
                raise CancelledError()
            if progress:
                progress(i, total, fj.display_name)
            self._scan_file(fj, eng)
            if fj.status != Status.FAILED and not self.ai_pending:
                self._ai_for_file(fj, eng, progress, cancel, (i, total))
        self.propagate()
        self.recompute()
        self.assess_risk()
        self.scanned = True
        self.record_history("scan")
        if progress:
            progress(total, total, "")

    def _scan_file(self, fj: FileJob, eng: DetectionEngine) -> None:
        fj.segments, fj.findings, fj.issues, fj.residual = [], [], [], []
        fj.output_path, fj.error, fj.doc_state = "", "", None
        fj.applied = False
        handler = handler_for(fj.path)
        try:
            handler.extract(fj, self.ctx)
        except UnsafeFileError as e:
            fj.status, fj.error = Status.FAILED, str(e)
            fj.segments = []
            return
        except Exception as e:
            log.exception("ファイル解析に失敗しました")
            fj.status, fj.error = Status.FAILED, f"ファイルを解析できませんでした（{type(e).__name__}）"
            fj.segments = []
            return
        # ファイル名に含まれる機密情報（要件11）
        stem = Path(fj.path).stem
        fj.segments.append(Segment(text=stem, kind="filename",
                                   location=Location(file=fj.display_name, element="ファイル名")))
        fj.findings = eng.detect(fj.segments, fj.display_name)
        segmap = fj.segment_map()
        for f in fj.findings:
            seg = segmap[f.segment_id]
            if seg.kind in ("text", "group") and handler.locate is not None:
                f.location = handler.locate(seg, f.start)
        self._update_scan_status(fj)

    # ------------------------------------------------------------ AI（ローカル / クラウド）・リスク
    def _ai_label(self, cloud: bool) -> str:
        return "クラウドAI" if cloud else "ローカルAI"

    def _init_llm(self) -> None:
        """AI バックエンドを準備する。

        - ローカルAI: 従来どおり（make_backend(settings)）
        - クラウドAI: 送信許可（設定）と今回の送信確認（aws_consent）の両方がそろった場合だけ接続する。
          送信確認がまだなら ai_pending=True とし、ルール検出だけを行う（通信しない）。
        """
        from .core.detectors import llm
        from .core.usage import UsageMeter
        self.llm = self.llm2 = self.local_llm = None
        self.llm_error, self._ai_failed, self.ai_pending, self.meter = "", "", False, None
        settings = self.store.settings
        self.ai_mode = mode = llm.ai_mode(settings)
        if mode not in llm.AWS_MODES:
            try:
                self.llm = llm.make_backend(settings)
                if self.llm is not None:
                    self.llm = llm.InstrumentedBackend(self.llm, self.ai_calls, "local")
            except llm.LLMError as e:
                self.llm_error = self._ai_failed = str(e)
                self.job_issues.append(Issue("（全体）", "警告", f"ローカルAIを利用できません: {e}（ルールのみで検出しました）"))
            return
        if not llm.external_send_allowed(settings):
            self.llm_error = "AWS への文書の送信が許可されていません"
            self.job_issues.append(Issue("（全体）", "警告", "利用モードはクラウドAIですが、設定で AWS への送信が許可されていないため、"
                                         "クラウドAIは使わずに検出しました（設定の「AI連携」で変更できます）"))
            self._ai_failed = self.llm_error
            return
        if self.profile.id in (settings.get("llm", {}).get("bedrock", {}).get("blocked_profiles") or []):
            self.job_issues.append(Issue("（全体）", "情報", f"用途「{self.profile.name}」では AWS を使わない設定のため、クラウドAIは使っていません"))
            self._try_local_only()
            return
        if not self.aws_consent:
            self.ai_pending = True  # 送信内容の確認待ち（GUI は確認画面を出し、許可されたら run_ai を呼ぶ）
            return
        self.meter = UsageMeter(settings, self.store.dir)
        self.meter.start_job()
        try:
            self.llm = llm.InstrumentedBackend(llm.make_backend(settings, "primary", meter=self.meter), self.ai_calls, "cloud")
            if mode == "aws_precise":
                self.llm2 = llm.InstrumentedBackend(llm.make_backend(settings, "secondary", meter=self.meter),
                                                    self.ai_calls, "cloud")
        except llm.LLMError as e:
            self.llm = self.llm2 = None
            self.llm_error = self._ai_failed = str(e)
            self.job_issues.append(Issue("（全体）", "警告", f"クラウドAI（Amazon Bedrock）を利用できません: {e}"
                                         "（ルールによる検出は完了しています。AIでの確認は未完了です）"))

    def _try_local_only(self) -> None:
        from .core.detectors import llm
        cfg = self.store.settings.get("llm", {})
        if not cfg.get("bedrock", {}).get("local_for_blocked", True):
            return
        if cfg.get("backend") == "ollama" and not cfg.get("ollama_model"):
            return
        if cfg.get("backend") != "ollama" and not cfg.get("model_path"):
            return
        try:
            self.local_llm = llm.InstrumentedBackend(llm.make_local_backend(self.store.settings), self.ai_calls, "local")
        except llm.LLMError:
            self.local_llm = None

    def run_ai(self, progress: Progress = None, cancel: Cancel = None) -> None:
        """送信内容の確認後に、クラウドAIの確認だけを行う（ルール検出の結果は維持して追加・統合する）。"""
        self.aws_consent = True
        eng = self.engine()
        self._init_llm()
        total = len(self.files)
        for i, fj in enumerate(self.files):
            if fj.status == Status.FAILED:
                continue
            if cancel and cancel():
                raise CancelledError()
            self._ai_for_file(fj, eng, progress, cancel, (i, total))
        self.propagate()
        self.recompute()
        self.assess_risk()
        self.record_history("scan")
        if progress:
            progress(total, total, "")

    def decline_ai(self) -> None:
        """送信確認で「送信しない」を選んだ場合。ルール検出の結果だけで進める。"""
        self.ai_pending = False
        for fj in self.files:
            if fj.status != Status.FAILED:
                fj.ai_status, fj.ai_detail = "対象外", "利用者が AWS への送信を行わないことを選択"
                fj.issues.append(Issue(fj.display_name, "情報", "クラウドAIでの確認は行っていません（送信しないことを選択）。ルールによる検出結果のみです"))
        self.record_history("scan")

    def aws_blocked_reason(self, fj: FileJob) -> str:
        """AWS へ送ってはいけない文書か（機密区分の表示・ファイル名・用途で判定）。"""
        b = self.store.settings.get("llm", {}).get("bedrock", {})
        if self.profile.id in (b.get("blocked_profiles") or []):
            return f"用途「{self.profile.name}」は AWS 送信禁止"
        for m in b.get("blocked_markers") or []:
            if m and any(m in s.text for s in fj.segments):
                return f"文書に「{m}」の表示がある"
        return ""

    def _redacted_batches(self, fj: FileJob):
        """AI に渡す区間。クラウドへ送る場合は、ルールで検出済みの認証情報（設定により検出済みすべて）を
        同じ長さの伏せ字に置き換えてから送る（位置はそのまま対応する）。"""
        segs = [s for s in fj.segments if s.kind != "filename" and len(s.text.strip()) >= 4]
        batches = _pack_segments(segs)
        mode = self.store.settings.get("llm", {}).get("bedrock", {}).get("redact_before_send", "credentials")
        if mode == "none":
            return [(t, t, spans) for t, spans in batches]
        by_seg: dict[int, list[Finding]] = {}
        for f in fj.findings:
            if f.selected and (mode == "detected" or get_category(f.category).is_credential):
                by_seg.setdefault(f.segment_id, []).append(f)
        out = []
        for text, spans in batches:
            chars = list(text)
            for seg, a, b in spans:
                for f in by_seg.get(seg.id, []):
                    for k in range(a + f.start, min(a + f.end, b)):
                        if chars[k] not in "\r\n":
                            chars[k] = "■"
            out.append(("".join(chars), text, spans))
        return out

    def aws_send_preview(self) -> list[dict]:
        """送信確認画面用：ファイルごとの送信文字数・概算トークン数・推定料金・送信する文字列の冒頭。"""
        from .core.detectors import llm
        from .core.usage import UsageMeter, estimate_tokens
        settings = self.store.settings
        mode = llm.ai_mode(settings)
        meter = UsageMeter(settings, self.store.dir)
        b = settings.get("llm", {}).get("bedrock", {})
        m1 = b.get("secondary_model") if mode == "aws_claude" else b.get("primary_model")
        m2 = b.get("secondary_model") if mode == "aws_precise" else ""
        rows = []
        for fj in self.files:
            if fj.status == Status.FAILED:
                continue
            blocked = self.aws_blocked_reason(fj)
            batches = [] if blocked else self._redacted_batches(fj)
            chars = sum(len(t) for t, _, _ in batches)
            sys_tok = estimate_tokens(llm.DETECT_SYSTEM)
            tok = sum(estimate_tokens(t) for t, _, _ in batches) + sys_tok * len(batches)
            out_tok = 400 * len(batches)
            cost1 = meter.jpy(meter.cost_usd(m1, tok, out_tok)) if batches else 0.0
            cost2 = meter.jpy(meter.cost_usd(m2, tok * 1.2, out_tok)) if (batches and m2) else 0.0
            sample = "\n\n".join(t for t, _, _ in batches)[:1500]
            rows.append({"file": fj.display_name, "blocked": blocked, "chars": chars, "batches": len(batches),
                         "tokens": tok, "cost_jpy": cost1, "cost_max_jpy": cost1 + cost2, "sample": sample})
        return rows

    def _ai_for_file(self, fj: FileJob, eng: DetectionEngine, progress: Progress, cancel: Cancel, step) -> None:
        if self._ai_failed:
            self._ai_incomplete(fj, f"AIを利用できないため確認していません（{self._ai_failed}）")
            self._update_scan_status(fj)
            return
        cloud = self.ai_mode in ("aws_standard", "aws_precise", "aws_claude")
        if self.llm is None and not (cloud and self.local_llm is not None):
            return
        if progress:
            progress(step[0], step[1], f"{fj.display_name}（{self._ai_label(cloud)}で確認中）")
        self._llm_file(fj, eng, progress, cancel, step)

    def _ai_incomplete(self, fj: FileJob, reason: str) -> None:
        fj.ai_status, fj.ai_detail = "未完了", reason
        fj.issues.append(Issue(fj.display_name, "要確認", f"AI検査未完了：{reason}（ルールによる検出結果は有効です。"
                                                      "AIでの確認は完了していないため、内容を目視で確認してください）"))

    def _escalation_reasons(self, b: dict, text: str, items: list, spans, fj: FileJob, sampled: bool) -> list[str]:
        """追加検査（Claude 等）を行う理由。一次検出の確信度が高いことだけを理由に省略はしない。"""
        reasons = []
        deep = self.deep_scan if self.deep_scan is not None else b.get("deep_scan", False)
        if deep:
            reasons.append("詳細検査")
        if b.get("escalate_ambiguous", True) and any(c < float(b.get("ambiguous_below", 0.7)) for *_, c in items):
            reasons.append("一次検出に曖昧な候補")
        if b.get("escalate_high_risk", True):
            seg_ids = {seg.id for seg, _, _ in spans}
            if any(f.segment_id in seg_ids and f.risk.is_high for f in fj.findings) or \
                    any(get_category(cat).risk.is_high for _, _, cat, _, _ in items):
                reasons.append("高リスクの情報を含む")
        kws = [k for k in (b.get("escalate_keywords") or []) if k and k in text]
        if kws:
            reasons.append("指定語を含む")
        if sampled:
            reasons.append("見落とし評価の抽出検査")
        return reasons

    def _llm_file(self, fj: FileJob, eng: DetectionEngine, progress: Progress = None, cancel: Cancel = None,
                  step: tuple = (0, 1)) -> None:
        """AI による見落としの指摘とリスク評価（ルール検出の結果に追加・統合するだけで、削除・変更はしない）。

        軽量化と操作性のため:
          - 要素（セル・図形・段落）ごとに AI を呼ばず、約2,500文字ずつまとめて1回で問い合わせる
          - まとまりごとに進み具合を表示し、「中止する」はまとまりの間で効く
          - 1ファイルあたりの上限時間（既定5分）を超えたら AI 確認を打ち切る（ルールによる検出結果はそのまま）
          - 接続できない・応答が時間切れ・推定料金の上限に達した場合は、残りの問い合わせをせずに打ち切る
        打ち切った場合・応答を解析できない区間があった場合は「AI検査未完了（要確認）」とし、完了と表示しない。
        クラウドAI（v1.4.0）: 一次検出（Nova 等）→ 条件に応じて追加検査（Claude 等）。送信前に認証情報を伏せ字化。
        """
        import random as _random
        import time as _time
        from .core.detectors import llm
        cfg = self.store.settings.get("llm", {})
        b = cfg.get("bedrock", {})
        cloud = self.ai_mode in llm.AWS_MODES
        backend, backend2 = self.llm, self.llm2
        if cloud:
            blocked = self.aws_blocked_reason(fj)
            if blocked:
                if self.local_llm is None:
                    self._try_local_only()
                if self.local_llm is not None:
                    backend, backend2, cloud = self.local_llm, None, False
                    fj.issues.append(Issue(fj.display_name, "情報", f"{blocked}ため、AWS へは送信せずローカルAIで確認しました"))
                else:
                    fj.ai_status, fj.ai_detail = "対象外", f"{blocked}ため AWS へ送信していません"
                    fj.issues.append(Issue(fj.display_name, "要確認", f"{blocked}ため、クラウドAIでの確認は行っていません"
                                                                   "（ルールによる検出結果のみです）"))
                    self._update_scan_status(fj)
                    return
            if backend is None:
                return
            if self.meter is not None:
                self.meter.start_file(fj.display_name)
        label = self._ai_label(cloud)
        method = DetectMethod.CLOUD_LLM if cloud else DetectMethod.LLM
        cats = set(b.get("categories") or []) if cloud else None
        budget = float(cfg.get("max_seconds_per_file", 300))
        t0 = _time.monotonic()
        i, total = step
        sampled = cloud and backend2 is not None and _random.random() < float(b.get("sample_rate", 0.0))

        def tick(msg: str):
            if cancel and cancel():
                raise CancelledError()
            if progress:
                progress(i, total, f"{fj.display_name}（{label}で確認中：{msg}）")

        def stop(reason: str):
            self._ai_incomplete(fj, f"{label}の確認を途中で終了しました：{reason}")

        added, chunks, failed = 0, 0, 0
        escalated, esc_reasons = 0, set()
        incomplete = False
        try:
            if cfg.get("detect", True):
                batches = self._redacted_batches(fj) if cloud else [(t, t, sp) for t, sp in _pack_segments(
                    [s for s in fj.segments if s.kind != "filename" and len(s.text.strip()) >= 4])]
                by_seg: dict[int, list[Finding]] = {}
                for f in fj.findings:
                    by_seg.setdefault(f.segment_id, []).append(f)

                def merge(items, stage: str, be=None) -> int:
                    model = llm.backend_model_name(be) if be is not None else ""
                    st = fj.ai_models.setdefault(model, {"kind": "cloud" if cloud else "local", "candidates": 0})
                    st["candidates"] += len(items)  # 原文に実在した候補（ルールと重なるものを含む）
                    n = 0
                    for s, e, cat, reason, conf in items:
                        hit = next(((seg, a) for seg, a, bb in spans if a <= s and e <= bb), None)
                        if hit is None:
                            continue  # 要素の境目をまたぐ候補は採用しない
                        seg, a = hit
                        s2, e2 = s - a, e - a
                        existing = by_seg.setdefault(seg.id, [])
                        if any(s2 < x.end and x.start < e2 for x in existing) or eng.is_excluded(seg.text[s2:e2]):
                            continue
                        c = get_category(cat)
                        who = f"{label}（{stage}）" if cloud else label
                        note = f"{who}の指摘: {reason}" if reason else f"{who}の指摘"
                        nf = Finding(segment_id=seg.id, start=s2, end=e2, text=seg.text[s2:e2], category=cat,
                                     rule_id="llm" if not cloud else f"bedrock:{stage}", detect_method=method,
                                     confidence=0.55 if not cloud else round(min(0.9, max(0.3, conf * 0.9)), 2),
                                     risk=c.risk, file=fj.display_name, location=seg.location,
                                     status=Status.NEEDS_REVIEW, note=note, model=model)
                        existing.append(nf)
                        fj.findings.append(nf)
                        n += 1
                    return n

                for k, (send, orig, spans) in enumerate(batches):
                    tick(f"{k + 1}/{len(batches)}")
                    if _time.monotonic() - t0 > budget:
                        stop(f"上限時間（{int(budget)}秒）に達したため、{len(batches)} 区間中 {k} 区間まで確認")
                        incomplete = True
                        break
                    system = llm.DETECT_SYSTEM
                    r1 = llm.detect_ex(backend, send, chunk_chars=len(send) + 1, system=system, categories=cats)
                    chunks += r1.chunks
                    failed += r1.failed
                    stage1 = "追加検査モデル" if self.ai_mode == "aws_claude" else "一次検出"
                    added += merge(r1.items, stage1, backend)
                    if backend2 is not None:
                        reasons = self._escalation_reasons(b, send, r1.items, spans, fj, sampled)
                        if reasons:
                            tick(f"{k + 1}/{len(batches)} 追加検査")
                            ref = [(send[s:e], c) for s, e, c, _, _ in r1.items]
                            r2 = llm.detect_ex(backend2, send, chunk_chars=len(send) + 1, system=llm.REVIEW_SYSTEM,
                                               reference=ref, categories=cats)
                            chunks += r2.chunks
                            failed += r2.failed
                            added += merge(r2.items, "追加検査", backend2)
                            escalated += 1
                            esc_reasons.update(reasons)
                if added:
                    order = {s.id: n for n, s in enumerate(fj.segments)}
                    fj.findings.sort(key=lambda f: (order.get(f.segment_id, 0), f.start))
                if failed and not incomplete:
                    stop(f"AIの応答を解析できない区間がありました（{chunks} 区間中 {failed} 区間）")
                    incomplete = True
            if cfg.get("assess", True) and not incomplete:
                tick("リスク評価")
                if _time.monotonic() - t0 > budget:
                    fj.issues.append(Issue(fj.display_name, "情報", f"{label}の確認を途中で終了しました：上限時間に達したため、リスク評価は行っていません"))
                else:
                    excerpt = "\n".join(t for t, _, _ in (self._redacted_batches(fj) if cloud else
                                                         [(s.text, None, None) for s in fj.segments if s.kind != "filename"]))[:4000]
                    counts: dict[str, int] = {}
                    for f in fj.findings:
                        counts[f.category] = counts.get(f.category, 0) + 1
                    fj.ai_assessment = llm.assess(backend, excerpt, counts)
            if not incomplete:
                fj.ai_status = "完了"
                extra = f"・追加検査 {escalated} 区間（{'、'.join(sorted(esc_reasons))}）" if escalated else ""
                fj.ai_detail = f"{label}で確認済み（指摘 {added} 件{extra}）" if added else f"{label}で確認済み（指摘なし{extra}）"
        except llm.LLMUnavailable as e:
            from .core.detectors.bedrock import BudgetStop
            stop(str(e))
            # 以降のファイルでも同じ待ちが発生しないよう、このジョブでは AI を使わない（残りは「未完了」と表示）
            self.llm = self.llm2 = None
            self._ai_failed = str(e)
            self.job_issues.append(Issue("（全体）", "警告", f"{label}を途中から使わずに検出しました：{e}"))
            if isinstance(e, BudgetStop) and cfg.get("budget", {}).get("on_limit") == "cancel":
                self._finish_usage(fj)
                self._update_scan_status(fj)
                raise CancelledError()
        finally:
            self._finish_usage(fj)
        self._update_scan_status(fj)

    def _finish_usage(self, fj: FileJob) -> None:
        if self.meter is not None and self.meter.file_name == fj.display_name:
            t = self.meter.file.to_dict()
            fj.ai_usage = {**t, "cost_jpy": round(self.meter.jpy(self.meter.file.cost_usd), 2)}

    # ------------------------------------------------------------ 処理履歴（v1.5.0）
    def history_rows(self, stage: str) -> tuple[dict, list[dict]]:
        """ダッシュボード用の記録を作る。原文・本文・パス・元のファイル名は含めない。"""
        import datetime as _dt
        from . import __version__
        from .core import history as H
        hs = H.history_settings(self.store.settings)
        now = _dt.datetime.now()
        ts = now.strftime("%Y-%m-%d %H:%M:%S")
        job = {"job_id": self.job_id, "started_at": self.scan_started or ts, "finished_at": ts,
               "profile": self.profile.id, "ai_mode": self.ai_mode, "app_version": __version__,
               "file_count": len(self.files)}
        rows = []
        for n, fj in enumerate(self.files, 1):
            if hs.get("store_names") == "none":
                label = f"ファイル#{n}（.{fj.fmt}）"
            elif fj.output_path:
                label = os.path.basename(fj.output_path)  # マスキング後の名前（ファイル名中の機密情報は置換済み）
            else:
                label = f"ファイル#{n}（.{fj.fmt}・{'未保存' if stage == 'scan' else '出力なし'}）"  # 元の名前は使わない
            cats: dict[tuple, list] = {}
            for f in fj.findings:
                c = cats.setdefault((f.category, H.method_group(f.detect_method)), [0, 0])
                c[0] += 1
                c[1] += 1 if f.status == Status.MASKED else 0
            ai = []
            for model, st in fj.ai_models.items():
                fs = [f for f in fj.findings if f.detect_method in self.AI_METHODS and f.model == model]
                fb = self._ai_fb.get((fj.display_name, model), {})
                ai.append({"model": model or "（不明）", "kind": st.get("kind", ""), "candidates": st.get("candidates", 0),
                           "added": len(fs), "approved": sum(1 for f in fs if f.selected),
                           "excluded": sum(1 for f in fs if not f.selected),
                           "dict_candidates": fb.get("dict", 0), "false_positives": fb.get("fp", 0)})
            rows.append({
                "file_key": H.file_key(self.store.settings, fj.path), "label": label[:120], "fmt": fj.fmt,
                "stage": stage, "status": fj.status.value, "risk": fj.risk.value if fj.risk else "",
                "findings": len(fj.findings), "masked": sum(1 for f in fj.findings if f.status == Status.MASKED),
                "residual": len(fj.residual), "review_items": sum(1 for i in fj.issues if i.level == "要確認"),
                "ai_status": fj.ai_status, "ai_incomplete": 1 if fj.ai_status == "未完了" else 0,
                # エラーは定型文のみ（文書の内容は含まれない設計）。念のため長さを制限
                "error_kind": (fj.error or "")[:80] if fj.status == Status.FAILED else "",
                "started_at": job["started_at"], "finished_at": ts, "day": now.strftime("%Y-%m-%d"),
                "categories": [{"category": k[0], "method": k[1], "count": v[0], "masked": v[1]} for k, v in cats.items()],
                "ai": ai})
        return job, rows

    def record_history(self, stage: str) -> bool:
        """処理履歴を保存する。失敗しても例外を出さず、利用者への通知文を残す（マスキング処理には影響しない）。"""
        from .core import history as H
        try:
            new_salt = not (self.store.settings.get("history") or {}).get("salt")
            hs = H.history_settings(self.store.settings)
            if new_salt:
                try:
                    self.store.save()  # ファイル識別子の秘密値を保存（以後同じ値を使う）
                except OSError:
                    pass
            if not hs.get("enabled", True) or not self.job_id or not self.files:
                return False
            st = H.store_for(self.store.dir)
            if not self._history_purged:
                st.purge(int(hs.get("retention_days", 365) or 0))
                self._history_purged = True
            job, rows = self.history_rows(stage)
            usage = self.meter.records if self.meter is not None else []
            st.record_job(job, rows, self.ai_calls.items, usage)
            self.history_error = ""
            return True
        except Exception as e:
            log.warning("処理履歴を保存できませんでした（%s）", type(e).__name__)
            self.history_error = (f"処理履歴（ダッシュボード用）を保存できませんでした（{type(e).__name__}）。"
                                  "マスキングの結果には影響ありません。")
            if not any(i.message == self.history_error for i in self.job_issues):
                self.job_issues.append(Issue("（全体）", "警告", self.history_error))
            return False

    def ai_usage_summary(self) -> Optional[dict]:
        return self.meter.summary() if self.meter is not None else None

    def assess_risk(self) -> None:
        from .core.risk import RiskAssessor
        RiskAssessor(self.profile).assess_job(self)

    def _update_scan_status(self, fj: FileJob) -> None:
        if fj.status == Status.FAILED:
            return
        review = any(i.level == "要確認" for i in fj.issues) or any(f.status == Status.NEEDS_REVIEW for f in fj.findings)
        fj.status = Status.NEEDS_REVIEW if review else Status.DETECTED

    def propagate(self, only: Optional[set[str]] = None) -> int:
        """選択済みの検出文字列を全ファイル・全要素で探し、未検出の出現箇所も同様に扱う（一貫性確保）。"""
        terms: dict[str, Finding] = {}
        for f in self.all_findings():
            if f.selected and len(f.text.strip()) >= 2 and "\n" not in f.text:
                k = norm(f.text)
                if only is None or k in only:
                    terms.setdefault(k, f)
                # 企業名は法人格を除いた名称（「架空商事」）も同じ企業として伝播
                if f.category in ("COMPANY", "CUSTOMER"):
                    core = corp_core(f.text)
                    if len(core) >= 2 and core != f.text.strip() and (only is None or norm(core) in only):
                        terms.setdefault(norm(core), Finding(
                            segment_id=-1, start=0, end=len(core), text=core, category=f.category,
                            rule_id=f.rule_id, detect_method=DetectMethod.PROPAGATION, confidence=0.85,
                            risk=f.risk, method=f.method, method_overridden=f.method_overridden,
                            custom_text=f.custom_text))
        if not terms:
            return 0
        eng = self.engine()
        added = 0
        index = TermIndex((f.text.strip(), f) for f in sorted(terms.values(), key=lambda f: -len(f.text)))
        for fj in self.files:
            if fj.status == Status.FAILED:
                continue
            h = handler_for(fj.path)
            by_seg: dict[int, list[Finding]] = {}
            for f in fj.findings:
                by_seg.setdefault(f.segment_id, []).append(f)
            for seg in fj.segments:
                existing = by_seg.setdefault(seg.id, [])
                taken = SpanSet((x.start, x.end) for x in existing)  # v1.4.0: 重なり判定を二分探索に
                for s, e, src in index.find(seg.text):
                    if taken.overlaps(s, e):
                        continue
                    if eng.is_excluded(seg.text[s:e]):
                        continue
                    nf = Finding(segment_id=seg.id, start=s, end=e, text=seg.text[s:e], category=src.category,
                                 rule_id=src.rule_id, detect_method=DetectMethod.PROPAGATION,
                                 confidence=0.9, risk=src.risk, file=fj.display_name, location=seg.location,
                                 method=src.method, method_overridden=src.method_overridden,
                                 custom_text=src.custom_text)
                    if seg.kind in ("text", "group") and h is not None:
                        nf.location = h.locate(seg, s)
                    if not seg.maskable:
                        nf.status = Status.NEEDS_REVIEW
                    existing.append(nf)
                    taken.add(s, e)
                    fj.findings.append(nf)
                    added += 1
            order = {s.id: i for i, s in enumerate(fj.segments)}
            fj.findings.sort(key=lambda f: (order.get(f.segment_id, 0), f.start))
        return added

    # ------------------------------------------------------------ 確認・修正
    def all_findings(self) -> list[Finding]:
        return [f for fj in self.files for f in fj.findings]

    def recompute(self) -> None:
        Masker(self.profile, self.pseudonyms).assign(self.all_findings(), reset=True, keep_methods=True)

    def set_selected(self, ids: Iterable[int], selected: bool, recompute: bool = True) -> None:
        ids = set(ids)
        for f in self.all_findings():
            if f.id in ids:
                f.selected = selected
                if f.status in (Status.DETECTED, Status.NEEDS_REVIEW, Status.EXCLUDED):
                    f.status = (Status.NEEDS_REVIEW if f.confidence < self.profile.review_below else Status.DETECTED) \
                        if selected else Status.EXCLUDED
        if recompute:
            self.recompute()

    def set_method(self, ids: Iterable[int], method: Method, custom_text: str = "") -> int:
        ids = set(ids)
        method = Method(method)   # 文字列（"固定文字置換" 等）で渡されても Method として保存する
        n = 0
        for f in self.all_findings():
            if f.id in ids:
                if get_category(f.category).is_credential and method not in (Method.FIXED, Method.DELETE):
                    continue  # 認証情報は固定文字置換・完全削除のみ
                f.method = method
                f.method_overridden = True
                f.custom_text = custom_text if method == Method.CUSTOM else ""
                n += 1
        self.recompute()
        return n

    def add_manual(self, text: str, category: str = "CUSTOM") -> int:
        """手動でマスキング対象を追加（全ファイルに伝播）。追加件数を返す。"""
        text = text.strip()
        if len(text) < 1:
            return 0
        self.manual_terms.append((text, category))
        added = 0
        for fj in self.files:
            if fj.status == Status.FAILED:
                continue
            by_seg: dict[int, list[Finding]] = {}
            for f in fj.findings:
                by_seg.setdefault(f.segment_id, []).append(f)
            for seg in fj.segments:
                existing = by_seg.setdefault(seg.id, [])
                for s, e in find_all_occurrences(seg.text, text) if len(text) >= 2 else \
                        [(i, i + 1) for i, ch in enumerate(seg.text) if ch == text]:
                    overlap = [x for x in existing if s < x.end and x.start < e]
                    if any(x.start < s or x.end > e for x in overlap):
                        continue  # より広い既存の検出に含まれている
                    for x in overlap:  # 手動追加の範囲内にある既存検出は置き換える
                        existing.remove(x)
                        fj.findings.remove(x)
                    cat = get_category(category)
                    nf = Finding(segment_id=seg.id, start=s, end=e, text=seg.text[s:e], category=category,
                                 rule_id="manual", detect_method=DetectMethod.MANUAL, confidence=1.0,
                                 risk=cat.risk, file=fj.display_name, location=seg.location)
                    h = handler_for(fj.path)
                    if seg.kind in ("text", "group") and h is not None:
                        nf.location = h.locate(seg, s)
                    existing.append(nf)
                    fj.findings.append(nf)
                    added += 1
            order = {s.id: i for i, s in enumerate(fj.segments)}
            fj.findings.sort(key=lambda f: (order.get(f.segment_id, 0), f.start))
            self._update_scan_status(fj)
        self.recompute()
        self.assess_risk()
        return added

    # ------------------------------------------------------------ 手動対応の学習
    AI_METHODS = (DetectMethod.LLM, DetectMethod.CLOUD_LLM)

    def ai_feedback(self, finding_ids: list[int], action: str, scope: str = "personal") -> int:
        """AI が指摘した情報への利用者の対応（v1.4.0）。辞書への反映は承認待ちの「学習候補」を経由する。

        action: "once"           今回だけマスキング（何も記録しない）
                "dictionary"     辞書登録の候補に追加（承認後に登録）
                "exclude"        今回は対象外にする
                "false_positive" 誤検出として報告（今回は対象外＋除外辞書の候補に追加）
        scope : 候補の適用範囲（personal=個人 / project=案件 / shared=社内共通）。現版は記録のみで、承認時は用途の辞書に登録。
        パスワード・APIキー等の認証情報は、文字列そのものを候補にしない。
        """
        fmap = {f.id: f for f in self.all_findings()}
        fs = [fmap[i] for i in finding_ids if i in fmap]
        n = 0
        for f in fs:
            if action == "once":
                f.selected = True
                continue
            if action in ("exclude", "false_positive"):
                f.selected = False
                f.status = Status.EXCLUDED
            if action in ("dictionary", "false_positive"):
                fb = self._ai_fb.setdefault((f.file, f.model), {"dict": 0, "fp": 0})
                fb["dict" if action == "dictionary" else "fp"] += 1  # ダッシュボード用の件数（文字列は保存しない）
            if get_category(f.category).is_credential:
                continue  # 秘密情報そのものは学習データに保存しない
            if action == "dictionary":
                self.ai_terms.append((f.text, f.category, scope))
                n += 1
            elif action == "false_positive":
                self.ai_false_positives.append((f.text, f.category, scope))
                n += 1
        self.recompute()
        return n

    def feedback_candidates(self) -> list[dict]:
        """今回の手動対応から、次回以降の辞書・除外辞書への登録候補を作る（保存は利用者の承認後）。"""
        out, seen = [], set()
        for text, cat in self.manual_terms:
            k = ("dictionary", text, cat)
            if k not in seen:
                seen.add(k)
                out.append({"kind": "dictionary", "text": text, "category": cat})
        for text, cat, scope in getattr(self, "ai_terms", []):
            k = ("dictionary", text, cat)
            if k not in seen:
                seen.add(k)
                out.append({"kind": "dictionary", "text": text, "category": cat, "source": "ai", "scope": scope})
        for text, cat, scope in getattr(self, "ai_false_positives", []):
            k = ("exclusion", text.strip(), cat)
            if k not in seen and len(text.strip()) >= 2:
                seen.add(k)
                out.append({"kind": "exclusion", "text": text.strip(), "category": cat, "source": "ai_false_positive",
                            "scope": scope})
        excl: dict[str, dict] = {}
        for f in self.all_findings():
            if f.selected or get_category(f.category).is_credential:
                continue  # 認証情報は除外候補にしない（安全のため）
            if f.detect_method in (DetectMethod.MANUAL,):
                continue
            t = f.text.strip()
            if len(t) < 2 or "\n" in t or ("exclusion", t, f.category) in seen:
                continue
            excl.setdefault(t, {"kind": "exclusion", "text": t, "category": f.category})
        out += list(excl.values())
        return out

    def excluded_high_risk(self) -> list[Finding]:
        return [f for f in self.all_findings() if not f.selected and f.risk.is_high]

    # ------------------------------------------------------------ マスキング
    def apply(self, out_dir: str, progress: Progress = None, cancel: Cancel = None) -> None:
        self.output_dir = out_dir
        os.makedirs(out_dir, exist_ok=True)
        for fj in self.files:
            if os.path.abspath(out_dir) == os.path.abspath(os.path.dirname(fj.path)):
                pass  # 同じフォルダでも別名（_masked）で出力し、元ファイルは上書きしない
        self.recompute()
        total = len(self.files)
        for i, fj in enumerate(self.files):
            if cancel and cancel():
                raise CancelledError()
            if progress:
                progress(i, total, fj.display_name)
            if fj.status == Status.FAILED:
                continue
            self._apply_file(fj, out_dir)
        if progress:
            progress(total, total, "")

    def _apply_file(self, fj: FileJob, out_dir: str) -> None:
        handler = handler_for(fj.path)
        if getattr(fj, "applied", False):
            # 2回目以降は解析状態を作り直す（書き出しで内部構造が変更されているため）
            if not self._refresh_state(fj, handler):
                return
        fname_seg = next((s for s in fj.segments if s.kind == "filename"), None)
        by_seg: dict[int, list[Finding]] = {}
        for f in fj.findings:
            if f.selected:
                by_seg.setdefault(f.segment_id, []).append(f)
        stem = Path(fj.path).stem
        if fname_seg is not None:
            stem = apply_to_text(stem, by_seg.pop(fname_seg.id, []))
        for f in [f for f in fj.findings if not f.selected and f.risk.is_high]:
            fj.issues.append(Issue(fj.display_name, "警告",
                                   f"リスク「{f.risk.value}」の「{get_category(f.category).name}」がマスキング対象から除外されています（{f.location.display() if f.location else ''}）"))
        out = safe_output_path(fj.path, out_dir, stem)
        try:
            issues = handler.write(fj, by_seg, out, self.ctx)
        except Exception as e:
            log.exception("マスキング済みファイルの出力に失敗しました")
            fj.status = Status.FAILED
            fj.error = str(e) if isinstance(e, (RuntimeError, UnsafeFileError)) else f"出力に失敗しました（{type(e).__name__}）"
            if os.path.exists(out):
                os.remove(out)
            return
        fj.issues.extend(issues)
        fj.output_path = out
        fj.applied = True
        for f in fj.findings:
            if f.selected and f.status != Status.FAILED:
                f.status = Status.MASKED
        fj.status = Status.MASKED

    def _refresh_state(self, fj: FileJob, handler) -> bool:
        fresh = FileJob(path=fj.path, display_name=fj.display_name, fmt=fj.fmt)
        try:
            handler.extract(fresh, self.ctx)
        except Exception:
            fj.status, fj.error = Status.FAILED, "再出力のための再解析に失敗しました"
            return False
        old = [s for s in fj.segments if s.kind != "filename"]
        if len(old) != len(fresh.segments) or any(a.text != b.text for a, b in zip(old, fresh.segments)):
            fj.status, fj.error = Status.FAILED, "検出後に元ファイルが変更されています。検出からやり直してください"
            return False
        for a, b in zip(old, fresh.segments):
            a.handler_ref = b.handler_ref
        fj.doc_state = fresh.doc_state
        for f in fj.findings:
            if f.status in (Status.MASKED, Status.FAILED):
                f.status = Status.DETECTED
        return True

    # ------------------------------------------------------------ 再検証
    def verify(self, progress: Progress = None) -> None:
        from .verify import verify_file
        replacements = {norm(f.replacement) for f in self.all_findings() if f.selected and f.replacement}
        total = len(self.files)
        for i, fj in enumerate(self.files):
            if progress:
                progress(i, total, fj.display_name)
            if fj.status != Status.MASKED:
                continue
            verify_file(self, fj, replacements)
        self.record_history("verify")
        if progress:
            progress(total, total, "")

    # ------------------------------------------------------------ 集計
    def summary(self) -> dict:
        fs = self.all_findings()
        by_risk = {r.value: sum(1 for f in fs if f.risk == r) for r in Risk}
        by_status = {s.value: sum(1 for f in self.files if f.status == s) for s in Status}
        return {
            "files": len(self.files),
            "skipped": len(self.skipped),
            "findings": len(fs),
            "selected": sum(1 for f in fs if f.selected),
            "masked": sum(1 for f in fs if f.status == Status.MASKED),
            "excluded": sum(1 for f in fs if not f.selected),
            "needs_review_findings": sum(1 for f in fs if f.status == Status.NEEDS_REVIEW),
            "failed_findings": sum(1 for f in fs if f.status == Status.FAILED),
            "by_risk": by_risk,
            "file_status": by_status,
            "failed_files": by_status[Status.FAILED.value],
            "review_files": by_status[Status.NEEDS_REVIEW.value],
            "verified_files": by_status[Status.VERIFIED.value],
            "residual": sum(len(f.residual) for f in self.files),
            "file_risk": {r.value: sum(1 for f in self.files if f.risk == r) for r in Risk},
            "unverified_issues": sum(1 for fj in self.files for i in fj.issues if i.level == "要確認"),
        }
