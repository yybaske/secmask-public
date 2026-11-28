"""マスキング後の自動検証（要件12）。

出力ファイルを読み直し、
  1. ファイルが正常に開けるか・構造が壊れていないか
  2. マスキングした原文が（非表示領域・メタデータ・ファイル名を含め）残っていないか
  3. 同じルールで再検出して、新たな機密情報候補が残っていないか
  4. 未検査領域が存在しないか
を確認する。いずれかに該当すれば「要確認」、開けない場合は「処理失敗」とし出力を削除する。
「自動検証完了」は完全な除去を保証しない。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from .core.config import Rule
from .core.engine import DetectionEngine, TermIndex, norm
from .core.models import DetectMethod, FileJob, Issue, Location, Segment, Status
from .handlers.registry import handler_for

log = logging.getLogger(__name__)

DISCLAIMER = ("「自動検証完了」は、本ツールの検出ルールで再検査した範囲で機密情報が見つからなかったことを示すものであり、"
              "完全な機密情報の除去を保証するものではありません。社外共有・生成AIへの入力可否は、"
              "出力ファイルを確認のうえ利用者が最終判断してください。")


def verify_file(job, fj: FileJob, replacements: set[str]) -> None:
    handler = handler_for(fj.path)
    out = fj.output_path
    if handler.name == "text" and any(i.message.startswith("元ファイルの構文検査") for i in fj.issues):
        # v1.4.0: 元ファイルが構文として正しくない（テキストとして処理した）場合、出力の構文検査で失敗扱いにしない
        err = handler.open_check(out, structure=False)
    else:
        err = handler.open_check(out)
    if err:
        fj.status = Status.FAILED
        fj.error = f"出力ファイルの検証に失敗しました: {err}"
        try:
            os.remove(out)  # 壊れたファイルを共有可能なファイルとして残さない
        except OSError:
            pass
        fj.output_path = ""
        return

    vj = FileJob(path=out, display_name=fj.display_name, fmt=fj.fmt)
    try:
        handler.extract(vj, job.ctx)
    except Exception as e:
        fj.status = Status.FAILED
        fj.error = f"出力ファイルを再解析できません（{type(e).__name__}）"
        try:
            os.remove(out)
        except OSError:
            pass
        fj.output_path = ""
        return
    vj.segments.append(Segment(text=Path(out).stem.removesuffix("_masked"), kind="filename",
                               location=Location(file=fj.display_name, element="出力ファイル名")))

    selected_orig = {}
    excluded_orig = set()
    for f in fj.findings + [x for other in job.files for x in other.findings]:
        if f.selected:
            selected_orig.setdefault(norm(f.text), f.category)
        else:
            excluded_orig.add(norm(f.text))
    # 原文残存チェック用の辞書ルール
    by_cat: dict[str, list[str]] = {}
    for t, c in selected_orig.items():
        # v1.4.0: 5桁以下の数字だけの原文（uid=1001 等）は、ポート番号・プロセスID等の無関係な数字と一致して
        # 「原文残存」と誤判定されるため照合しない（検出箇所のマスキング自体は行われている）
        if len(t) >= 2 and not (t.isdigit() and len(t) <= 5):
            by_cat.setdefault(c, []).append(t)
    extra = [Rule(id=f"residual:{c}", name="原文残存チェック", category=c, type="dictionary", entries=w,
                  confidence=1.0, detect_method=DetectMethod.DICTIONARY.value) for c, w in by_cat.items()]
    eng = DetectionEngine(job.store, job.profile, extra)
    found = eng.detect(vj.segments, fj.display_name)

    residual = []
    intentionally_left = 0
    import re as _re
    # 高速化：置換文字列を1本に連結して部分一致を1回で判定し、残り文字列の計算は一括索引で行う
    #（検出件数×置換文字列数の総当たりは大きな表で数十秒かかるため）
    joined = "\x00".join(r for r in replacements if r)
    rindex = TermIndex((r, r) for r in sorted((r for r in replacements if r), key=len, reverse=True))
    for f in found:
        n = norm(f.text)
        if n in replacements or (n and "\x00" not in n and n in joined):
            continue  # 仮名・置換文字列自体の再検出
        rest = n
        if rindex:
            spans = [(a, b) for a, b, _ in rindex.find(n)]
            for a, b in reversed(spans):
                rest = rest[:a] + " " + rest[b:]
        if _re.fullmatch(r"[\W_]*(?:(?:bearer|basic|token|digest|password|pwd|server|user id)[\W_]*)*", rest):
            continue  # 置換文字列と記号・定型語だけが残ったもの（例: "Bearer ********"）
        if n in excluded_orig and n not in selected_orig:
            intentionally_left += 1
            continue
        if f.rule_id.startswith("residual:"):
            f.note = "マスキングした原文が残存しています"
        else:
            f.note = "再検査で新たに検出された候補です"
        f.status = Status.NEEDS_REVIEW
        residual.append(f)
    fj.residual = residual

    review_reasons = []
    if residual:
        review_reasons.append(f"再検査で {len(residual)} 件の候補が残存")
    if intentionally_left:
        fj.issues.append(Issue(fj.display_name, "警告",
                               f"利用者が除外した {intentionally_left} 件の情報が出力に残っています"))
    pending = [i for i in fj.issues if i.level == "要確認"]
    for i in vj.issues:
        if i.level == "要確認" and not any(i.message == p.message for p in pending):
            fj.issues.append(Issue(fj.display_name, "要確認", f"[出力再検査] {i.message}", i.element))
            pending.append(i)
    if pending:
        review_reasons.append(f"未検査の要素 {len(pending)} 件")
    failed = [f for f in fj.findings if f.status == Status.FAILED]
    if failed:
        review_reasons.append(f"マスキングできなかった箇所 {len(failed)} 件")
    if review_reasons:
        fj.status = Status.NEEDS_REVIEW
        fj.issues.append(Issue(fj.display_name, "要確認", "自動検証で確認が必要な点があります: " + "、".join(review_reasons)))
        _mark_review_name(fj)
    else:
        fj.status = Status.VERIFIED


def _mark_review_name(fj) -> None:
    """要確認の出力は、エクスプローラー上でも共有可能なファイルと区別できるようファイル名に印を付ける。"""
    out = fj.output_path
    if not out or not os.path.exists(out) or os.path.basename(out).startswith(REVIEW_PREFIX):
        return
    d, name = os.path.split(out)
    cand = os.path.join(d, REVIEW_PREFIX + name)
    i = 2
    while os.path.exists(cand):
        stem, ext = os.path.splitext(name)
        cand = os.path.join(d, f"{REVIEW_PREFIX}{stem}({i}){ext}")
        i += 1
    try:
        os.replace(out, cand)
        fj.output_path = cand
    except OSError:
        pass


REVIEW_PREFIX = "【要確認】"
