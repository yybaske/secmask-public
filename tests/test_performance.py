"""軽量化の回帰テスト：大きな表で処理時間が極端に伸びないこと・照合規則が変わらないこと。"""
import random
import time

import openpyxl

from secmask.core.engine import TermIndex, find_all_occurrences
from secmask.core.models import Status
from secmask.pipeline import MaskJob


def _big_xlsx(path, rows=1500):
    random.seed(0)
    sur = ["山田", "佐藤", "鈴木", "高橋", "田中"]
    giv = ["太郎", "花子", "一郎", "美咲"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["氏名", "メール", "電話", "顧客ID", "備考"])
    for i in range(rows):
        ws.append([random.choice(sur) + " " + random.choice(giv), f"u{i}@example-corp.co.jp",
                   f"03-{1000 + i:04d}-{random.randint(1000, 9999)}", f"CUST-{100000 + i}", "特記なし"])
    wb.save(path)


def test_large_sheet_is_fast_and_verified(store, tmp_path):
    p = tmp_path / "大量.xlsx"
    _big_xlsx(p)
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(p)])
    t = time.perf_counter()
    job.scan()
    scan = time.perf_counter() - t
    job.apply(str(tmp_path / "out"))
    t = time.perf_counter()
    job.verify()
    verify = time.perf_counter() - t
    # 旧実装（セル数×語数の総当たり）では 1,500 行で 10 秒以上かかっていた。余裕を持たせた上限
    assert scan < 8 and verify < 8, (scan, verify)
    fj = job.files[0]
    # マスキング後の隣のセル（顧客001 等）を項目名と誤認して「備考」を検出しない
    assert fj.status == Status.VERIFIED and not fj.residual


def test_term_index_matches_old_rules():
    text = "Sales担当sa、SA-01 と 山田太郎（ヤマダ）、sa"
    terms = ["sa", "山田太郎", "山田"]
    idx = TermIndex((t, t) for t in sorted(terms, key=len, reverse=True))
    got = [(s, e) for s, e, _ in idx.find(text)]
    old = sorted({x for t in terms for x in find_all_occurrences(text, t)
                  if not any(x != y and y[0] <= x[0] and x[1] <= y[1]
                             for t2 in terms for y in find_all_occurrences(text, t2))})
    assert got == old
    assert (0, 2) not in got  # 英単語の途中（Sales）には一致しない


def test_toggle_does_not_recompute_until_flush(store, samples, tmp_path):
    job = MaskJob(store, "external", ocr=False)
    job.add_paths([str(samples / "打合せメモ_架空商事.txt")])
    job.scan()
    f = next(x for x in job.all_findings() if x.category == "PERSON")
    job.set_selected([f.id], False, recompute=False)
    job.set_selected([f.id], True, recompute=False)
    # 保存（apply）は必ず振り直してから書くため、原文のまま出力されない
    job.apply(str(tmp_path / "out"))
    out = open(job.files[0].output_path, encoding="utf-8").read()
    assert f.text not in out
