"""ルールパック：公開データ等から作成した検出ルール・辞書を、検証・差分確認・承認のうえ取り込む仕組み。

運用（docs/14_ルールパック運用手順.md）:
  ネット接続PC  : tools/build_rulepack.py が公開データを取得・変換し *.smpack を作成（任意で電子署名）
  オフラインPC  : SecMask が受信フォルダの新しいパックを通知 → 利用者が差分を確認 → 承認したものだけ取り込む

安全設計:
  - 内容ハッシュ（SHA-256）で破損・改ざんを検知。信頼する公開鍵（Ed25519）が登録されていれば署名も検証
  - 正規表現は Python で再検証し、空一致・過度に長い・入れ子の量指定子（ReDoS の恐れ）を拒否
  - 検出を弱める変更（除外語の追加・ルールの無効化）は既定で取り込まず、1件ずつ明示承認が必要
  - 手動で設定した辞書・除外語・プロファイルは上書きしない（優先順位: 手動 > 組織辞書 > 公開データ > 組み込み）
  - 旧版を保持し、ワンクリックで前の版へ戻せる
"""
from __future__ import annotations

import base64
import datetime as dt
import gzip
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .categories import CATEGORIES

FORMAT = "secmask-rulepack"
MAX_PACK_BYTES = 400 * 1024 * 1024
_NESTED_QUANT = re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)[+*{]")


class PackError(Exception):
    pass


def canonical_payload(pack: dict) -> bytes:
    body = {k: v for k, v in pack.items() if k not in ("signature", "content_sha256")}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def seal(pack: dict, private_key_pem: Optional[bytes] = None) -> dict:
    """内容ハッシュと（任意で）Ed25519署名を付与する。作成ツールが使用。"""
    payload = canonical_payload(pack)
    pack["content_sha256"] = hashlib.sha256(payload).hexdigest()
    pack.pop("signature", None)
    if private_key_pem:
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        key = load_pem_private_key(private_key_pem, password=None)
        pack["signature"] = {"alg": "ed25519", "public_key": public_key_b64(key.public_key()),
                             "value": base64.b64encode(key.sign(payload)).decode()}
    return pack


def public_key_b64(pub) -> str:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return base64.b64encode(pub.public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def generate_keypair() -> tuple[bytes, str]:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    return pem, public_key_b64(key.public_key())


def read_pack(path: str) -> dict:
    size = os.path.getsize(path)
    if size > MAX_PACK_BYTES:
        raise PackError("ルールパックが大きすぎます")
    raw = Path(path).read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
        if len(raw) > MAX_PACK_BYTES * 4:
            raise PackError("ルールパックの展開後サイズが大きすぎます")
    try:
        pack = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise PackError("ルールパックの形式が不正です")
    if not isinstance(pack, dict) or pack.get("format") != FORMAT:
        raise PackError("SecMask のルールパックではありません")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_\-]{1,40}", str(pack.get("pack_id", ""))):
        raise PackError("パックIDが不正です")
    return pack


@dataclass
class PackCheck:
    integrity: str = ""        # "OK" / "改ざんまたは破損"
    signature: str = ""        # "署名検証済み" / "署名なし" / "未登録の鍵で署名" / "署名不正"
    rejected_rules: list = field(default_factory=list)   # (rule_id, 理由)
    ok: bool = True

    @property
    def trusted(self) -> bool:
        return self.signature == "署名検証済み"


def verify(pack: dict, trusted_keys: list[str]) -> PackCheck:
    chk = PackCheck()
    payload = canonical_payload(pack)
    if hashlib.sha256(payload).hexdigest() != pack.get("content_sha256"):
        chk.integrity, chk.ok = "改ざんまたは破損", False
        return chk
    chk.integrity = "OK"
    sig = pack.get("signature")
    if not sig:
        chk.signature = "署名なし"
    else:
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            pub_b64 = sig.get("public_key", "")
            Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64)).verify(base64.b64decode(sig["value"]), payload)
            chk.signature = "署名検証済み" if pub_b64 in trusted_keys else "未登録の鍵で署名"
        except Exception:
            chk.signature, chk.ok = "署名不正", False
            return chk
    from .config import Rule
    for d in pack.get("rules", []):
        r = Rule.from_dict(d)
        err = r.validate()
        if not err and r.type == "regex" and _NESTED_QUANT.search(r.pattern):
            err = "入れ子の量指定子（処理が極端に遅くなる恐れ）"
        if not err and not str(r.id).startswith(f"pk:{pack['pack_id']}:"):
            err = "ルールIDがパックIDで始まっていません"
        if err:
            chk.rejected_rules.append((d.get("id", "?"), err))
    for dct in pack.get("dictionaries", []):
        if dct.get("category") not in CATEGORIES:
            chk.rejected_rules.append((dct.get("id", "?"), "未知の分類"))
    return chk


def _rule_sig(d: dict) -> tuple:
    return (d.get("type"), d.get("pattern"), d.get("category"), tuple(d.get("labels", [])), d.get("confidence"))


def diff(old: Optional[dict], new: dict) -> dict:
    """取り込み前に利用者へ示す差分。"""
    old = old or {}
    o_rules = {d["id"]: d for d in old.get("rules", [])}
    n_rules = {d["id"]: d for d in new.get("rules", [])}
    o_dicts = {d["id"]: set(d.get("entries", [])) for d in old.get("dictionaries", [])}
    dict_changes = []
    for d in new.get("dictionaries", []):
        n_set = set(d.get("entries", []))
        o_set = o_dicts.get(d["id"], set())
        added, removed = sorted(n_set - o_set), sorted(o_set - n_set)
        dict_changes.append({"id": d["id"], "name": d.get("name", d["id"]), "category": d.get("category"),
                             "total": len(n_set), "added": len(added), "removed": len(removed),
                             "added_sample": added[:20], "removed_sample": removed[:20]})
    o_sur, n_sur = set(old.get("surnames", [])), set(new.get("surnames", []))
    return {
        "old_version": old.get("pack_version"),
        "new_version": new.get("pack_version"),
        "rules_added": [n_rules[k] for k in n_rules.keys() - o_rules.keys()],
        "rules_removed": [o_rules[k] for k in o_rules.keys() - n_rules.keys()],
        "rules_changed": [n_rules[k] for k in n_rules.keys() & o_rules.keys() if _rule_sig(n_rules[k]) != _rule_sig(o_rules[k])],
        "dictionaries": dict_changes,
        "surnames_added": len(n_sur - o_sur), "surnames_total": len(n_sur),
        "exclusions": list(new.get("exclusions", [])),           # 検出を弱める：要個別承認
        "disable_rules": list(new.get("disable_rules", [])),     # 検出を弱める：要個別承認
        "sources": new.get("sources", []),
    }


class PackManager:
    """インストール済みパックの管理（ConfigStore と連携）。"""

    def __init__(self, store):
        self.store = store
        self.dir = Path(store.dir) / "packs"
        self._cache: dict[str, dict] = {}

    @property
    def registry(self) -> dict:
        return self.store.settings.setdefault("packs", {})

    def installed(self, pack_id: str) -> Optional[dict]:
        info = self.registry.get(pack_id)
        if not info:
            return None
        key = f"{pack_id}@{info['active']}"
        if key not in self._cache:
            p = self.dir / pack_id / f"{info['active']}.json"
            try:
                self._cache[key] = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
        return self._cache[key]

    def active_packs(self) -> list[tuple[dict, dict]]:
        out = []
        for pid, info in self.registry.items():
            if info.get("enabled", True):
                pk = self.installed(pid)
                if pk:
                    out.append((pk, info))
        return out

    def install(self, pack: dict, check: PackCheck, approved_exclusions: list[str], approved_disables: list[str]) -> None:
        if not check.ok:
            raise PackError("検証に失敗したルールパックは取り込めません")
        rejected = {rid for rid, _ in check.rejected_rules}
        pack = dict(pack)
        pack["rules"] = [r for r in pack.get("rules", []) if r.get("id") not in rejected]
        pack["dictionaries"] = [d for d in pack.get("dictionaries", []) if d.get("id") not in rejected]
        pid, ver = pack["pack_id"], re.sub(r"[^0-9A-Za-z.\-_]", "_", str(pack.get("pack_version", "0")))
        d = self.dir / pid
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{ver}.json").write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
        info = self.registry.get(pid, {"history": []})
        if ver not in info["history"]:
            info["history"].append(ver)
        info.update({"active": ver, "enabled": info.get("enabled", True), "name": pack.get("name", pid),
                     "signature": check.signature, "installed_at": dt.datetime.now().isoformat(timespec="seconds"),
                     "approved_exclusions": [e for e in approved_exclusions if e in pack.get("exclusions", [])],
                     "approved_disables": [r for r in approved_disables if r in pack.get("disable_rules", [])],
                     "sources": pack.get("sources", [])})
        info["history"] = info["history"][-5:]  # 直近5版を保持
        self.registry[pid] = info
        self._cache.clear()

    def rollback(self, pack_id: str) -> str:
        info = self.registry.get(pack_id)
        if not info or len(info.get("history", [])) < 2:
            raise PackError("戻せる前の版がありません")
        idx = info["history"].index(info["active"])
        if idx == 0:
            raise PackError("これより前の版はありません")
        info["active"] = info["history"][idx - 1]
        info["approved_exclusions"], info["approved_disables"] = [], []  # 弱める変更は再承認が必要
        self._cache.clear()
        return info["active"]

    def remove(self, pack_id: str) -> None:
        self.registry.pop(pack_id, None)
        self._cache.clear()

    def set_enabled(self, pack_id: str, on: bool) -> None:
        if pack_id in self.registry:
            self.registry[pack_id]["enabled"] = on

    def inbox_new(self) -> list[tuple[str, dict]]:
        """受信フォルダにある、未取り込みまたは新しい版のパック。"""
        inbox = self.store.settings.get("pack_inbox", "")
        if not inbox or not os.path.isdir(inbox):
            return []
        out = []
        for name in sorted(os.listdir(inbox)):
            if not name.endswith((".smpack", ".smpack.gz")):
                continue
            try:
                pk = read_pack(os.path.join(inbox, name))
            except (PackError, OSError):
                continue
            info = self.registry.get(pk["pack_id"])
            ver = str(pk.get("pack_version", ""))
            if not info or (ver not in info.get("history", []) and ver > str(info.get("active", ""))):
                out.append((os.path.join(inbox, name), pk))
        return out
