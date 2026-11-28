"""検出候補の妥当性検査（誤検出の抑制）。ルール定義の "validator" から名前で参照する。"""
from __future__ import annotations

import ipaddress
import math
import re
from collections import Counter


def luhn(text: str) -> bool:
    digits = [int(c) for c in text if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    if total % 10 != 0:
        return False
    s = "".join(map(str, digits))
    # 主要ブランドのIIN（先頭番号）に限定
    return bool(re.match(r"^(4|5[1-5]|2[2-7]|3[47]|3[0689]|35|6)", s))


def my_number(text: str) -> bool:
    """個人番号（マイナンバー）12桁のチェックデジット検証。"""
    digits = [int(c) for c in text if c.isdigit()]
    if len(digits) != 12:
        return False
    body, check = digits[:11], digits[11]
    total = 0
    for n in range(1, 12):
        p = body[11 - n]
        q = n + 1 if n <= 6 else n - 5
        total += p * q
    r = total % 11
    expected = 0 if r <= 1 else 11 - r
    return expected == check


def ipv4(text: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(text)
    except ValueError:
        return False
    # 0.0.0.0 やバージョン番号風(1.0.0.0等)は除外しない（安全側）が、全0は除外
    # v1.4.0: 誰でも使う公開 DNS（8.8.8.8 等）は組織の情報を含まないため除外（ログで大量の過検出になるため）
    return str(ip) != "0.0.0.0" and str(ip) not in PUBLIC_RESOLVERS


PUBLIC_RESOLVERS = {"8.8.8.8", "8.8.4.4", "1.1.1.1", "1.0.0.1", "9.9.9.9", "149.112.112.112",
                    "208.67.222.222", "208.67.220.220"}

GENERIC_USERS = {"root", "admin", "administrator", "guest", "test", "user", "ubuntu", "oracle", "postgres",
                 "mysql", "nobody", "daemon", "www-data", "apache", "nginx", "ftp", "ftpuser", "pi", "centos",
                 "ec2-user", "git", "support", "operator", "default", "demo", "sysadmin", "system"}


def not_generic_user(text: str) -> bool:
    """総当たり攻撃等で試される一般的なユーザー名（root・admin 等）は機密ではない（v1.4.0）。"""
    return text.lower() not in GENERIC_USERS


def ipv4_cidr(text: str) -> bool:
    addr, _, prefix = text.partition("/")
    if prefix and not (prefix.isdigit() and 0 <= int(prefix) <= 32):
        return False
    return ipv4(addr)


def ipv6(text: str) -> bool:
    if text.count(":") < 2:
        return False
    try:
        ip = ipaddress.IPv6Address(text)
    except ValueError:
        return False
    return not ip.is_unspecified and not ip.is_loopback


def entropy(text: str) -> float:
    if not text:
        return 0.0
    counts = Counter(text)
    n = len(text)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def high_entropy(text: str) -> bool:
    """APIキー等のランダム文字列らしさ。"""
    t = text.strip("'\"")
    if len(t) < 16:
        return False
    classes = sum(bool(re.search(p, t)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    return entropy(t) >= 3.5 and classes >= 2


_HOST_STOP = re.compile(
    r"^(utf|iso|sha|md|rfc|x|win|cp|ipv|tls|ssl|http|https|h|jis|euc|shift|base|aes|rsa|ecdsa|ed|"
    r"windows|ubuntu|centos|rhel|python|java|node|php|ruby|go|net|asp|vue|react|angular|es|ecma|"
    r"type|class|level|phase|step|ver|version|no|vol|chapter|section|figure|table|case|test|sample|"
    r"pattern|item|row|col|column|page|line|key|id|tier|grade)$",
    re.I,
)


def hostname(text: str) -> bool:
    if re.fullmatch(r"[A-Z]{2,6}-\d{4}-\d{2,6}", text):
        return False  # 案件番号形式
    if re.fullmatch(r"S-\d+(?:-\d+)+", text):
        return False  # v1.4.0: Windows の SID（S-1-5-18 等）はホスト名ではない
    head = re.split(r"[-_]", text)[0]
    if _HOST_STOP.match(head):
        return False
    return len(text) >= 6 and bool(re.search(r"[a-z]", text, re.I))


_FILE_EXT = {
    "py", "js", "ts", "md", "sh", "pl", "rb", "go", "rs", "cs", "cpp", "h", "java", "kt", "txt",
    "csv", "json", "xml", "yaml", "yml", "xlsx", "xls", "docx", "doc", "pptx", "ppt", "pdf",
    "png", "jpg", "jpeg", "gif", "bmp", "svg", "zip", "exe", "dll", "log", "ini", "cfg", "conf",
    "html", "htm", "css", "sql", "bat", "ps1", "jar", "war", "class", "msi", "iso", "tmp", "bak",
}

_TLDS = {
    "com", "net", "org", "jp", "local", "internal", "corp", "lan", "intra", "intranet", "io", "dev",
    "cloud", "biz", "info", "co", "us", "uk", "cn", "kr", "tw", "de", "fr", "gov", "edu", "mil",
    "int", "app", "ai", "xyz", "tech", "site", "online", "example", "test", "invalid", "asia",
    "tokyo", "osaka", "nagoya", "eu", "au", "ca", "in", "sg", "hk", "ne", "or", "ac", "go", "lg",
    "ad", "ed", "gr", "me", "tv", "cc", "ws", "home", "arpa", "work", "jp-east", "aws", "azure",
}


def fqdn(text: str) -> bool:
    labels = text.lower().rstrip(".").split(".")
    if len(labels) < 2:
        return False
    tld = labels[-1]
    if tld in _FILE_EXT:
        return False
    if tld not in _TLDS:
        return False
    # 数字だけのラベルのみ（バージョン番号等）は除外
    if all(lbl.isdigit() for lbl in labels[:-1]):
        return False
    return True


def not_all_same_digit(text: str) -> bool:
    d = re.sub(r"\D", "", text)
    return len(set(d)) > 1


VALIDATORS = {
    "luhn": luhn,
    "my_number": my_number,
    "ipv4": ipv4,
    "ipv4_cidr": ipv4_cidr,
    "ipv6": ipv6,
    "high_entropy": high_entropy,
    "hostname": hostname,
    "fqdn": fqdn,
    "not_all_same_digit": not_all_same_digit,
    "not_generic_user": not_generic_user,
}
