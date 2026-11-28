"""ルールパック作成ツール（インターネットに接続できるPCで実行）。

公開データ・組織データを取得/読み込みし、SecMask 用のルールパック（*.smpack）を作成する。
SecMask 本体には通信機能を持たせないため、取得処理はこのツールに分離している。

例:
  # 署名鍵の作成（初回のみ。秘密鍵は厳重に保管し、公開鍵をSecMaskの「信頼する鍵」に登録）
  python tools/build_rulepack.py keygen --out keys/secmask_pack

  # 公開データパック（シークレット形式・人名辞書・法人名）
  python tools/build_rulepack.py build --pack-id public --name "公開データ" --gitleaks auto \\
      --jmnedict JMnedict.xml.gz --houjin 00_zenkoku_all.zip --out inbox/ --sign-key keys/secmask_pack.pem

  # 組織辞書パック（顧客マスタ・社員名簿など）
  python tools/build_rulepack.py build --pack-id org --name "組織辞書" \\
      --org-csv 顧客一覧.csv:顧客名:CUSTOMER --org-csv 社員名簿.csv:氏名:PERSON --out inbox/

自動化: Windows のタスクスケジューラで定期実行し、出力先を SecMask の受信フォルダ（共有フォルダ等）にする。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import re
import sys
import tomllib
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secmask.core.categories import CATEGORIES  # noqa: E402
from secmask.core.masking import corp_core  # noqa: E402
from secmask.core.rulepack import FORMAT, generate_keypair, seal  # noqa: E402

GITLEAKS_URL = "https://raw.githubusercontent.com/gitleaks/gitleaks/master/config/gitleaks.toml"
JMNEDICT_URL = "https://ftp.edrdg.org/pub/Nihongo/JMnedict.xml.gz"  # 取得できない場合は手動ダウンロードしたファイルを指定
MAX_DOWNLOAD = 300 * 1024 * 1024
POSIX = {"[:alnum:]": "a-zA-Z0-9", "[:alpha:]": "a-zA-Z", "[:digit:]": "0-9", "[:upper:]": "A-Z",
         "[:lower:]": "a-z", "[:space:]": r"\s", "[:xdigit:]": "0-9A-Fa-f", "[:word:]": r"\w", "[:punct:]": r"!-/:-@\[-`{-~"}


def fetch(src: str, default_url: str = "") -> tuple[bytes, dict]:
    """'auto' なら既定URL、http(s):// ならダウンロード、それ以外はローカルファイル。"""
    url = default_url if src == "auto" else src
    if url.startswith("http://") or url.startswith("https://"):
        if not url.startswith("https://"):
            raise SystemExit(f"HTTPS 以外のURLは使用できません: {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "secmask-rulepack-builder/1.0"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read(MAX_DOWNLOAD + 1)
        if len(data) > MAX_DOWNLOAD:
            raise SystemExit("ダウンロードサイズが上限を超えました")
        origin = url
    else:
        data = Path(src).read_bytes()
        origin = f"file:{Path(src).name}"
    meta = {"url": origin, "retrieved_at": dt.datetime.now().isoformat(timespec="seconds"),
            "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    return data, meta


# ------------------------------------------------------------------ gitleaks
def go_to_python_regex(rx: str) -> tuple[str, str]:
    """Go(RE2)正規表現を Python 用に変換。途中の (?i) は全体の大文字小文字無視に寄せる（検出が広がる＝安全側）。"""
    flags = ""
    if "(?i)" in rx:
        rx = rx.replace("(?i)", "")
        flags = "i"
    rx = rx.replace(r"\z", r"\Z")
    for k, v in POSIX.items():
        rx = rx.replace(k, v)
    return rx, flags


def gitleaks_category(rid: str) -> str:
    r = rid.lower()
    if "private-key" in r:
        return "PRIVATE_KEY"
    if "refresh" in r:
        return "REFRESH_TOKEN"
    if "password" in r or "passwd" in r:
        return "PASSWORD"
    if "auth-header" in r or "authorization" in r:
        return "AUTH_HEADER"
    if "client-secret" in r or "secret" in r:
        return "CLIENT_SECRET"
    if "token" in r or "pat" in r.split("-") or "jwt" in r:
        return "ACCESS_TOKEN"
    return "API_KEY"


def from_gitleaks(data: bytes, pack_id: str, log) -> list[dict]:
    cfg = tomllib.loads(data.decode("utf-8"))
    rules, skipped = [], 0
    for r in cfg.get("rules", []):
        if "regex" not in r:
            skipped += 1  # パス条件のみのルール等
            continue
        pat, flags = go_to_python_regex(r["regex"])
        try:
            compiled = re.compile(pat, re.I if flags else 0)
        except re.error:
            skipped += 1
            continue
        group = r.get("secretGroup") or ("any" if compiled.groups else 0)
        rules.append({
            "id": f"pk:{pack_id}:gitleaks:{r['id']}", "name": f"[gitleaks] {r.get('description', r['id'])[:80]}",
            "category": gitleaks_category(r["id"]), "type": "regex", "pattern": pat, "flags": flags,
            "group": group, "confidence": 0.9 if r.get("entropy") else 0.85,
            "validator": f"entropy>={r['entropy']}" if r.get("entropy") else "",
            "keywords": r.get("keywords", []), "detect_method": "認証情報特徴", "enabled": True,
        })
    log(f"  gitleaks: {len(rules)} ルールを変換（Python非互換等で {skipped} 件スキップ）")
    return rules


# ------------------------------------------------------------------ JMnedict（人名辞書）
def from_jmnedict(data: bytes, log, max_len: int = 4) -> list[str]:
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    text = data.decode("utf-8", "replace")
    out = set()
    for m in re.finditer(r"<entry>(.*?)</entry>", text, re.S):
        body = m.group(1)
        if "&surname;" not in body:
            continue
        for keb in re.findall(r"<keb>([^<]+)</keb>", body):
            if 1 <= len(keb) <= max_len and re.fullmatch(r"[一-龥々]+", keb):
                out.add(keb)
    log(f"  JMnedict: 姓 {len(out)} 件（敬称付きの記載のみに使用）")
    return sorted(out)


# ------------------------------------------------------------------ 法人番号公表サイト
def from_houjin(data: bytes, log, name_col=6, process_col=2, pref_col=9, min_core=4, prefs=None, stop=()) -> list[str]:
    blobs = []
    if data[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for n in z.namelist():
                if n.lower().endswith(".csv"):
                    blobs.append(z.read(n))
    else:
        blobs.append(data)
    out, rows = set(), 0
    closed = {"21", "71", "81", "99"}  # 登記記録の閉鎖・吸収合併・商号抹消・削除
    for b in blobs:
        try:
            text = b.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = b.decode("cp932", "replace")
        for row in csv.reader(io.StringIO(text)):
            if len(row) <= max(name_col, process_col, pref_col):
                continue
            rows += 1
            if row[process_col].strip() in closed:
                continue
            if prefs and row[pref_col].strip() not in prefs:
                continue
            core = corp_core(row[name_col].strip())
            if len(core) >= min_core and core not in stop and not re.fullmatch(r"[ァ-ヴー・\s]+", core):
                out.add(core)
    log(f"  法人番号データ: {rows} 行から法人名（法人格を除く）{len(out)} 件")
    return sorted(out)


# ------------------------------------------------------------------ 組織CSV
def from_org_csv(spec: str, log) -> tuple[str, list[str]]:
    path, col, cat = (spec.split(":") + ["", ""])[:3]
    cat = cat or "CUSTOM"
    if cat not in CATEGORIES:
        raise SystemExit(f"未知の分類: {cat}")
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp932")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return cat, []
    idx = rows[0].index(col) if col in rows[0] else 0
    words = sorted({r[idx].strip() for r in rows[1:] if len(r) > idx and len(r[idx].strip()) >= 2})
    log(f"  組織CSV {Path(path).name}［{col or '1列目'}］: {len(words)} 語 → {CATEGORIES[cat].name}")
    return cat, words


def build(a) -> int:
    log = print
    pid = a.pack_id
    version = a.version or dt.datetime.now().strftime("%Y.%m.%d.%H%M")
    pack = {"format": FORMAT, "pack_id": pid, "name": a.name or pid, "pack_version": version,
            "created_at": dt.datetime.now().isoformat(timespec="seconds"), "sources": [], "rules": [],
            "dictionaries": [], "surnames": [], "exclusions": [], "disable_rules": []}
    log(f"ルールパック作成: {pid} v{version}")
    if a.gitleaks:
        data, meta = fetch(a.gitleaks, GITLEAKS_URL)
        pack["rules"] += from_gitleaks(data, pid, log)
        pack["sources"].append({"name": "gitleaks default rules", "license": "MIT", **meta})
    if a.jmnedict:
        data, meta = fetch(a.jmnedict, JMNEDICT_URL)
        pack["surnames"] = from_jmnedict(data, log)
        pack["sources"].append({"name": "JMnedict (EDRDG)", "license": "CC BY-SA 4.0（EDRDG ライセンス・表示義務あり）", **meta})
    if a.houjin:
        stop = set(Path(a.houjin_stoplist).read_text(encoding="utf-8").split()) if a.houjin_stoplist else set()
        names = []
        for src in a.houjin:
            data, meta = fetch(src)
            names += from_houjin(data, log, min_core=a.houjin_min_core,
                                 prefs=set(a.houjin_pref) if a.houjin_pref else None, stop=stop)
            pack["sources"].append({"name": "国税庁 法人番号公表サイト 基本3情報", "license": "公共データ利用規約（PDL1.0）・出典の記載が必要", **meta})
        pack["dictionaries"].append({"id": f"pk:{pid}:houjin", "name": "法人名辞書（法人番号公表サイト）",
                                     "category": "COMPANY", "confidence": 0.5, "entries": sorted(set(names))})
    for i, spec in enumerate(a.org_csv or []):
        cat, words = from_org_csv(spec, log)
        pack["dictionaries"].append({"id": f"pk:{pid}:org{i + 1}", "name": f"組織辞書 {Path(spec.split(':')[0]).name}",
                                     "category": cat, "confidence": 0.95, "entries": words})
        pack["sources"].append({"name": f"組織データ {Path(spec.split(':')[0]).name}", "license": "社内"})
    for e in a.exclude or []:
        pack["exclusions"].append(e)
    key = Path(a.sign_key).read_bytes() if a.sign_key else None
    seal(pack, key)
    out = Path(a.out)
    if out.is_dir() or a.out.endswith(("/", "\\")):
        out.mkdir(parents=True, exist_ok=True)
        out = out / f"{pid}_{version}.smpack"
    payload = json.dumps(pack, ensure_ascii=False).encode("utf-8")
    if a.gzip:
        payload = gzip.compress(payload)
    tmp = out.with_suffix(out.suffix + ".partial")
    tmp.write_bytes(payload)
    tmp.replace(out)  # 受信フォルダで書きかけのファイルを読ませない
    log(f"作成しました: {out}（{'署名あり' if key else '署名なし'}、{len(payload) // 1024:,} KB）")
    return 0


def keygen(a) -> int:
    pem, pub = generate_keypair()
    base = Path(a.out)
    base.parent.mkdir(parents=True, exist_ok=True)
    Path(str(base) + ".pem").write_bytes(pem)
    Path(str(base) + ".pub.txt").write_text(pub, encoding="utf-8")
    print(f"秘密鍵: {base}.pem（厳重に保管）\n公開鍵: {pub}\n→ SecMask の「ルールパック」タブで「信頼する鍵」に登録してください")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="SecMask ルールパック作成ツール")
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("build", help="ルールパックを作成")
    b.add_argument("--pack-id", required=True, help="英小文字・数字・-_（例: public, org）")
    b.add_argument("--name", default="")
    b.add_argument("--version", default="", help="既定: 日時（YYYY.MM.DD.HHMM）")
    b.add_argument("--gitleaks", help="'auto'（GitHubから取得）または gitleaks.toml のパス/URL")
    b.add_argument("--jmnedict", help="'auto' または JMnedict.xml(.gz) のパス/URL")
    b.add_argument("--houjin", action="append", help="法人番号公表サイトの全件/都道府県別 CSV または ZIP（複数可）")
    b.add_argument("--houjin-min-core", type=int, default=4, help="法人格を除いた名称の最小文字数（短い一般語の誤検出防止）")
    b.add_argument("--houjin-pref", action="append", help="都道府県名で絞り込み（例: 東京都）")
    b.add_argument("--houjin-stoplist", help="除外する法人名（1行1語）")
    b.add_argument("--org-csv", action="append", help="組織データ CSV: パス:列名:分類ID（例: 顧客.csv:顧客名:CUSTOMER）")
    b.add_argument("--exclude", action="append", help="除外語（取り込み時に個別承認が必要）")
    b.add_argument("--sign-key", help="Ed25519 秘密鍵（PEM）")
    b.add_argument("--gzip", action="store_true", help="gzip 圧縮して出力")
    b.add_argument("--out", required=True, help="出力ファイルまたはフォルダ")
    k = sp.add_parser("keygen", help="署名鍵の作成")
    k.add_argument("--out", required=True, help="出力先（拡張子なし）")
    a = ap.parse_args(argv)
    return build(a) if a.cmd == "build" else keygen(a)


if __name__ == "__main__":
    sys.exit(main())
