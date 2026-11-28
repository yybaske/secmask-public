"""実際の Amazon Bedrock への疎通確認（手動実行専用。pytest の自動テストには含まれない）。

  python tests/manual_bedrock_smoke.py --i-understand-this-calls-aws [--profile 名前] [--region ap-northeast-1]
                                       [--model jp.amazon.nova-2-lite-v1:0]

- 機密情報を含まない架空の短文だけを送信します（1〜2回の呼び出し。ごく少額の料金が発生します）。
- 認証は boto3 の標準の仕組み（プロファイル・SSO・環境変数・IAM ロール）。アクセスキーは引数で受け取りません。
- 結果（成功/失敗の種類・トークン数・推定料金）だけを表示し、応答本文は表示しません。
"""
import argparse
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from secmask.core.detectors import bedrock, llm  # noqa: E402
from secmask.core.usage import UsageMeter  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--i-understand-this-calls-aws", action="store_true", dest="ok")
    ap.add_argument("--profile", default=os.environ.get("AWS_PROFILE", ""))
    ap.add_argument("--region", default="ap-northeast-1")
    ap.add_argument("--model", action="append", default=[])
    a = ap.parse_args()
    if not a.ok:
        print("実際に AWS を呼び出します。確認のため --i-understand-this-calls-aws を付けて実行してください。")
        return 2
    models = a.model or ["jp.amazon.nova-2-lite-v1:0", "jp.anthropic.claude-sonnet-4-6"]
    meter = UsageMeter({"llm": {}}, Path(tempfile.mkdtemp()))
    meter.start_job()
    rc = 0
    for m in models:
        meter.start_file(m)
        try:
            be = bedrock.BedrockBackend(m, a.region, a.profile, meter=meter)
            r = llm.detect_ex(be, "架空の文書：担当は山田太郎、案件名はオリオン計画です。")
            state = "OK" if r.complete else f"応答を解析できない区間あり（{r.failed}）"
            print(f"[{state}] {m}: 指摘 {len(r.items)} 件・入力 {meter.file.input_tokens}・出力 {meter.file.output_tokens} トークン"
                  f"・推定 {meter.jpy(meter.file.cost_usd):.3f} 円")
        except llm.LLMError as e:
            print(f"[失敗] {m}: {e}")
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
