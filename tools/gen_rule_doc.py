"""組み込みルール定義から docs/07_マスキングルール定義.md を生成する。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secmask.core.categories import CATEGORIES, GROUPS  # noqa: E402
from secmask.core.config import default_profiles  # noqa: E402
from secmask.core.default_rules import BUILTIN_RULES, DEFAULT_EXCLUSIONS  # noqa: E402

TYPE = {"regex": "正規表現", "context": "項目名＋値", "dictionary": "辞書", "builtin": "組み込み検出器"}


def esc(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


out = ["# マスキングルール定義", "",
       "本書は `secmask/core/default_rules.py`・`categories.py`・`config.py` から自動生成しています"
       "（`python tools/gen_rule_doc.py`）。ルールは「⚙ 設定」画面の「検出ルール」で有効/無効の切替・追加ができます。リスクの判定基準は docs/13_リスク判定基準.md を参照してください。", "",
       "## 1. 分類（カテゴリ）定義", "",
       "優先度：検出範囲が重なった場合に優先される度合い（大きいほど優先）。仮名化の「@」付きは形式を保つ仮名を生成します。", "",
       "| 分類ID | 分類名 | グループ | リスク | 既定のマスキング方式 | 仮名の形式 | 優先度 |", "|---|---|---|---|---|---|---|"]
pseudo_desc = {"@email": "user001@example.invalid", "@phone": "000-0000-0001", "@postal": "000-0001",
               "@ip": "192.0.2.1 / 2001:db8::1（文書用アドレス）", "@mac": "00:00:5E:00:53:01",
               "@fqdn": "host001.example.invalid", "@url": "https://url001.example.invalid/", "@sysid": "000…001（32桁）"}
for g in GROUPS:
    for c in CATEGORIES.values():
        if c.group == g:
            ps = pseudo_desc.get(c.pseudo, (c.pseudo + "001") if c.pseudo else "（仮名化不可）")
            out.append(f"| {c.id} | {c.name} | {c.group} | {c.risk.value} | {c.default_method.value} | {esc(ps)} | {c.priority} |")
out += ["", "## 2. 検出ルール一覧", ""]
for g in GROUPS:
    rules = [r for r in BUILTIN_RULES if CATEGORIES[r["category"]].group == g]
    if not rules:
        continue
    out += [f"### {g}", "", "| ルールID | 名称 | 分類 | 方式 | 確信度 | 検証 | 内容 |", "|---|---|---|---|---|---|---|"]
    for r in rules:
        content = r.get("pattern") or ("ラベル: " + "、".join(r.get("labels", []))) or r.get("builtin", "")
        if r["type"] == "builtin":
            content = f"検出器: {r.get('builtin')}"
        if r["type"] == "context":
            content += f"（値の種類: {r.get('value')}）"
        out.append(f"| {r['id']} | {esc(r['name'])} | {CATEGORIES[r['category']].name} | {TYPE[r['type']]} | "
                   f"{r.get('confidence', 0.8)} | {r.get('validator', '') or '-'} | `{esc(content)}` |")
    out.append("")
out += ["## 3. 初期プロファイル", "", "| ID | 名称 | 説明 | 無効な分類 |", "|---|---|---|---|"]
for p in default_profiles():
    off = [CATEGORIES[c].name for c, v in p.categories.items() if not v["enabled"]]
    out.append(f"| {p.id} | {p.name} | {esc(p.description)} | {'、'.join(off) or 'なし'} |")
out += ["", "## 4. 除外辞書（初期値）", "",
        "次の語句は検出されてもマスキングしません（ServiceNow標準テーブル名・一般用語・名前空間URI等）。", "",
        "、".join(f"`{e}`" for e in DEFAULT_EXCLUSIONS), "",
        "## 5. 判定の仕組み", "",
        "1. 全ルールの候補を収集（正規表現・辞書・項目名＋値・姓辞書/敬称による固有表現抽出・認証情報特徴・任意のNLPモデル）",
        "2. 検証関数（Luhn・マイナンバー検査数字・IP妥当性・TLD判定等）で誤検出を除去",
        "3. 確信度がプロファイルの「最低確信度」未満の候補を破棄",
        "4. 範囲が重なる候補は 優先度 → 確信度 → 長さ の順で1つに決定",
        "5. 除外辞書に一致するものを除外",
        "6. 確信度が「要確認とする確信度」未満のものは ⚠要確認（既定ではマスキング対象のまま＝安全側）",
        "7. 選択された文字列を全ファイル・全要素から探し、未検出の出現箇所も同様に扱う（同一文字列伝播）。"
        "企業名は法人格を除いた名称（例: 架空商事）も伝播", ""]
Path(__file__).resolve().parents[1].joinpath("docs", "07_マスキングルール定義.md").write_text("\n".join(out), encoding="utf-8")
print("generated")
