"""ドメインモデル定義.

ファイル解析・検出・マスキング・検証の各層は、このモジュールのデータ構造だけを
介してやり取りする（層間の疎結合化）。
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Status(str, Enum):
    """処理ステータス（要件12）。ファイル単位・検出結果単位で共用する。"""

    UNPROCESSED = "未処理"
    DETECTED = "検出済み"
    NEEDS_REVIEW = "要確認"
    MASKED = "マスキング済み"
    VERIFIED = "自動検証完了"
    FAILED = "処理失敗"
    EXCLUDED = "除外"  # 利用者がマスキング対象から外したもの（検出結果単位のみ）


class Risk(str, Enum):
    """リスクレベル（4段階）。基準は docs/13_リスク判定基準.md / core/risk.py。"""

    CRITICAL = "最高"
    HIGH = "高"
    MEDIUM = "中"
    LOW = "低"

    @property
    def order(self) -> int:
        return {"最高": 4, "高": 3, "中": 2, "低": 1}[self.value]

    @classmethod
    def from_order(cls, n: int) -> "Risk":
        n = max(1, min(4, n))
        return {4: cls.CRITICAL, 3: cls.HIGH, 2: cls.MEDIUM, 1: cls.LOW}[n]

    @property
    def is_high(self) -> bool:
        return self.order >= 3


class Method(str, Enum):
    """マスキング方式（要件7）。"""

    PSEUDONYM = "仮名化"
    FIXED = "固定文字置換"
    PARTIAL = "部分マスク"
    DELETE = "完全削除"
    CUSTOM = "任意置換"


class DetectMethod(str, Enum):
    """検出方式（要件6）。"""

    REGEX = "正規表現"
    DICTIONARY = "マスキング辞書"
    NER = "固有表現抽出"
    CONTEXT = "項目名・文脈"
    CREDENTIAL = "認証情報特徴"
    NLP = "ローカルNLPモデル"
    LLM = "ローカルLLM"
    CLOUD_LLM = "クラウドAI（Amazon Bedrock）"
    PROPAGATION = "同一文字列伝播"
    MANUAL = "手動追加"
    OCR = "OCR"
    STRUCTURE = "構造検査"


@dataclass
class Location:
    """検出位置。人が読める形式に変換して画面・レポートに表示する。"""

    file: str
    part: str = ""          # OOXML のパーツ名、PDF の要素種別など
    sheet: str = ""         # Excel シート名
    cell: str = ""          # Excel セル番号（共有文字列の場合は複数をカンマ区切り）
    page: Optional[int] = None   # PDF ページ / PowerPoint スライド番号
    line: Optional[int] = None   # テキスト系の行番号
    element: str = ""       # 本文/コメント/ヘッダー/ノート/メタデータ等

    def display(self) -> str:
        parts = []
        if self.sheet:
            parts.append(f"シート「{self.sheet}」")
        if self.cell:
            parts.append(f"セル {self.cell}")
        if self.page is not None:
            parts.append(f"{self.page}ページ")
        if self.line is not None:
            parts.append(f"{self.line}行目")
        if self.element:
            parts.append(self.element)
        if not parts and self.part:
            parts.append(self.part)
        return " / ".join(parts) if parts else "-"


_seg_counter = itertools.count(1)
_find_counter = itertools.count(1)


@dataclass
class Segment:
    """検査対象となるテキスト片。

    ハンドラはファイルを Segment の列に分解し、マスキング時には
    segment_id → 置換後テキスト の対応を受け取って元の構造に書き戻す。
    """

    text: str
    location: Location
    context: list[str] = field(default_factory=list)  # 列見出し・JSONキー等の項目名ヒント
    kind: str = "text"     # text / number / attr / filename / meta / ocr など
    maskable: bool = True  # False の場合は検出のみ（書き戻し不可）→ 要確認
    id: int = field(default_factory=lambda: next(_seg_counter))
    handler_ref: object = None  # ハンドラ固有の書き戻し情報（画面・レポートには出さない）


@dataclass
class Finding:
    """検出結果（要件6で規定された保持項目）。"""

    segment_id: int
    start: int
    end: int
    text: str
    category: str
    rule_id: str
    detect_method: DetectMethod
    confidence: float
    risk: Risk
    file: str = ""
    location: Optional[Location] = None
    replacement: str = ""
    method: Method = Method.PSEUDONYM
    method_overridden: bool = False   # 利用者が個別に方式を変更した場合 True
    custom_text: str = ""             # 任意置換の個別文字列
    selected: bool = True
    status: Status = Status.DETECTED
    note: str = ""
    risk_reason: str = ""             # リスク判定の根拠（基準・引き上げ理由）
    model: str = ""                   # v1.5.0: AI の指摘の場合、指摘したモデル（ダッシュボードの集計用）
    id: int = field(default_factory=lambda: next(_find_counter))

    @property
    def span(self) -> tuple[int, int]:
        return (self.start, self.end)


@dataclass
class Issue:
    """検査できない要素・警告など、検出結果以外に利用者へ通知すべき事項。"""

    file: str
    level: str      # "要確認" / "警告" / "情報" / "エラー"
    message: str
    element: str = ""


@dataclass
class FileJob:
    """1ファイル分の処理状態。"""

    path: str
    display_name: str
    fmt: str = ""
    status: Status = Status.UNPROCESSED
    segments: list[Segment] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    output_path: str = ""
    residual: list[Finding] = field(default_factory=list)
    error: str = ""
    doc_state: object = None  # ハンドラが保持する解析済み構造（メモリ上のみ）
    risk: Optional["Risk"] = None          # ファイル全体のリスク（ルール判定とAI評価の高い方）
    risk_reasons: list = field(default_factory=list)
    ai_assessment: Optional[dict] = None   # ローカルLLMによる評価（任意）
    # v1.4.0: AI 検査の状態。"" = AI未使用 / "完了" / "未完了" / "対象外"（送信禁止等で行わなかった）
    # 「完了」かつ指摘0件と、「未完了」（障害・上限・解析失敗で一部未検査）を区別して表示する。
    ai_status: str = ""
    ai_detail: str = ""
    ai_usage: Optional[dict] = None        # クラウドAIの使用量（呼び出し回数・トークン数・推定料金）
    # v1.5.0: モデルごとの AI 候補数（原文に実在した候補。ルールと重なるものを含む）{model: {"kind":..., "candidates": n}}
    ai_models: dict = field(default_factory=dict)

    def segment_map(self) -> dict[int, Segment]:
        return {s.id: s for s in self.segments}
