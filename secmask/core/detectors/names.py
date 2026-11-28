"""氏名検出（正規表現だけでは困難な情報の補助検出器）。

外部モデルなしでも動作するよう、姓辞書・敬称・文脈による規則ベースの
固有表現抽出を実装する。GiNZA/spaCy が導入されていれば nlp.py が追加で動作する。
"""
from __future__ import annotations

import re
from typing import Iterator

# 日本の主要な姓（上位約300）。辞書はルール管理画面のマスキング辞書でも拡張可能。
JA_SURNAMES = """
佐藤 鈴木 高橋 田中 伊藤 渡辺 山本 中村 小林 加藤 吉田 山田 佐々木 山口 松本 井上 木村 林 斎藤 清水
山崎 森 池田 橋本 阿部 石川 山下 中島 石井 小川 前田 岡田 長谷川 藤田 後藤 近藤 村上 遠藤 青木 坂本
斉藤 福田 太田 西村 藤井 金子 岡本 藤原 中野 三浦 原田 中川 松田 竹内 小野 田村 中山 和田 石田 森田
上田 原 内田 柴田 酒井 宮崎 横山 高木 安藤 宮本 大野 小島 谷口 今井 工藤 高田 増田 丸山 杉山 村田
大塚 新井 小山 平野 藤本 河野 上野 野口 武田 松井 千葉 岩崎 菅原 木下 久保 佐野 野村 松尾 市川 菊地
杉本 古川 大西 島田 水野 桜井 高野 渡部 吉川 山内 西田 飯田 菊池 西川 小松 北村 安田 五十嵐 川口
平田 関 中田 久保田 服部 東 岩田 土屋 川崎 福島 本田 辻 樋口 秋山 田口 永井 山中 中西 吉村 川上 石原
大橋 松岡 馬場 浅野 荒木 大久保 野田 小沢 田辺 川村 星野 黒田 堀 尾崎 望月 永田 熊谷 内藤 松浦 大島
平井 早川 荒井 片山 岩本 大谷 北川 宮田 小池 稲葉 長田 中井 堀内 西山 横田 宮下 細川 高山 上原 菅野
小田 吉岡 小西 浅井 河合 松下 大石 廣瀬 広瀬 大川 原口 栗原 金井 篠原 成田 平山 北野 岡崎 吉野 須藤
桑原 富田 本間 小倉 前川 竹田 二宮 青山 須田 萩原 福井 西 岡 三上 森本 野崎 宮川 大森 白石 堀田 西岡
今村 奥村 小原 長尾 岡村 松村 村井 古賀 坂口 小松崎 中澤 中沢 植田 大竹 長島 伊東 田島 吉原 内山 大山
土井 日高 安井 森下 宇野 篠田 三宅 竹中 井口 川島 坂田 水谷 沢田 澤田 関口 奥田 牧野 小森 松原 鎌田
村山 宮内 千田 堤 岸 滝沢 大木 竹下 冨田 福本 大坪 堀江 大村 福岡 嶋田 島 藤川 川田 河村 森山 落合
""".split()

HONORIFIC = r"(?:さん|様|さま|氏|君|くん|殿|先生|部長|課長|係長|主任|室長|社長|専務|常務|次長|所長|担当)"
GIVEN_KANJI = r"[一-龥々]{1,3}"
GIVEN_KANA = r"[ぁ-ゖ]{2,4}|[ァ-ヴー]{2,5}"
SPACE = r"[ 　]"
# 姓名に続くと地名・施設名などになる文字（誤検出抑制）
_STOP_AFTER = set("区市町村県府都駅線通店館園橋川山島港湾道路町丁目番号病院学校大学高校中学寺神社城公園")
_STOP_GIVEN = {"株式", "会社", "様式", "工業", "商事", "銀行", "電機", "建設", "製作", "物産", "証券", "部長",
               "課長", "本部", "支店", "営業", "総務", "経理", "人事", "開発", "企画", "設計", "管理"}

_surname_alt = "|".join(sorted(map(re.escape, JA_SURNAMES), key=len, reverse=True))
_SURNAME = f"(?:{_surname_alt})"
_BOUND_L = r"(?<![一-龥々ァ-ヴー])"

# (正規表現, 確信度, マスクする捕捉グループ)
_JA_PATTERNS = [
    # 姓 + (空白) + 名 + 敬称
    (re.compile(_BOUND_L + f"({_SURNAME}{SPACE}?(?:{GIVEN_KANJI}|{GIVEN_KANA})){HONORIFIC}"), 0.9),
    # 姓 + 敬称
    (re.compile(_BOUND_L + f"({_SURNAME}){HONORIFIC}"), 0.8),
    # 姓 + 空白 + 名
    (re.compile(_BOUND_L + f"({_SURNAME}{SPACE}(?:{GIVEN_KANJI}|{GIVEN_KANA}))(?![一-龥々])"), 0.75),
    # 姓 + 名（空白なし。誤検出の可能性が高いため低確信度 → 要確認）
    (re.compile(_BOUND_L + f"({_SURNAME}[一-龥々]{{1,2}})(?![一-龥々ァ-ヴー])"), 0.45),
]


_HONOR_RX = re.compile(r"(?<![一-龥々])([一-龥々]{1,4})([ 　]?[一-龥々]{1,3})?" + HONORIFIC)
_BUILTIN_SET = set(JA_SURNAMES)


_HAS_KANJI = re.compile(r"[一-龥々]")


def detect_ja_person(text: str, extra_surnames: set | None = None) -> Iterator[tuple[int, int, float]]:
    if not _HAS_KANJI.search(text):
        return  # v1.4.0: 漢字を含まない文書（英数字だけのログ等）では照合しない（姓は漢字のため結果は同じ）
    taken: list[tuple[int, int]] = []
    if extra_surnames:
        # ルールパックの姓辞書は誤検出を避けるため「敬称付き」の記載にだけ使う
        for m in _HONOR_RX.finditer(text):
            sur = m.group(1)
            if sur in _BUILTIN_SET or sur not in extra_surnames:
                continue
            s, e = m.start(1), (m.end(2) if m.group(2) else m.end(1))
            taken.append((s, e))
            yield s, e, 0.8
    for pat, conf in _JA_PATTERNS:
        for m in pat.finditer(text):
            s, e = m.span(1)
            if any(s < te and ts < e for ts, te in taken):
                continue
            nxt = text[e:e + 1]
            if conf < 0.8 and nxt and nxt in _STOP_AFTER:
                continue
            name = m.group(1).replace(" ", "").replace("　", "")
            given = name[2:] if len(name) > 2 else ""
            if given in _STOP_GIVEN or name[-2:] in _STOP_GIVEN:
                continue
            taken.append((s, e))
            yield s, e, conf


EN_FIRST = """
James John Robert Michael William David Richard Joseph Thomas Charles Christopher Daniel Matthew Anthony Mark
Donald Steven Paul Andrew Joshua Kenneth Kevin Brian George Edward Ronald Timothy Jason Jeffrey Ryan Jacob Gary
Nicholas Eric Jonathan Stephen Larry Justin Scott Brandon Benjamin Samuel Frank Gregory Raymond Alexander Patrick
Jack Dennis Jerry Tyler Aaron Henry Peter Adam Nathan Zachary Kyle Noah Ethan Mary Patricia Jennifer Linda
Elizabeth Barbara Susan Jessica Sarah Karen Nancy Lisa Betty Margaret Sandra Ashley Kimberly Emily Donna Michelle
Dorothy Carol Amanda Melissa Deborah Stephanie Rebecca Sharon Laura Cynthia Kathleen Amy Shirley Angela Helen
Anna Brenda Pamela Nicole Emma Samantha Katherine Christine Rachel Catherine Maria Heather Julie Olivia Sophia
Taro Hanako Ichiro Jiro Kenji Takashi Hiroshi Satoshi Yuki Akira Kazuki Daisuke Yuko Keiko Naoko Tomoko Yumi
Haruto Sota Yuto Hina Yui Mei Sakura Ren Riku Kenta Shota Takuya Yusuke Masato Naoki Koji Makoto Ayumi
""".split()

EN_SURNAME_JA = """
Sato Suzuki Takahashi Tanaka Ito Watanabe Yamamoto Nakamura Kobayashi Kato Yoshida Yamada Sasaki Yamaguchi
Matsumoto Inoue Kimura Hayashi Saito Shimizu Yamazaki Mori Ikeda Hashimoto Abe Ishikawa Yamashita Nakajima
Ishii Ogawa Maeda Okada Hasegawa Fujita Goto Kondo Murakami Endo Aoki Sakamoto Fukuda Ota Nishimura Fujii
""".split()

_first = "|".join(EN_FIRST)
_jsur = "|".join(EN_SURNAME_JA)
_CAP = r"[A-Z][a-z]+(?:-[A-Z][a-z]+)?"
_EN_PATTERNS = [
    (re.compile(rf"(?<![A-Za-z])(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.?\s+({_CAP}(?:\s+{_CAP})?)"), 0.85),
    (re.compile(rf"(?<![A-Za-z])((?:{_first})\s+(?:[A-Z]\.\s+)?{_CAP})(?![A-Za-z])"), 0.7),
    (re.compile(rf"(?<![A-Za-z])((?:{_jsur})\s+{_CAP}|{_CAP}\s+(?:{_jsur}))(?![A-Za-z])"), 0.7),
    (re.compile(rf"(?<![A-Za-z])((?:{_jsur.upper()})\s+[A-Z][a-z]+|[A-Z][a-z]+\s+(?:{_jsur.upper()}))(?![A-Za-z])"), 0.75),
]


def detect_en_person(text: str) -> Iterator[tuple[int, int, float]]:
    taken: list[tuple[int, int]] = []
    for pat, conf in _EN_PATTERNS:
        for m in pat.finditer(text):
            s, e = m.span(1)
            if any(s < te and ts < e for ts, te in taken):
                continue
            taken.append((s, e))
            yield s, e, conf
