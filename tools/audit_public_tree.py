"""公開前の機密情報チェック（リリース停止用ゲート）。

使い方:
    python tools/audit_public_tree.py [ルート]          # 問題があれば終了コード 1
    python tools/audit_public_tree.py --list-only       # 一覧だけ表示（終了コードは常に 0）

チェック内容（すべてローカルで完結・外部通信なし）:
  - AWS アクセスキー / 秘密鍵 / 各種 API トークン / 秘密鍵ブロック
  - 開発者の個人環境パス（C:\\Users\\<名前>\\ など）
  - 実在しそうなメールアドレス（example.com / example.jp / test / invalid 等の予約ドメイン以外）
  - プライベート IP アドレス（RFC 5737 / 例示用・ループバック・テスト用ファイル以外）
  - 追加の禁止語（環境変数 SECMASK_AUDIT_DENY に「|」区切りで指定。顧客名・社内システム名など
    リポジトリに書けない語は CI のシークレットに入れて渡す）

テスト・サンプル用の架空データは allowlist（tools/audit_allowlist.txt）で明示的に除外する。
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

SKIP_DIRS = {".git", "dist", "build/work", "__pycache__", ".pytest_cache", "venv", ".venv", "node_modules"}
SKIP_EXT = {".ico", ".png", ".jpg", ".jpeg", ".gif", ".pdf", ".docx", ".xlsx", ".pptx", ".zip", ".exe", ".dll",
            ".pyd", ".db", ".sqlite"}

PATTERNS = [
    ("aws_access_key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("aws_secret_key", re.compile(r"(?i)aws.{0,20}secret.{0,20}['\"=:]\s*['\"]?[A-Za-z0-9/+=]{40}\b")),
    ("private_key", re.compile(r"-----BEGIN (RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----")),
    ("github_token", re.compile(r"\b(ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("openai_like_key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{24,}\b")),
    ("user_path", re.compile(r"(?i)[A-Z]:\\+Users\\+(?!Public\\|Default\\|<|%|\{|\$|you|user|USERNAME|taro|yamada)[^\\\s\"'<>|]+")),
    ("user_path_posix", re.compile(r"/(?:home|Users)/(?!user\b|you\b|runner\b|<)[a-z][a-z0-9._-]+/")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@(?!(?:[a-z0-9-]+\.)*(?:example\.(?:com|jp|org|net|co\.jp)|test|invalid|localhost|"
                         r"example|users\.noreply\.github\.com)\b)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")),
    ("private_ip", re.compile(r"\b(?:10\.(?:\d{1,3}\.){2}\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b")),
]

# 架空データを含むことが前提のファイル（自動テスト・サンプル生成・評価用）では、
# 「メール・プライベートIP」のような“検出対象の例”は許容し、鍵・個人パスだけを検査する
FIXTURE_GLOBS = ("tests/", "samples/", "tools/eval_", "tools/build_rulepack.py", "secmask/core/default_rules.py",
                 "secmask/core/validators.py", "secmask/rulepacks/", "docs/", "README.md", "evaluation/")
FIXTURE_ONLY_KINDS = {"email", "private_ip", "openai_like_key", "aws_access_key", "github_token", "slack_token",
                      "google_api_key", "aws_secret_key"}


def load_allowlist(root: Path) -> list[re.Pattern]:
    p = root / "tools" / "audit_allowlist.txt"
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                out.append(re.compile(line))
    return out


def iter_files(root: Path):
    for dp, dns, fns in os.walk(root):
        rel = Path(dp).relative_to(root).as_posix()
        dns[:] = [d for d in dns if d not in SKIP_DIRS and f"{rel}/{d}".lstrip("./") not in SKIP_DIRS]
        for fn in fns:
            p = Path(dp) / fn
            if p.suffix.lower() in SKIP_EXT:
                continue
            yield p


def is_fake_example(kind: str, value: str) -> bool:
    if kind == "aws_access_key" and value.endswith("EXAMPLE"):
        return True                                 # AWS 公式の例示キー（AKIAIOSFODNN7EXAMPLE）
    return False


def scan(root: Path) -> list[tuple[str, int, str, str]]:
    allow = load_allowlist(root)
    deny = [w for w in os.environ.get("SECMASK_AUDIT_DENY", "").split("|") if w.strip()]
    found = []
    for p in iter_files(root):
        rel = p.relative_to(root).as_posix()
        if rel == "tools/audit_public_tree.py" or rel == "tools/audit_allowlist.txt":
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            try:
                text = p.read_bytes().decode("utf-8", "ignore")
            except OSError:
                continue
        fixture = rel.startswith(FIXTURE_GLOBS)
        for i, line in enumerate(text.splitlines(), 1):
            for kind, rx in PATTERNS:
                for m in rx.finditer(line):
                    v = m.group(0)
                    if fixture and kind in FIXTURE_ONLY_KINDS:
                        continue
                    if is_fake_example(kind, v):
                        continue
                    key = f"{rel}:{kind}:{v}"
                    if any(a.search(key) for a in allow):
                        continue
                    found.append((rel, i, kind, v))
            for w in deny:
                if w.lower() in line.lower():
                    found.append((rel, i, "deny_word", "<redacted>"))
    return found


def main(argv: list[str]) -> int:
    list_only = "--list-only" in argv
    args = [a for a in argv if not a.startswith("--")]
    root = Path(args[0]).resolve() if args else Path(__file__).resolve().parent.parent
    found = scan(root)
    for rel, line, kind, v in found:
        shown = v if kind not in ("aws_secret_key", "private_key") else v[:12] + "…"
        print(f"{rel}:{line}: [{kind}] {shown}")
    print(f"-- {len(found)} finding(s)")
    return 0 if (list_only or not found) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
