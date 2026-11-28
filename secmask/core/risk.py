"""リスク判定（4段階：最高・高・中・低）。

基準（docs/13_リスク判定基準.md）:
  1. 分類ごとの基本リスク（個人情報保護法の区分・被害の直接性で設定。プロファイルで上書き可）
  2. 文脈による引き上げ
     E1 個人情報の集積    … 同じ行・段落に氏名＋他の個人情報が2種類以上 → 1段階引き上げ
     E2 要配慮個人情報    … 病歴・犯罪歴等の語と氏名が同じ箇所 → 最高
     E3 本番環境          … 「本番」「prod」等と同じ箇所のシステム情報 → 1段階引き上げ
     E4 認証情報との組合せ … 認証情報と同じ箇所の接続先・ユーザーID → 1段階引き上げ
  3. ファイル全体のリスク … 最大値、氏名の件数（名簿）、要配慮情報、AI評価の高い方
リスクは「実際に機密だった場合の影響度」であり、検出の確信度とは独立に扱う。
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Optional

from .categories import GROUP_ORG, GROUP_PERSONAL, GROUP_SECRET, GROUP_SERVICENOW, GROUP_SYSTEM, get_category
from .models import FileJob, Finding, Risk

# 分類ごとの基本リスクの根拠
BASIS = {
    "PERSONAL_ID": "個人識別符号（個人情報保護法 第2条第2項）。番号単体で本人を特定でき、法令上の取扱制限がある",
    "CREDIT_CARD": "決済情報。不正利用による金銭被害に直結する",
    "BANK": "金融情報。不正送金・詐欺に悪用されうる",
    "DB_CONN": "接続先と認証情報を含みうる。システムへの不正アクセスに直結する",
    "PERSON": "個人情報（特定の個人を識別できる情報）",
    "EMAIL": "個人情報（個人に到達できる連絡先）",
    "PHONE": "個人情報（個人に到達できる連絡先）",
    "ADDRESS": "個人情報（所在の特定につながる）",
    "BIRTHDATE": "個人情報（他の情報と組み合わせて本人確認に使われる）",
    "CUSTOMER": "取引先の秘密。守秘義務契約の対象になりやすい",
    "CUSTOM": "利用者が機密として指定した情報",
}
GROUP_BASIS = {
    GROUP_SECRET: "認証情報。システムへの不正アクセスに直結する",
    GROUP_PERSONAL: "個人情報（他の情報と組み合わせて個人を識別しうる）",
    GROUP_ORG: "業務上の機密（営業秘密・取引情報になりうる）",
    GROUP_SYSTEM: "システム構成情報（攻撃の足がかりになりうる）",
    GROUP_SERVICENOW: "顧客固有のシステム識別情報",
}
LOW_BASIS = "単独での影響は小さい（他の情報と組み合わさると影響が増す）"

PERSONAL_ATTRS = {"BIRTHDATE", "ADDRESS", "PHONE", "EMAIL", "PERSONAL_ID", "BANK", "CREDIT_CARD", "EMPLOYEE_ID",
                  "POSTAL"}
SYSTEM_TARGETS = {"IP_ADDRESS", "HOSTNAME", "FQDN", "URL", "INSTANCE", "TENANT_ID", "USER_ID", "SN_INSTANCE",
                  "SN_MID", "MAC_ADDRESS"}
SENSITIVE_WORDS = re.compile(
    r"病歴|病名|既往|診断|通院|入院|服薬|処方|障害者|障がい|身体障|精神|健康診断|検診結果|うつ|メンタル|休職|"
    r"犯罪|前科|前歴|逮捕|起訴|有罪|服役|被害届|信条|宗教|信仰|人種|民族|社会的身分|門地|本籍|"
    r"妊娠|出産|遺伝|ゲノム|DNA|労災|生活保護|性的指向")
PROD_WORDS = re.compile(r"本番|商用環境|プロダクション|production|(?<![a-z])prod(?![a-z])|(?<![a-z])prd(?![a-z])", re.I)


def base_risk(category: str, overrides: Optional[dict] = None) -> tuple[Risk, str]:
    cat = get_category(category)
    risk = cat.risk
    if overrides and overrides.get(category):
        try:
            risk = Risk(overrides[category])
        except ValueError:
            pass
        return risk, f"プロファイルの設定により「{risk.value}」"
    if category in BASIS:
        return risk, BASIS[category]
    if risk == Risk.LOW:
        return risk, LOW_BASIS
    return risk, GROUP_BASIS.get(cat.group, "")


class RiskAssessor:
    def __init__(self, profile=None, roster_threshold: int = 20):
        self.overrides = getattr(profile, "risk_overrides", {}) or {}
        self.roster_threshold = int(getattr(profile, "roster_threshold", roster_threshold) or roster_threshold)

    # ------------------------------------------------------------------
    def assess_job(self, job) -> None:
        for fj in job.files:
            self.assess_file(fj)

    def assess_file(self, fj: FileJob) -> None:
        segs = fj.segment_map()
        records: dict[tuple, list[Finding]] = defaultdict(list)
        record_text: dict[tuple, set] = defaultdict(set)
        # 表形式（Excel/CSV）は同じ行の全セル（検出のないセルを含む）を1レコードとして扱う
        for seg in fj.segments:
            loc = seg.location
            if loc is not None and loc.cell:
                m = re.match(r"[A-Z]+(\d+)", loc.cell.split(",")[0].strip())
                if m:
                    record_text[(loc.sheet, "row", int(m.group(1)))].add(seg.text)
        for f in fj.findings:
            r, why = base_risk(f.category, self.overrides)
            f.risk, f.risk_reason = r, f"基準: {why}"
            key, text = self._record(f, segs)
            records[key].append(f)
            record_text[key].add(text)

        sensitive_hit = False
        for key, fs in records.items():
            cats = {f.category for f in fs}
            text = "\n".join(record_text[key])
            # E2 要配慮個人情報
            if "PERSON" in cats and SENSITIVE_WORDS.search(text):
                sensitive_hit = True
                for f in fs:
                    if get_category(f.category).group == GROUP_PERSONAL:
                        self._raise(f, Risk.CRITICAL, "要配慮個人情報（病歴・犯罪歴等）を示す語と同じ箇所にある（個人情報保護法 第2条第3項）")
            # E1 集積
            attrs = cats & PERSONAL_ATTRS
            if "PERSON" in cats and len(attrs) >= 2:
                names = "・".join(sorted(get_category(c).name for c in attrs))
                for f in fs:
                    if f.category == "PERSON" or f.category in PERSONAL_ATTRS:
                        self._raise(f, Risk.from_order(f.risk.order + 1), f"同じ行・段落に氏名と{names}があり個人の特定性が高い")
            # E4 認証情報との組合せ
            if any(get_category(c).is_credential or c == "DB_CONN" for c in cats):
                for f in fs:
                    if f.category in SYSTEM_TARGETS:
                        self._raise(f, Risk.from_order(f.risk.order + 1), "認証情報と同じ箇所にあり、組み合わせで不正アクセスが可能")
            # E3 本番環境
            if PROD_WORDS.search(text):
                for f in fs:
                    if f.category in SYSTEM_TARGETS or get_category(f.category).is_credential:
                        if f.category in SYSTEM_TARGETS:
                            self._raise(f, Risk.from_order(f.risk.order + 1), "本番環境を示す語と同じ箇所にある")
                        else:
                            f.risk_reason += "／本番環境の認証情報の可能性"

        # ---- ファイル全体
        reasons = []
        level = max((f.risk.order for f in fj.findings), default=0)
        if fj.findings:
            top = max(fj.findings, key=lambda f: f.risk.order)
            reasons.append(f"最も高い検出: {get_category(top.category).name}（{top.risk.value}）")
        people = {re.sub(r"\s+", "", f.text) for f in fj.findings if f.category == "PERSON"}
        has_attr = any(f.category in PERSONAL_ATTRS for f in fj.findings)
        if len(people) >= self.roster_threshold:
            level = 4
            reasons.append(f"氏名が {len(people)} 名分含まれる名簿・一覧（漏えい時の影響範囲が大きい）")
        elif len(people) >= 5 and has_attr:
            level = max(level, 3)
            reasons.append(f"複数名（{len(people)} 名）の個人情報を含む")
        if sensitive_hit:
            level = 4
            reasons.append("要配慮個人情報の可能性がある記述を含む")
        if any(i.level == "要確認" for i in fj.issues):
            reasons.append("未検査の要素があり、実際のリスクが過小評価されている可能性がある")
        if fj.ai_assessment and fj.ai_assessment.get("level"):
            try:
                ai = Risk(fj.ai_assessment["level"])
                if ai.order > level:
                    who = "クラウドAI" if "クラウドAI" in (fj.ai_detail or "") else "ローカルAI"
                    reasons.append(f"{who}の評価により「{ai.value}」に引き上げ")
                    level = ai.order
            except ValueError:
                pass
        fj.risk = Risk.from_order(level) if level else None
        fj.risk_reasons = reasons

    # ------------------------------------------------------------------
    @staticmethod
    def _raise(f: Finding, new: Risk, why: str) -> None:
        if new.order > f.risk.order:
            f.risk = new
            f.risk_reason += f"／引き上げ: {why}"

    @staticmethod
    def _record(f: Finding, segs: dict) -> tuple[tuple, str]:
        loc = f.location
        seg = segs.get(f.segment_id)
        if loc is not None and loc.cell:
            m = re.match(r"[A-Z]+(\d+)", loc.cell.split(",")[0].strip())
            if m:
                return (loc.sheet, "row", int(m.group(1))), seg.text if seg else ""
        if seg is None:
            return ("seg", f.segment_id), ""
        # 同じセグメント内の同じ行（PDFのページ・テキストファイルは行単位、段落は段落単位）
        start = seg.text.rfind("\n", 0, f.start) + 1
        end = seg.text.find("\n", f.end)
        # 行の開始位置で行を識別する（v1.4.0：先頭から改行を数える方式は大きなログで O(n²) になるため）
        return ("seg", f.segment_id, start), seg.text[start:end if end >= 0 else len(seg.text)]
