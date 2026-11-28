"""配布物（PyInstaller の onedir 出力）に同梱されたライブラリのライセンス文書を集める。

使い方（ビルドに使った仮想環境の Python で実行する）:
    python tools/collect_licenses.py dist/SecMask

動作:
  1. dist/SecMask/_internal 直下のパッケージ名から、同梱されている配布パッケージ（ディストリビューション）を特定
  2. 各ディストリビューションの dist-info にあるライセンス文書（LICENSE / COPYING / NOTICE 等）を
     dist/SecMask/licenses/<名前>-<版>/ にコピー
  3. Python 本体のライセンス、SecMask 自身のライセンス（AGPL-3.0）、LGPL-3.0 / GPL-3.0 の全文をコピー
  4. 一覧（licenses/INDEX.txt）を作成
  5. ライセンス文書が見つからない同梱物があれば終了コード 1（リリースを止める）
"""
from __future__ import annotations

import importlib.metadata as md
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# dist-info にライセンス全文が含まれない、または補足が必要なもの
EXTRA = {
    # PySide6 / shiboken6 の wheel には商用ライセンスの案内しか入っていないため、LGPL-3.0 / GPL-3.0 の全文を添える
    "PySide6": ["licenses/LGPL-3.0.txt", "licenses/GPL-3.0.txt"],
    "PySide6_Essentials": ["licenses/LGPL-3.0.txt", "licenses/GPL-3.0.txt"],
    "PySide6_Addons": ["licenses/LGPL-3.0.txt", "licenses/GPL-3.0.txt"],
    "shiboken6": ["licenses/LGPL-3.0.txt", "licenses/GPL-3.0.txt"],
    "PySide6_Pdf": ["licenses/LGPL-3.0.txt", "licenses/GPL-3.0.txt"],
    "PySide6_WebEngine": ["licenses/LGPL-3.0.txt", "licenses/GPL-3.0.txt"],
    "pymupdf": ["licenses/AGPL-3.0.txt"],
}
# PyInstaller が同梱するが Python パッケージではないもの（ここに説明を書く）
NON_PYTHON = {
    "python3.dll / python313.dll / base_library.zip": "Python Software Foundation License（Python 本体。licenses/Python/LICENSE.txt）",
    "libcrypto-3*.dll / libssl-3*.dll / _ssl / _hashlib": "OpenSSL 3（Apache-2.0。Python 本体に含まれる。licenses/Python/LICENSE.txt に記載）",
    "libffi-8.dll": "libffi（MIT。licenses/Python/LICENSE.txt に記載）",
    "sqlite3.dll": "SQLite（パブリックドメイン）",
    "VCRUNTIME140*.dll": "Microsoft Visual C++ 再頒布可能パッケージ（Microsoft のソフトウェアライセンス条項に基づき再頒布可能なファイル）",
}
LICENSE_RX = re.compile(r"(LICEN[CS]E|COPYING|NOTICE|AUTHORS)", re.I)


def pyz_modules(toc: Path) -> set[str]:
    """PyInstaller の PYZ 目録（build/work/secmask/PYZ-00.toc）から、アーカイブ内の純 Python モジュールの最上位名を得る。"""
    if not toc.exists():
        return set()
    import ast
    data = ast.literal_eval(toc.read_text(encoding="utf-8", errors="replace"))
    entries = data[1] if isinstance(data, tuple) and len(data) > 1 else []
    return {e[0].split(".")[0] for e in entries if isinstance(e, tuple) and e}


def bundled_distributions(internal: Path, toc: Path | None = None) -> dict[str, md.Distribution]:
    top = {p.name.split(".")[0] for p in internal.iterdir()}
    top |= {p.stem.split(".")[0] for p in internal.iterdir() if p.suffix == ".pyd"}
    # 純 Python のパッケージ（jmespath・urllib3 など）は _internal に現れず PYZ アーカイブ内にあるため、目録も読む
    top |= pyz_modules(toc or ROOT / "build" / "work" / "secmask" / "PYZ-00.toc")
    pkg2dist = md.packages_distributions()
    out: dict[str, md.Distribution] = {}
    for name in sorted(top):
        for dname in pkg2dist.get(name, []):
            try:
                d = md.distribution(dname)
            except md.PackageNotFoundError:
                continue
            out[d.metadata["Name"]] = d
    # *.dist-info がそのまま同梱されているもの
    for p in internal.glob("*.dist-info"):
        nm = p.name.rsplit("-", 1)[0]
        try:
            d = md.distribution(nm)
            out[d.metadata["Name"]] = d
        except md.PackageNotFoundError:
            pass
    # PySide6 本体（PySide6_Essentials / Addons）も明示的に含める
    for extra in ("PySide6_Essentials", "PySide6_Addons", "shiboken6"):
        if (internal / "PySide6").exists():
            try:
                d = md.distribution(extra)
                out[d.metadata["Name"]] = d
            except md.PackageNotFoundError:
                pass
    return out


def license_of(d: md.Distribution) -> str:
    m = d.metadata
    return m.get("License-Expression") or m.get("License") or next(
        (c.split("::")[-1].strip() for c in (m.get_all("Classifier") or []) if c.startswith("License ::")), "不明")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    app = Path(argv[0]).resolve()
    internal = app / "_internal"
    if not internal.is_dir():
        print(f"_internal が見つかりません: {internal}")
        return 2
    dest = app / "licenses"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir()
    missing = []
    lines = ["SecMask に同梱されているソフトウェアとライセンス（自動生成）", "",
             "SecMask 本体: GNU Affero General Public License v3.0 or later（LICENSE.txt / AGPL-3.0.txt）", ""]
    for std in ("AGPL-3.0.txt", "LGPL-3.0.txt", "GPL-3.0.txt"):
        shutil.copy2(ROOT / "licenses" / std, dest / std)
    shutil.copy2(ROOT / "LICENSE", dest / "LICENSE.txt")
    py_lic = Path(sys.base_prefix) / "LICENSE.txt"
    if py_lic.exists():
        (dest / "Python").mkdir()
        shutil.copy2(py_lic, dest / "Python" / "LICENSE.txt")
    else:
        missing.append("Python")
    lines.append(f"Python {sys.version.split()[0]} : PSF License（licenses/Python/LICENSE.txt）")
    for name, d in sorted(bundled_distributions(internal).items(), key=lambda kv: kv[0].lower()):
        ver = d.version
        sub = dest / f"{name}-{ver}"
        copied = []
        for f in d.files or []:
            fs = str(f)
            if ".dist-info" in fs and LICENSE_RX.search(Path(fs).name):
                src = Path(d.locate_file(f))
                if src.is_file():
                    rel = fs.split(".dist-info/", 1)[1]
                    target = sub / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, target)
                    copied.append(rel)
        for extra in EXTRA.get(name, []):
            sub.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / extra, sub / Path(extra).name)
            copied.append(Path(extra).name)
        if not copied:
            missing.append(f"{name} {ver}")
        shown = list(dict.fromkeys(copied))
        lines.append(f"{name} {ver} : {license_of(d)}  ->  licenses/{sub.name}/ ({', '.join(shown) or 'なし'})")
    lines += ["", "Python パッケージ以外の同梱物:"] + [f"  {k} : {v}" for k, v in NON_PYTHON.items()]
    lines += ["", "ソースコードの入手方法は THIRD_PARTY_NOTICES.md を参照してください。"]
    (dest / "INDEX.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    if missing:
        print("\n[NG] ライセンス文書が見つからない同梱物:", ", ".join(missing))
        return 1
    print(f"\n[OK] {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
