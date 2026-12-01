"""検出ルール・マスキングプロファイル・辞書の管理（要件9）。

設定は JSON で保存する（人が読める・差分管理やエクスポートが容易なため SQLite ではなく JSON を採用）。
組み込みルールはコードに定義し、プロファイル単位で有効/無効のみを保存する。
利用者定義ルール・辞書・除外辞書は settings.json に保存する。
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from .categories import (CATEGORIES, CREDENTIAL_ALLOWED_METHODS, GROUP_PERSONAL, GROUP_SECRET,
                         GROUP_SERVICENOW, get_category)
from .default_rules import BUILTIN_RULES, DEFAULT_EXCLUSIONS
from .models import Method

CONFIG_VERSION = 2  # v1.4.0: llm.mode / llm.bedrock / llm.pricing / llm.budget を追加（旧形式はそのまま読める）


@dataclass
class Rule:
    id: str
    name: str
    category: str
    type: str = "regex"            # regex / context / dictionary / builtin
    pattern: str = ""
    flags: str = ""                # i / m / s
    group: object = 0              # int または "any"
    validator: str = ""
    confidence: float = 0.8
    enabled: bool = True           # 既定の有効状態（プロファイルで上書き）
    labels: list = field(default_factory=list)
    value: str = "token"           # context の値種別
    entries: list = field(default_factory=list)  # dictionary
    builtin: str = ""              # builtin 検出器名
    detect_method: str = ""
    builtin_rule: bool = False     # True: 組み込み（パターン編集不可）
    description: str = ""
    keywords: list = field(default_factory=list)  # いずれかを含む場合のみ正規表現を評価（高速化）
    source: str = ""               # 取得元（"pack:<id>" 等）。パック由来は編集不可

    @classmethod
    def from_dict(cls, d: dict) -> "Rule":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        known.setdefault("id", "")
        known.setdefault("name", "利用者定義ルール")
        known.setdefault("category", "CUSTOM")
        return cls(**known)

    def to_dict(self) -> dict:
        return asdict(self)

    def validate(self) -> Optional[str]:
        """利用者入力ルールの検査。問題があればメッセージを返す。"""
        if self.category not in CATEGORIES:
            return f"未知の分類です: {self.category}"
        if self.type == "regex":
            if not self.pattern:
                return "正規表現が空です"
            try:
                rx = re.compile(self.pattern)
            except re.error as e:
                return f"正規表現の誤り: {e}"
            if rx.match(""):
                return "空文字列に一致する正規表現は登録できません（全文マスクの危険）"
            if len(self.pattern) > 2000:
                return "正規表現が長すぎます（2000文字以内）"
        if self.type == "dictionary" and not self.entries:
            return "辞書の語句が空です"
        if self.type == "context" and not self.labels:
            return "項目名ラベルが空です"
        if not 0 < float(self.confidence) <= 1:
            return "確信度は 0〜1 の範囲で指定してください"
        return None


@dataclass
class CategorySetting:
    enabled: bool = True
    method: str = Method.PSEUDONYM.value
    fixed_text: str = "********"
    custom_text: str = ""
    keep_head: int = 1
    keep_tail: int = 0
    mask_char: str = "*"


@dataclass
class Profile:
    id: str
    name: str
    description: str = ""
    categories: dict = field(default_factory=dict)   # cat_id -> CategorySetting(dict)
    rule_overrides: dict = field(default_factory=dict)  # rule_id -> bool
    dictionary: list = field(default_factory=list)   # [{"text":..., "category":...}]
    exclusions: list = field(default_factory=list)   # プロファイル固有の除外語
    min_confidence: float = 0.4    # これ未満の候補は破棄
    review_below: float = 0.6      # これ未満は「要確認」
    ocr: bool = True
    builtin_profile: bool = False
    risk_overrides: dict = field(default_factory=dict)  # 分類ID -> "最高"/"高"/"中"/"低"
    roster_threshold: int = 20     # この人数以上の氏名を含むファイルは「名簿」としてリスク最高

    def cat(self, cid: str) -> CategorySetting:
        d = self.categories.get(cid)
        if d is None:
            c = get_category(cid)
            return CategorySetting(method=c.default_method.value)
        return CategorySetting(**d) if isinstance(d, dict) else d

    def set_cat(self, cid: str, cs: CategorySetting) -> None:
        c = get_category(cid)
        if c.is_credential and Method(cs.method) not in CREDENTIAL_ALLOWED_METHODS:
            cs.method = Method.FIXED.value  # 認証情報は固定文字置換/完全削除に限定
        self.categories[cid] = asdict(cs)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Profile":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        p = cls(**known)
        # 認証情報の方式制約を読み込み時にも強制
        for cid in list(p.categories):
            p.set_cat(cid, p.cat(cid))
        return p


def _default_categories(enabled_fn, method_fn=None) -> dict:
    out = {}
    for cid, c in CATEGORIES.items():
        cs = CategorySetting(enabled=enabled_fn(c), method=(method_fn(c) if method_fn else c.default_method).value)
        if cid in ("EMAIL", "PHONE"):
            cs.keep_head, cs.keep_tail = 0, 4
        out[cid] = asdict(cs)
    return out


def default_profiles() -> list[Profile]:
    all_on = _default_categories(lambda c: True)
    vendor_off = {"AMOUNT", "CONTRACT", "DEPARTMENT", "LOCATION", "SN_SYS_ID", "PROJECT"}
    vendor = _default_categories(lambda c: c.id not in vendor_off)
    personal = _default_categories(lambda c: c.group in (GROUP_PERSONAL, GROUP_SECRET) or c.id == "CUSTOM")
    return [
        Profile("external", "社外共有用", "社外へ資料を渡す場合。全分類を検出し、意味を保つ仮名化を基本とする。",
                all_on, builtin_profile=True),
        Profile("genai", "生成AI投入用", "生成AIへ入力する場合。全分類を検出し、文脈理解のため仮名化（形式維持）を基本とする。",
                copy.deepcopy(all_on), min_confidence=0.35, builtin_profile=True),
        Profile("vendor", "ベンダー問い合わせ用",
                "製品ベンダーへの問い合わせ。技術的な再現に必要な構造は残し、顧客・個人・接続情報を伏せる。"
                "金額・契約・部署・拠点・プロジェクト名・sys_id は既定で対象外。", vendor, builtin_profile=True),
        Profile("personal", "個人情報のみ",
                "個人情報だけを対象とする。ただし漏えい時の被害が大きい認証情報は安全のため既定で対象に含める。",
                personal, builtin_profile=True),
        Profile("custom", "カスタム設定", "利用者が自由に調整するためのプロファイル（初期値は社外共有用と同じ）。",
                copy.deepcopy(all_on)),
    ]


def legacy_config_dir() -> Path:
    """v1.3.x までの設定フォルダ（v1.4.0 は読み取りのみ。書き込まない）。"""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "SecMask"
    return Path.home() / ".config" / "secmask"


CONFIG_SUFFIX = "-1.6"  # v1.6.x 専用の設定フォルダ（%APPDATA%\SecMask-1.6）
PREVIOUS_SUFFIXES = ("-1.5", "-1.4")  # 初回起動時に設定を引き継ぐ旧版（新しい順。最後に v1.3.x の SecMask を見る）
PORTABLE_MARKER = "portable.txt"  # ポータブル版（ZIP）の実行ファイルと同じフォルダに置く目印


def portable_config_dir(exe_dir: Path | None = None) -> Path | None:
    """ポータブル版なら、実行ファイルと同じフォルダの data\\ を設定フォルダにする。

    目印（portable.txt）があるときだけ有効。インストーラー版には目印を入れない。
    設定・辞書・ログ・処理履歴はすべて data\\ に保存され、%APPDATA% は使わない。
    """
    if exe_dir is None:
        if not getattr(sys, "frozen", False):
            return None
        exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / PORTABLE_MARKER).is_file():
        return exe_dir / "data"
    return None


def default_config_dir() -> Path:
    """この版の設定フォルダ。旧版（v1.5.x / v1.4.x / v1.3.x）と別にし、新版の起動で旧版の設定・辞書・履歴が変わらないようにする。

    初回起動時は、直前の版（v1.5 → v1.4 → v1.3 の順で最初に見つかったもの）の設定を複製する（旧フォルダは読み取りのみ）。
    """
    env = os.environ.get("SECMASK_CONFIG_DIR")
    if env:
        return Path(env)
    portable = portable_config_dir()
    if portable is not None:
        return portable          # ポータブル版：%APPDATA% を読み書きしない（インストーラー版と競合しない）
    legacy = legacy_config_dir()
    new = legacy.parent / (legacy.name + CONFIG_SUFFIX)
    for old in [legacy.parent / (legacy.name + s) for s in PREVIOUS_SUFFIXES] + [legacy]:
        if (old / "settings.json").exists():
            migrate_legacy_config(old, new)
            break
    return new


def migrate_legacy_config(old: Path, new: Path) -> bool:
    """初回起動時、旧版の設定・辞書・ルールパックを新しいフォルダへ複製する（旧フォルダは変更しない）。

    複製した settings.json は settings.v1.3-backup.json としても残し、移行前の状態に戻せるようにする。
    ログは複製しない。新フォルダに settings.json が既にあれば何もしない。
    """
    try:
        if (new / "settings.json").exists() or not (old / "settings.json").exists():
            return False
        import shutil
        new.mkdir(parents=True, exist_ok=True)
        for item in old.iterdir():
            if item.name in ("logs",) or item.name.endswith(".tmp"):
                continue
            dst = new / item.name
            if item.is_dir():
                shutil.copytree(item, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dst)
        # 移行前の設定の控え（名前は v1.4.0 と互換。どの版から移行したかは MIGRATED_FROM.txt に記録）
        shutil.copy2(old / "settings.json", new / "settings.v1.3-backup.json")
        from .. import __version__
        (new / "MIGRATED_FROM.txt").write_text(f"SecMask v{__version__}: 初回起動時に {old} から設定を複製しました（旧フォルダは変更していません）。\n",
                                               encoding="utf-8")
        return True
    except OSError:
        return False


class ConfigStore:
    """設定の読み書き。マスキング対応表はここには保存しない（要件7）。"""

    def __init__(self, path: Optional[Path] = None):
        self.dir = Path(path) if path else default_config_dir()
        self.file = self.dir / "settings.json"
        self.builtin_rules = [Rule.from_dict(d) for d in BUILTIN_RULES]
        self.custom_rules: list[Rule] = []
        self.profiles: list[Profile] = default_profiles()
        self.global_exclusions: list[str] = list(DEFAULT_EXCLUSIONS)
        self.settings: dict = {
            "tesseract_cmd": "", "ocr_lang": "jpn+eng", "last_profile": "external",
            "llm": {"enabled": False, "backend": "llama_cpp", "model_path": "", "ollama_url": "http://127.0.0.1:11434",
                    "ollama_model": "", "detect": True, "assess": True, "n_ctx": 4096,
                    # v1.4.0: 利用モード（local / aws_standard / aws_precise / aws_claude）。enabled=False なら AI 無効
                    "mode": "local",
                    "bedrock": {
                        "allow_external_send": False,      # AWS への文書送信の許可（既定は不許可）
                        "profile": "", "region": "ap-northeast-1",
                        "primary_model": "jp.amazon.nova-2-lite-v1:0",        # 一次検出（低コスト）
                        "secondary_model": "jp.anthropic.claude-sonnet-4-6",  # 追加検査（文脈判断）
                        "timeout": 60, "max_retries": 3,
                        "redact_before_send": "credentials",  # 送信前の伏せ字化: credentials / detected / none
                        "categories": [],                     # AI に探させる分類（空はすべて）
                        "escalate_high_risk": True,           # 高リスクの情報があれば追加検査
                        "escalate_ambiguous": True,           # 一次検出の確信度が低い候補があれば追加検査
                        "ambiguous_below": 0.7,
                        "escalate_keywords": [],              # この語を含む区間は追加検査
                        "sample_rate": 0.1,                   # 見落とし評価のため一部の文書を独立に追加検査
                        "deep_scan": False,                   # すべての区間を追加検査（詳細検査）
                        "blocked_markers": ["AWS送信禁止", "外部AI禁止", "クラウド利用禁止"],  # 含む文書は送信しない
                        "blocked_profiles": [],               # この用途では AWS を使わない
                        "local_for_blocked": True,            # 送信禁止の文書はローカルAI（設定済みなら）で確認
                    },
                    "pricing": {},   # モデルID → {"input": USD/100万トークン, "output": ...}（既定値は core/usage.py）
                    "budget": {"usd_jpy": 155.0, "per_file_jpy": 100.0, "per_job_jpy": 500.0,
                               "monthly_jpy": 3000.0, "on_limit": "stop_ai"}},
            "pack_inbox": "", "trusted_pack_keys": [], "packs": {},
            "feedback": [],          # 手動対応の学習候補（承認待ち）
            "ui": {"font_scale": 1.0, "high_contrast": False},
        }
        self.load()
        from .rulepack import PackManager
        self.packs = PackManager(self)

    # ---------------- 永続化 ----------------
    def load(self) -> None:
        if not self.file.exists():
            return
        try:
            # utf-8-sig：メモ帳等で保存して先頭に BOM が付いた設定ファイルも読めるようにする（v1.4.0）
            data = json.loads(self.file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return  # 破損時は既定値で起動（元ファイルは残す）
        self._apply(data)

    def _apply(self, data: dict) -> None:
        self.custom_rules = [Rule.from_dict(r) for r in data.get("custom_rules", [])]
        for r in self.custom_rules:
            r.builtin_rule = False
        if data.get("profiles"):
            loaded = [Profile.from_dict(p) for p in data["profiles"]]
            ids = {p.id for p in loaded}
            # 組み込みプロファイルが消えていれば補完
            loaded += [p for p in default_profiles() if p.id not in ids and p.builtin_profile]
            self.profiles = loaded
        if "global_exclusions" in data:
            self.global_exclusions = list(data["global_exclusions"])
        if isinstance(data.get("settings"), dict):
            for k, v in data["settings"].items():
                if isinstance(v, dict) and isinstance(self.settings.get(k), dict):
                    for k2, v2 in v.items():  # 2階層目（llm.bedrock / llm.budget 等）も既定値に重ねる
                        cur = self.settings[k].get(k2)
                        if isinstance(v2, dict) and isinstance(cur, dict):
                            cur.update(v2)
                        else:
                            self.settings[k][k2] = v2
                else:
                    self.settings[k] = v

    def to_dict(self) -> dict:
        return {
            "version": CONFIG_VERSION,
            "custom_rules": [r.to_dict() for r in self.custom_rules],
            "profiles": [p.to_dict() for p in self.profiles],
            "global_exclusions": self.global_exclusions,
            "settings": self.settings,
        }

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.file)

    def export_to(self, path: str) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    def import_from(self, path: str) -> None:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or "profiles" not in data:
            raise ValueError("SecMask の設定ファイルではありません")
        for r in data.get("custom_rules", []):
            err = Rule.from_dict(r).validate()
            if err:
                raise ValueError(f"ルール「{r.get('name', '?')}」: {err}")
        self._apply(data)

    # ---------------- 参照 ----------------
    def pack_rules(self) -> list[Rule]:
        out = []
        for pack, info in self.packs.active_packs():
            for d in pack.get("rules", []):
                r = Rule.from_dict(d)
                r.builtin_rule, r.source = True, f"pack:{pack['pack_id']}"
                out.append(r)
        return out

    def pack_surnames(self) -> set:
        s = set()
        for pack, _ in self.packs.active_packs():
            s.update(pack.get("surnames", []))
        return s

    def all_rules(self) -> list[Rule]:
        return self.builtin_rules + self.custom_rules + self.pack_rules()

    def profile(self, pid: str) -> Profile:
        for p in self.profiles:
            if p.id == pid:
                return p
        return self.profiles[0]

    def rule_enabled(self, profile: Profile, rule: Rule) -> bool:
        if rule.id in profile.rule_overrides:
            return bool(profile.rule_overrides[rule.id])  # 手動設定が最優先
        for _, info in self.packs.active_packs():
            if rule.id in info.get("approved_disables", []):
                return False
        return rule.enabled

    def active_rules(self, profile: Profile) -> list[Rule]:
        out = []
        for r in self.all_rules():
            if not self.rule_enabled(profile, r):
                continue
            if not profile.cat(r.category).enabled:
                continue
            out.append(r)
        # プロファイルのマスキング辞書を辞書ルールとして追加
        by_cat: dict[str, list[str]] = {}
        for e in profile.dictionary:
            if e.get("text"):
                by_cat.setdefault(e.get("category", "CUSTOM"), []).append(e["text"])
        for cat, words in by_cat.items():
            out.append(Rule(id=f"dict:{cat}", name=f"マスキング辞書（{get_category(cat).name}）", category=cat,
                            type="dictionary", entries=words, confidence=0.99, detect_method="マスキング辞書"))
        # ルールパックの辞書（組織辞書・公開データ）
        for pack, info in self.packs.active_packs():
            for d in pack.get("dictionaries", []):
                rid = d["id"]
                if not self.rule_enabled(profile, Rule(id=rid, name="", category=d.get("category", "CUSTOM"))):
                    continue
                if not profile.cat(d.get("category", "CUSTOM")).enabled:
                    continue
                out.append(Rule(id=rid, name=d.get("name", rid), category=d.get("category", "CUSTOM"),
                                type="dictionary", entries=d.get("entries", []),
                                confidence=float(d.get("confidence", 0.6)), detect_method="マスキング辞書",
                                source=f"pack:{pack['pack_id']}"))
        return out

    def pack_dictionaries(self) -> list[tuple[str, dict]]:
        return [(pack["pack_id"], d) for pack, _ in self.packs.active_packs() for d in pack.get("dictionaries", [])]

    def exclusions(self, profile: Profile) -> list[str]:
        approved = [e for _, info in self.packs.active_packs() for e in info.get("approved_exclusions", [])]
        return self.global_exclusions + list(profile.exclusions) + approved

    # ---------------- 手動対応の学習候補 ----------------
    def add_feedback(self, candidates: list[dict], profile_id: str) -> int:
        """候補を承認待ちリストへ追加（同じ候補は回数を加算）。既に登録済みのものは除く。"""
        import datetime as _dt
        fb = self.settings.setdefault("feedback", [])
        p = self.profile(profile_id)
        known_dict = {e.get("text") for e in p.dictionary}
        known_excl = set(p.exclusions) | set(self.global_exclusions)
        now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        added = 0
        from .categories import get_category
        for c in candidates:
            if get_category(c.get("category", "CUSTOM")).is_credential:
                continue  # v1.4.0: パスワード・APIキー等の秘密情報そのものは学習候補として保存しない
            if c["kind"] == "dictionary" and c["text"] in known_dict:
                continue
            if c["kind"] == "exclusion" and c["text"] in known_excl:
                continue
            hit = next((x for x in fb if x["kind"] == c["kind"] and x["text"] == c["text"]
                        and x.get("profile") == profile_id), None)
            if hit:
                hit["count"] = hit.get("count", 1) + 1
                hit["last"] = now
            else:
                fb.append({**c, "profile": profile_id, "count": 1, "last": now})
                added += 1
        return added

    def approve_feedback(self, indexes: list[int]) -> int:
        fb = self.settings.get("feedback", [])
        n = 0
        for i in sorted(set(indexes), reverse=True):
            if 0 <= i < len(fb):
                c = fb.pop(i)
                p = self.profile(c.get("profile", "external"))
                if c["kind"] == "dictionary":
                    if c["text"] not in {e.get("text") for e in p.dictionary}:
                        p.dictionary.append({"text": c["text"], "category": c.get("category", "CUSTOM")})
                else:
                    if c["text"] not in p.exclusions:
                        p.exclusions.append(c["text"])
                n += 1
        return n

    def reject_feedback(self, indexes: list[int]) -> None:
        fb = self.settings.get("feedback", [])
        for i in sorted(set(indexes), reverse=True):
            if 0 <= i < len(fb):
                fb.pop(i)

    def new_profile(self, name: str, base: Optional[Profile] = None) -> Profile:
        src = base or self.profile("external")
        p = Profile.from_dict(copy.deepcopy(src.to_dict()))
        p.id = "p_" + uuid.uuid4().hex[:8]
        p.name = name
        p.builtin_profile = False
        self.profiles.append(p)
        return p

    def delete_profile(self, pid: str) -> None:
        p = self.profile(pid)
        if p.builtin_profile:
            raise ValueError("初期設定のプロファイルは削除できません")
        self.profiles = [x for x in self.profiles if x.id != pid]

    def add_rule(self, rule: Rule) -> None:
        err = rule.validate()
        if err:
            raise ValueError(err)
        if not rule.id or any(r.id == rule.id for r in self.all_rules()):
            rule.id = "c_" + uuid.uuid4().hex[:8]
        rule.builtin_rule = False
        self.custom_rules.append(rule)

    def update_rule(self, rule: Rule) -> None:
        err = rule.validate()
        if err:
            raise ValueError(err)
        for i, r in enumerate(self.custom_rules):
            if r.id == rule.id:
                self.custom_rules[i] = rule
                return
        raise ValueError("組み込みルールは編集できません（有効/無効のみ変更可能）")

    def delete_rule(self, rid: str) -> None:
        if any(r.id == rid for r in self.builtin_rules):
            raise ValueError("組み込みルールは削除できません（無効化してください）")
        self.custom_rules = [r for r in self.custom_rules if r.id != rid]


def import_word_list(path: str) -> list[str]:
    """カスタム辞書のインポート（.txt: 1行1語 / .csv: 1列目）。"""
    from .textio import read_text_file
    text, _ = read_text_file(path)
    words = []
    for line in text.splitlines():
        w = line.split(",")[0].strip().strip('"')
        if w and not w.startswith("#"):
            words.append(w)
    return words
