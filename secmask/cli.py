"""コマンドライン実行（一括処理・自動テスト用）。

例:
  python -m secmask scan  資料フォルダ --profile external
  python -m secmask mask  資料フォルダ --profile genai --out 出力先 --report 出力先/report.html
"""
from __future__ import annotations

import argparse
import os
import sys

from .core.config import ConfigStore
from .core.models import Status
from .pipeline import MaskJob
from .report import write_csv, write_html, write_json
from .verify import DISCLAIMER


def ensure_unicode_output(streams=None) -> None:
    """出力先が日本語を表せない文字コード（英語版 Windows でパイプ・ファイルへ出力した場合の cp1252 等）なら UTF-8 に切り替える。

    切り替えないと、日本語を print した時点で UnicodeEncodeError になり CLI が異常終了する。
    日本語を表せる文字コード（cp932・UTF-8・コンソール）の場合は何もしない。
    """
    for s in streams if streams is not None else (sys.stdout, sys.stderr):
        enc = getattr(s, "encoding", None)
        if not enc or not hasattr(s, "reconfigure"):
            continue
        try:
            "機密情報".encode(enc)
        except (UnicodeEncodeError, LookupError):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv=None) -> int:
    ensure_unicode_output()
    ap = argparse.ArgumentParser(prog="secmask", description="機密情報マスキングツール（CLI）")
    ap.add_argument("command", choices=["scan", "mask", "profiles"], help="scan=検出のみ / mask=マスキング＋検証 / profiles=一覧")
    ap.add_argument("inputs", nargs="*", help="ファイルまたはフォルダ")
    ap.add_argument("--profile", default="external", help="プロファイルID（external/genai/vendor/personal/custom）")
    ap.add_argument("--out", help="出力フォルダ（既定: 入力と同じ場所の masked_output）")
    ap.add_argument("--report", help="レポート出力パス（.html/.csv/.json）")
    ap.add_argument("--no-ocr", action="store_true", help="OCRを使わない")
    ap.add_argument("--tesseract", default="", help="tesseract 実行ファイルのパス")
    ap.add_argument("--config-dir", help="設定フォルダ")
    ap.add_argument("--include-low", action="store_true", help="（互換用）低確信度も対象にする（既定で対象）")
    ap.add_argument("--allow-aws", action="store_true",
                    help="利用モードがクラウドAIの場合に、今回の文書を Amazon Bedrock へ送信することを許可する"
                         "（設定で送信許可が有効な場合のみ。指定しなければルール検出のみ）")
    ap.add_argument("--deep-scan", action="store_true", help="AWS高精度モードで、すべての区間を追加検査する")
    ap.add_argument("--show-send", action="store_true", help="AWS へ送信する内容の量と推定料金を表示して終了する（送信しない）")
    a = ap.parse_args(argv)

    from .core.safelog import setup_logging
    setup_logging()
    store = ConfigStore(a.config_dir)
    if a.command == "profiles":
        for p in store.profiles:
            print(f"{p.id:10s} {p.name}  - {p.description}")
        return 0
    if not a.inputs:
        ap.error("入力ファイルまたはフォルダを指定してください")
    job = MaskJob(store, a.profile, ocr=False if a.no_ocr else None, tesseract_cmd=a.tesseract)
    for w in job.add_paths(a.inputs):
        print(f"[警告] {w.file}: {w.message}", file=sys.stderr)
    if not job.files:
        print("処理対象のファイルがありません", file=sys.stderr)
        return 2

    def prog(i, n, name):
        if name:
            print(f"  ({i + 1}/{n}) {name}", file=sys.stderr)

    print("検出中...", file=sys.stderr)
    job.aws_consent = bool(a.allow_aws) and not a.show_send
    if a.deep_scan:
        job.deep_scan = True
    job.scan(prog)
    if job.ai_pending:
        if a.show_send:
            from .core.usage import DISCLAIMER as COST_NOTE
            for r in job.aws_send_preview():
                cost = f"{r['cost_jpy']:,.1f}" if round(r["cost_max_jpy"], 1) == round(r["cost_jpy"], 1) else \
                    f"{r['cost_jpy']:,.1f}〜{r['cost_max_jpy']:,.1f}"
                state = f"送信しない（{r['blocked']}）" if r["blocked"] else \
                    f"{r['chars']:,} 文字・約 {r['tokens']:,} トークン・推定 {cost} 円"
                print(f"  [AWS送信予定] {r['file']}: {state}")
            print(COST_NOTE)
            return 0
        job.decline_ai()
        print("[情報] クラウドAIへの送信は行っていません（--allow-aws を指定すると送信します。--show-send で送信量を確認できます）",
              file=sys.stderr)
    s = job.summary()
    br = s["by_risk"]
    print(f"検出件数: {s['findings']}（最高 {br['最高']} / 高 {br['高']} / 中 {br['中']} / 低 {br['低']}）")
    for fj in job.files:
        risk = f" リスク:{fj.risk.value}" if fj.risk else ""
        print(f"  [{fj.status.value}] {fj.display_name}: {len(fj.findings)} 件{risk} {fj.error}")
        if fj.ai_status:
            print(f"      AI検査: {fj.ai_status}（{fj.ai_detail}）")
        for r in fj.risk_reasons[:3]:
            print(f"      - {r}")
    for i in job.job_issues:
        print(f"[{i.level}] {i.message}", file=sys.stderr)
    u = job.ai_usage_summary()
    if u:
        from .core.usage import DISCLAIMER as COST_NOTE
        print(f"クラウドAI利用: {u['job']['calls']} 回・入力 {u['job']['input_tokens']:,}／出力 {u['job']['output_tokens']:,} トークン"
              f"・推定 {u['job_jpy']:,.1f} 円（今月の累計 {u['month_jpy']:,.1f} 円／上限 {u['monthly_limit_jpy']:,.0f} 円）")
        print(COST_NOTE)
    if a.command == "mask":
        out = a.out or os.path.join(os.path.dirname(os.path.abspath(job.files[0].path)), "masked_output")
        print("マスキング中...", file=sys.stderr)
        job.apply(out, prog)
        print("再検証中...", file=sys.stderr)
        job.verify(prog)
        s = job.summary()
        print(f"マスキング件数: {s['masked']} / 処理失敗ファイル: {s['failed_files']} / 要確認ファイル: {s['review_files']}"
              f" / 自動検証完了: {s['verified_files']} / 残存候補: {s['residual']}")
        for fj in job.files:
            print(f"  [{fj.status.value}] {fj.display_name} -> {os.path.basename(fj.output_path) or '（出力なし）'} {fj.error}")
        print(DISCLAIMER)
    if a.report:
        ext = os.path.splitext(a.report)[1].lower()
        {".csv": write_csv, ".json": write_json}.get(ext, write_html)(job, a.report)
        print(f"レポート: {a.report}")
    bad = any(f.status in (Status.FAILED,) for f in job.files)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
