"""ファイル解析ハンドラの共通インターフェース（要件14：形式追加時の影響最小化）。

新しい形式を追加する場合は Handler を継承し、registry.py に登録するだけでよい。
検出・マスキング・検証の各層はハンドラ内部構造を知らずに動作する。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..core.models import FileJob, Finding, Issue, Location, Segment


@dataclass
class HandlerContext:
    ocr_enabled: bool = True
    tesseract_cmd: str = ""
    ocr_lang: str = "jpn+eng"
    embed_depth: int = 0
    notes: list = field(default_factory=list)


class Handler:
    name = "base"
    extensions: tuple[str, ...] = ()

    def extract(self, job: FileJob, ctx: HandlerContext) -> None:
        """job.path を解析して job.segments / job.issues / job.doc_state を設定する。"""
        raise NotImplementedError

    def write(self, job: FileJob, by_seg: dict[int, list[Finding]], out_path: str, ctx: HandlerContext) -> list[Issue]:
        """選択済み Finding（replacement 設定済み）を適用した新ファイルを out_path に出力する。

        戻り値: 書き戻し時に発生した注意事項。マスキングできなかった Finding は status を FAILED にする。
        """
        raise NotImplementedError

    def open_check(self, path: str) -> Optional[str]:
        """出力ファイルが正常に開けるか検査。問題があればメッセージを返す。"""
        return None

    def locate(self, seg: Segment, start: int) -> Location:
        """セグメント内オフセットからより詳細な位置（行番号など）を返す。"""
        return seg.location
