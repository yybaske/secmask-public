"""ローカル自然言語処理モデルによる固有表現抽出（任意導入）。

GiNZA（ja_ginza）または spaCy の英語モデルがローカルに導入されている場合のみ動作する。
モデルはネットワークからダウンロードしない（インストール手順書参照）。
未導入の場合は available() が False を返し、処理結果に「NLPモデル未導入」と記録する。
"""
from __future__ import annotations

import logging
import os
from typing import Iterator, Optional

log = logging.getLogger(__name__)

# GiNZA(ENE)/spaCy ラベル → 分類
LABEL_MAP = {
    "Person": "PERSON", "PERSON": "PERSON",
    "Company": "COMPANY", "Corporation_Other": "COMPANY", "ORG": "COMPANY",
    "Organization_Other": "COMPANY", "International_Organization": "GOV_ORG",
    "Government": "GOV_ORG", "Political_Organization_Other": "GOV_ORG",
    "Show_Organization": "COMPANY", "Family": "PERSON",
}

_nlp = None
_tried = False


def _load():
    global _nlp, _tried
    if _tried:
        return _nlp
    _tried = True
    if os.environ.get("SECMASK_DISABLE_NLP"):
        return None
    try:
        import spacy  # type: ignore
    except Exception:
        log.info("spaCy 未導入のため NLP 検出は無効")
        return None
    names = [os.environ.get("SECMASK_SPACY_MODEL", ""), "ja_ginza", "ja_core_news_sm", "en_core_web_sm"]
    for name in [n for n in names if n]:
        try:
            _nlp = spacy.load(name)  # ローカル導入済みモデルのみ読み込み
            log.info("NLPモデルを読み込みました")
            return _nlp
        except Exception:
            continue
    return None


def available() -> bool:
    return _load() is not None


def detect(text: str, max_len: int = 20000) -> Iterator[tuple[int, int, str, float]]:
    nlp = _load()
    if nlp is None or not text.strip():
        return
    # 長文は分割（モデルのメモリ使用量抑制）
    for offset in range(0, len(text), max_len):
        chunk = text[offset:offset + max_len]
        try:
            doc = nlp(chunk)
        except Exception:
            log.warning("NLP解析に失敗した区間をスキップしました")
            continue
        for ent in doc.ents:
            cat: Optional[str] = LABEL_MAP.get(ent.label_)
            if cat and len(ent.text.strip()) >= 2:
                yield offset + ent.start_char, offset + ent.end_char, cat, 0.6
