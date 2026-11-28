"""ログ系サンプルのマスキング評価（取りこぼし・過検出・仮名の一貫性・処理時間）。

使い方:
  python samples/generate_log_samples.py            # samples/logs を作成
  python tools/eval_log_masking.py [--profile external] [--skip-large]
結果: samples/logs/_eval/<profile>/ にマスク済みファイル、result.json、result.md、
      evaluation.json（TP/FP/FN。ダッシュボードの「評価結果を取り込む…」で Precision/Recall/F1 として表示できる）
既定設定（新規の設定フォルダ）で評価する。利用者の設定は読まない。
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SECMASK_DISABLE_NLP", "1")

from secmask.core.config import ConfigStore  # noqa: E402
from secmask.pipeline import MaskJob  # noqa: E402

LOGS = ROOT / "samples" / "logs"


def pat(value: str) -> re.Pattern:
    # 部分一致を避ける（10.10.1.2 が 10.10.1.25 に含まれる、0.0.0.0 が 120.0.0.0 に含まれる等）
    head = r"(?<![\w.:\-])" if value[:1].isalnum() else ""
    return re.compile(head + re.escape(value) + r"(?![\w:\-]|\.\w)")


def count(text: str, value: str) -> int:
    return len(pat(value).findall(text))


def evaluate(profile: str, skip_large: bool) -> dict:
    manifest = json.loads((LOGS / "manifest.json").read_text(encoding="utf-8"))
    out_dir = LOGS / "_eval" / profile
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*_masked*"):  # 前回の出力を残さない（同名の (2) 付きファイルが増えるのを防ぐ）
        old.unlink()
    names = sorted(p.name for p in LOGS.iterdir() if p.is_file() and p.suffix in (".log", ".csv", ".json")
                   and p.name != "manifest.json" and not (skip_large and "large" in p.name))
    results = {}
    for name in names:
        src = LOGS / name
        store = ConfigStore(Path(tempfile.mkdtemp()) / "cfg")
        job = MaskJob(store, profile, ocr=False)
        warns = job.add_paths([str(src)])
        renamed = False
        if not job.files:
            # 未対応の拡張子（.log 等）は、利用者が .txt に名前を変えた場合を想定して評価する
            print(f"{name}: 未対応 → .txt として評価 ({[w.message for w in warns]})", flush=True)
            tmp_in = out_dir / "_input"
            tmp_in.mkdir(exist_ok=True)
            src = tmp_in / (name + ".txt")
            src.write_bytes((LOGS / name).read_bytes())
            renamed = True
            job.add_paths([str(src)])
        t0 = time.perf_counter()
        job.scan()
        t1 = time.perf_counter()
        job.apply(str(out_dir))
        t2 = time.perf_counter()
        job.verify()
        t3 = time.perf_counter()
        fj = job.files[0]
        r = {"status": fj.status.value, "error": fj.error, "evaluated_as_txt": renamed, "size_kb": round(src.stat().st_size / 1024),
             "time_scan_s": round(t1 - t0, 2), "time_mask_s": round(t2 - t1, 2), "time_verify_s": round(t3 - t2, 2),
             "findings": len(fj.findings), "by_category": dict(Counter(f.category for f in fj.findings).most_common()),
             "issues": [f"[{i.level}] {i.message}" for i in fj.issues][:15]}
        # 仮名の一貫性（同じ値 → 同じ置換）と、異なる値 → 同じ置換（衝突）
        rep = defaultdict(set)
        for f in fj.findings:
            if f.selected:
                rep[(f.category, f.text)].add(f.replacement)
        r["inconsistent_values"] = [k[1] for k, v in rep.items() if len(v) > 1][:10]
        inv = defaultdict(set)
        for (cat, text), reps in rep.items():
            for x in reps:
                inv[x].add(text)
        r["collisions"] = {k: sorted(v)[:5] for k, v in inv.items() if len(v) > 1 and not set(k) <= set("*")}
        r["collisions"] = dict(list(r["collisions"].items())[:10])
        if fj.output_path:
            src_t = src.read_text(encoding="utf-8")
            out_t = Path(fj.output_path).read_text(encoding="utf-8")
            leak, present = {}, {}
            for cat, vals in manifest["sensitive"].items():
                n_in = n_out = 0
                ex = []
                for v in vals:
                    a = count(src_t, v)
                    if not a:
                        continue
                    b = count(out_t, v)
                    n_in += a
                    n_out += b
                    if b and len(ex) < 5:
                        ex.append(v)
                if n_in:
                    present[cat] = n_in
                    leak[cat] = {"in": n_in, "remaining": n_out, "rate": round(n_out / n_in * 100, 1), "examples": ex}
            r["leak"] = leak
            over = {}
            for cat, vals in manifest["decoys"].items():
                for v in vals:
                    a = count(src_t, v)
                    if a:
                        b = count(out_t, v)
                        if b < a:
                            over.setdefault(cat, []).append(f"{v}: {a - b}/{a} 件が変換")
                            r["fp"] = r.get("fp", 0) + (a - b)
            # 正解付き評価の集計（ダッシュボードの Precision/Recall/F1 用）：
            #   TP＝マスクされるべき値のうち置換された出現数、FN＝残った出現数、FP＝残るべき値（技術情報）のうち置換された出現数
            r["tp"] = sum(v["in"] - v["remaining"] for v in leak.values())
            r["fn"] = sum(v["remaining"] for v in leak.values())
            r.setdefault("fp", 0)
            r["over_masked_decoys"] = over
            # 出力の抜粋（先頭3行）
            r["sample_out"] = out_t.splitlines()[:3]
            r["sample_in"] = src_t.splitlines()[:3]
        results[name] = r
        print(f"{name}: {r['status']} findings={r['findings']} scan={r['time_scan_s']}s mask={r['time_mask_s']}s", flush=True)
    (out_dir / "result.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    # ダッシュボード（AI分析 →「評価結果を取り込む…」）で取り込める形式
    ev = [{"name": f"ログ評価 {n}（{profile}）", "tp": r.get("tp", 0), "fp": r.get("fp", 0), "fn": r.get("fn", 0)}
          for n, r in results.items() if "tp" in r]
    (out_dir / "evaluation.json").write_text(json.dumps(ev, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "result.md").write_text(to_md(profile, results), encoding="utf-8")
    return results


def to_md(profile: str, results: dict) -> str:
    L = [f"# ログ系サンプルのマスキング評価（プロファイル: {profile}）", ""]
    L += ["| ファイル | サイズ | 状態 | 検出数 | 検出 | マスク | 検証 |", "|---|---:|---|---:|---:|---:|---:|"]
    for n, r in results.items():
        L.append(f"| {n} | {r['size_kb']}KB | {r['status']} | {r['findings']} | {r['time_scan_s']}s | {r['time_mask_s']}s | {r['time_verify_s']}s |")
    for n, r in results.items():
        L += ["", f"## {n}", "", f"分類別: {r['by_category']}", ""]
        if r.get("leak"):
            L += ["| 種類 | 出現 | 残存 | 残存率 | 例 |", "|---|---:|---:|---:|---|"]
            for cat, d in r["leak"].items():
                L.append(f"| {cat} | {d['in']} | {d['remaining']} | {d['rate']}% | {', '.join(d['examples'])} |")
        if r.get("over_masked_decoys"):
            L += ["", "過検出（残るべき値が変換された）:"] + [f"- {c}: {v}" for c, v in r["over_masked_decoys"].items()]
        if r["inconsistent_values"]:
            L.append(f"\n仮名が不一致: {r['inconsistent_values']}")
        if r["collisions"]:
            L.append(f"\n異なる値が同じ置換: {r['collisions']}")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    prof = sys.argv[sys.argv.index("--profile") + 1] if "--profile" in sys.argv else "external"
    evaluate(prof, "--skip-large" in sys.argv)
