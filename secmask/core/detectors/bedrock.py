"""Amazon Bedrock（Converse API）バックエンド（v1.4.0・任意機能・既定は無効）。

- 認証は boto3 の標準の認証情報チェーン（AWS Profile / 環境変数 / IAM ロール / SSO 等）を使う。
  アクセスキーをこのアプリの設定ファイル・ログに保存することはない（プロファイル名とリージョンだけを保存）。
- chat() は既存のローカルLLMバックエンドと同じインターフェース（system, user, max_tokens → 文字列）。
- 呼び出し前に推定料金の上限を判定し（UsageMeter.check）、応答の usage で実績を記録する。
- 失敗（認証・権限・タイムアウト・レート制限・上限到達）は LLMUnavailable として返し、
  呼び出し側は「AI検査未完了」として扱う。プロンプト・原文・応答はログに出さない。
"""
from __future__ import annotations

import logging
import random
import time
from typing import Optional

from .llm import LLMError, LLMUnavailable
from ..usage import BudgetExceeded, UsageMeter, estimate_tokens

log = logging.getLogger(__name__)

# 一時的な障害として再試行するエラー
RETRYABLE = {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException",
             "InternalServerException", "ModelTimeoutException", "ServiceQuotaExceededException"}
AUTH_ERRORS = {"UnrecognizedClientException", "InvalidSignatureException", "ExpiredTokenException",
               "AccessDeniedException", "InvalidClientTokenId", "SignatureDoesNotMatch"}


class BudgetStop(LLMUnavailable):
    """推定料金の上限に達した（以降の呼び出しもしない）。"""

    def __init__(self, exc: BudgetExceeded):
        super().__init__(str(exc))
        self.scope = exc.scope


class BedrockBackend:
    name = "bedrock"

    def __init__(self, model_id: str, region: str = "ap-northeast-1", profile: str = "", timeout: int = 60,
                 max_retries: int = 3, meter: Optional[UsageMeter] = None, client=None, label: str = "",
                 sleep=None):
        if not model_id:
            raise LLMError("Bedrock のモデルIDを指定してください")
        if not region:
            raise LLMError("AWS のリージョンを指定してください")
        self.model_id, self.region, self.profile = model_id, region, profile
        self.timeout, self.max_retries = int(timeout), max(0, int(max_retries))
        self.meter, self.label = meter, label or model_id
        self._sleep = sleep or (lambda s: time.sleep(s))
        self.client = client if client is not None else self._make_client()

    # ------------------------------------------------------------ 接続
    def _make_client(self):
        try:
            import boto3
            from botocore.config import Config
            from botocore.exceptions import BotoCoreError, ProfileNotFound
        except ImportError:
            raise LLMError("boto3 が導入されていません（pip install boto3）")
        try:
            session = boto3.Session(profile_name=self.profile or None, region_name=self.region)
        except ProfileNotFound:
            raise LLMUnavailable(f"AWS プロファイル「{self.profile}」が見つかりません。aws configure（または aws configure sso）で設定してください")
        except BotoCoreError as e:
            raise LLMUnavailable(f"AWS の設定を読み込めません（{type(e).__name__}）")
        if session.get_credentials() is None:
            raise LLMUnavailable("AWS の認証情報が見つかりません。AWS CLI でプロファイルを設定するか、"
                                 "環境変数・IAM ロール等の標準の方法で認証情報を用意してください（このアプリにはアクセスキーを保存しません）")
        # 再試行はこのクラスで行う（回数を記録するため SDK 側の自動再試行は止める）
        cfg = Config(region_name=self.region, connect_timeout=10, read_timeout=self.timeout,
                     retries={"max_attempts": 1, "mode": "standard"})
        return session.client("bedrock-runtime", config=cfg)

    # ------------------------------------------------------------ 呼び出し
    def chat(self, system: str, user: str, max_tokens: int = 1024) -> str:
        est_in = estimate_tokens(system) + estimate_tokens(user)
        if self.meter is not None:
            try:
                self.meter.check(self.model_id, est_in, max_tokens)
            except BudgetExceeded as e:
                raise BudgetStop(e)
        req = {"modelId": self.model_id,
               "system": [{"text": system}],
               "messages": [{"role": "user", "content": [{"text": user}]}],
               "inferenceConfig": {"maxTokens": int(max_tokens), "temperature": 0}}
        retries = 0
        while True:
            try:
                resp = self.client.converse(**req)
                break
            except Exception as e:  # botocore の例外は種類で判定（内容はログに出さない）
                code = _error_code(e)
                if code in RETRYABLE and retries < self.max_retries:
                    retries += 1
                    self._sleep(min(20.0, (2 ** retries) * 0.5 + random.random()))
                    continue
                self._record(0, 0, retries, code or type(e).__name__)
                raise _translate(e, code, self.timeout)
        usage = resp.get("usage") or {}
        inp, out = int(usage.get("inputTokens") or 0), int(usage.get("outputTokens") or 0)
        self._record(inp, out, retries, "")
        stop = resp.get("stopReason", "")
        try:
            parts = resp["output"]["message"]["content"]
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        except (KeyError, TypeError):
            raise LLMError("Bedrock の応答形式が想定と異なります")
        if stop in ("guardrail_intervened", "content_filtered"):
            raise LLMError("Bedrock の応答がフィルターにより遮断されました")
        if stop == "max_tokens":
            raise LLMError("Bedrock の応答が出力上限で途中までになりました")
        return text

    def _record(self, inp: int, out: int, retries: int, error: str) -> None:
        if self.meter is not None:
            self.meter.record(self.model_id, inp, out, retries=retries, error=error)

    def test(self) -> str:
        """接続テスト：機密情報を含まない短い文で1回だけ呼び出す。"""
        txt = self.chat("Reply with JSON only.", 'Return exactly {"ok":true}', max_tokens=20)
        return txt


def _error_code(e: Exception) -> str:
    resp = getattr(e, "response", None)
    if isinstance(resp, dict):
        return str(resp.get("Error", {}).get("Code", ""))
    name = type(e).__name__
    if name in ("ReadTimeoutError", "ConnectTimeoutError"):
        return "ModelTimeoutException"
    if name in ("EndpointConnectionError", "ConnectionClosedError"):
        return "ServiceUnavailableException"
    return name


def _translate(e: Exception, code: str, timeout: int) -> LLMError:
    if type(e).__name__ in ("NoCredentialsError", "PartialCredentialsError", "CredentialRetrievalError",
                            "SSOTokenLoadError", "UnauthorizedSSOTokenError", "TokenRetrievalError"):
        return LLMUnavailable("AWS の認証情報が見つからないか期限切れです。aws sso login 等で再認証してください")
    if code in AUTH_ERRORS:
        if code == "AccessDeniedException":
            return LLMUnavailable("Bedrock を利用する権限がありません（IAM ポリシーの bedrock:InvokeModel と、モデルへのアクセス許可を確認してください）")
        return LLMUnavailable("AWS の認証に失敗しました（認証情報の有効期限や設定を確認してください）")
    if code == "ThrottlingException" or code == "ServiceQuotaExceededException":
        return LLMUnavailable("Bedrock の利用回数の制限（レート制限）に達しました。時間をおいて再実行してください")
    if code == "ModelTimeoutException":
        return LLMUnavailable(f"Bedrock の応答が {timeout} 秒以内に返りませんでした")
    if code in ("ServiceUnavailableException", "InternalServerException", "ModelNotReadyException"):
        return LLMUnavailable("Bedrock が一時的に利用できません。時間をおいて再実行してください")
    if code == "ResourceNotFoundException":
        return LLMUnavailable("指定したモデルIDがこのリージョンで見つかりません（モデルID・推論プロファイル・リージョンを確認してください）")
    if code == "ValidationException":
        return LLMUnavailable("Bedrock がリクエストを受け付けませんでした（モデルIDとリージョンの組み合わせ、モデルアクセスの有効化を確認してください）")
    return LLMUnavailable(f"Bedrock の呼び出しに失敗しました（{code or type(e).__name__}）")


def make_bedrock(cfg: dict, role: str = "primary", meter: Optional[UsageMeter] = None, client=None) -> BedrockBackend:
    """llm 設定の bedrock 節からバックエンドを作る。role: primary（一次検出）/ secondary（追加検査）。"""
    b = cfg.get("bedrock") or {}
    model = b.get("primary_model" if role == "primary" else "secondary_model", "")
    return BedrockBackend(model, b.get("region", "ap-northeast-1"), b.get("profile", ""),
                          int(b.get("timeout", 60)), int(b.get("max_retries", 3)), meter=meter, client=client,
                          label="一次検出" if role == "primary" else "追加検査")
