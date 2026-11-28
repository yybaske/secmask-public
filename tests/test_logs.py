"""v1.4.0 ログ系テキスト（Splunk エクスポート・OS ログ・Web/FW ログ）の検出・出力・性能の回帰テスト。"""
import json
import time

import pytest

from conftest import detect
from secmask.core.engine import DetectionEngine, SpanSet
from secmask.core.masking import apply_to_text
from secmask.core.models import Status
from secmask.pipeline import MaskJob


def run(store, tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8", newline="")
    job = MaskJob(store, "external", ocr=False)
    warns = job.add_paths([str(p)])
    assert job.files, warns
    job.scan()
    job.apply(str(tmp_path / "out"))
    job.verify()
    fj = job.files[0]
    out = open(fj.output_path, encoding="utf-8").read() if fj.output_path else ""
    return fj, out


def cats(engine, text):
    return {(f.text, f.category) for f in detect(engine, text)}


# ---------------------------------------------------------------- 形式
def test_log_extension_supported(store, tmp_path):
    fj, out = run(store, tmp_path, "auth.log",
                  "Nov 28 10:00:01 prd-web-01 sshd[1234]: Accepted publickey for yamada.taro from 10.10.5.23 port 50122 ssh2\n")
    assert fj.status == Status.VERIFIED
    assert "10.10.5.23" not in out and "yamada.taro" not in out and "prd-web-01" not in out
    assert fj.output_path.endswith(".log")


def test_ndjson_with_escaped_quotes(store, tmp_path):
    raw = 'devname="FGT-KKS-01" devid="FG100F3G19000123" srcip=10.10.5.23 srcname="KKS-PC0123" user="sato.hanako"'
    lines = [json.dumps({"preview": False, "result": {"_raw": raw, "src_ip": "10.10.5.23"}}) for _ in range(3)]
    for name in ("export.json", "export.jsonl"):
        fj, out = run(store, tmp_path, name, "\n".join(lines) + "\n")
        assert fj.status == Status.VERIFIED, (fj.status, fj.error)
        for ln in out.splitlines():
            json.loads(ln)                                                 # 1行ずつ JSON として正しい
        for secret in ("FGT-KKS-01", "FG100F3G19000123", "10.10.5.23", "KKS-PC0123", "sato.hanako"):
            assert secret not in out


def test_invalid_json_source_still_outputs(store, tmp_path):
    fj, out = run(store, tmp_path, "broken.json", '{"host": "prd-db-01", "ip": "10.1.2.3",\n')
    assert fj.output_path and "10.1.2.3" not in out                     # 元が不正でも出力は作る
    assert any("構文検査" in i.message for i in fj.issues)


# ---------------------------------------------------------------- 検出（取りこぼし・過検出）
def test_ipv4_overmatch_fixed(engine):
    ua = "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36 Edg/120.0.2210.91"
    assert not any(c == "IP_ADDRESS" for _, c in cats(engine, ua))
    assert not any(c == "IP_ADDRESS" for _, c in cats(engine, "agent version 2.10.0.1 started, v1.2.3.4"))
    assert not any(c == "IP_ADDRESS" for _, c in cats(engine, "nameserver 8.8.8.8 and 1.1.1.1"))
    found = cats(engine, "src 10.20.30.40 / http://192.168.1.10/admin / 203.0.113.9")
    assert ("10.20.30.40", "IP_ADDRESS") in found and ("203.0.113.9", "IP_ADDRESS") in found
    assert any("192.168.1.10" in t for t, _ in found)                      # URL 内の IP（URL として）


def test_windows_sid(engine):
    found = cats(engine, "Security ID:\t\tS-1-5-21-3623811015-3361044348-30300820-1013\nSecurity ID:\t\tS-1-5-18\n")
    assert ("S-1-5-21-3623811015-3361044348-30300820-1013", "USER_ID") in found
    assert not any(t == "S-1-5-18" for t, _ in found)                    # 既定の SID は対象外（ホスト名と誤認しない）


def test_access_log_user(engine):
    log = ('10.1.1.5 - yamada.taro [28/Nov/2026:10:15:32 +0900] "GET / HTTP/1.1" 200 5123\n'
           '203.0.113.7 - - [28/Nov/2026:10:15:33 +0900] "GET /login HTTP/1.1" 401 12\n')
    found = cats(engine, log)
    assert ("yamada.taro", "USER_ID") in found
    assert not any(t == "-" for t, _ in found)


def test_linux_auth_users(engine):
    log = ("sshd[1]: Accepted publickey for yamada.taro from 10.1.1.1 port 22 ssh2\n"
           "sshd[2]: Failed password for invalid user admin from 203.0.113.1 port 22 ssh2\n"
           "sudo: sato.hanako : TTY=pts/0 ; PWD=/home/sato.hanako ; USER=root ; COMMAND=/usr/bin/id\n"
           "sshd[3]: pam_unix(sshd:session): session opened for user ito.shota(uid=1001) by (uid=0)\n")
    found = cats(engine, log)
    for u in ("yamada.taro", "sato.hanako", "ito.shota"):
        assert any(t == u and c == "USER_ID" for t, c in found), u
    assert not any(t in ("admin", "root") for t, _ in found)              # 一般的な名前は対象外
    assert not any(c in ("PASSWORD", "CONN_CREDENTIAL") for _, c in found)  # PWD= は作業ディレクトリ
    # 通常の接続文字列のパスワードは従来どおり検出される（接続文字列全体として検出される場合を含む）
    assert any("S3cret!" in t for t, _ in cats(engine, "Server=db01;User Id=app;Password=S3cret!;"))
    assert any(t == "S3cret!" for t, _ in cats(engine, "pwd = S3cret!\n"))


def test_kv_log_fields(engine):
    raw = 'devname="FGT-KKS-01" devid="FG100F3G19000123" srcname="KKS-PC0123" srcuser="tanaka.ken"'
    found = {t for t, _ in cats(engine, raw)}
    assert {"FGT-KKS-01", "FG100F3G19000123", "KKS-PC0123", "tanaka.ken"} <= found
    win = "Workstation Name:\tKKS-PC0456\r\nCaller Computer Name:\tKKS-PC0789\r\n"
    assert {"KKS-PC0456", "KKS-PC0789"} <= {t for t, _ in cats(engine, win)}


def test_numeric_uid_not_false_residual(store, tmp_path):
    log = "".join(f"sshd[{1000 + i}]: session opened for user ito.shota(uid=1001) by (uid=0) port {1000 + i}\n"
                  for i in range(5))
    fj, out = run(store, tmp_path, "pam.log", log)
    assert fj.status == Status.VERIFIED and "ito.shota" not in out


# ---------------------------------------------------------------- 性能・内部
def test_large_log_performance(store, tmp_path):
    lines = [f"Nov 28 10:{i // 60 % 60:02d}:{i % 60:02d} prd-web-0{i % 9} sshd[{i}]: Failed password for invalid user "
             f"admin from 203.0.{i % 250}.{i % 200 + 1} port {40000 + i} ssh2" for i in range(6000)]
    t0 = time.perf_counter()
    fj, out = run(store, tmp_path, "big.log", "\n".join(lines) + "\n")
    elapsed = time.perf_counter() - t0
    assert fj.status == Status.VERIFIED
    assert elapsed < 40, elapsed                                           # v1.3.4 では数分かかった規模


def test_batch_detection_equals_per_segment(store, tmp_path):
    import csv
    import io
    from secmask.core.models import FileJob
    from secmask.handlers.base import HandlerContext
    from secmask.handlers.registry import handler_for
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["host", "src_ip", "user", "note"])
    for i in range(300):
        w.writerow([f"prd-app-{i % 9:02d}", f"10.0.{i % 200}.{i % 250 + 1}", f"user{i}@kakuu-shoji.example",
                    "パスワード：Abc#12345" if i % 50 == 0 else "山田太郎様に連絡"])
    p = tmp_path / "t.csv"
    p.write_text(buf.getvalue(), encoding="utf-8")
    fj = FileJob(path=str(p), display_name="t.csv", fmt="csv")
    handler_for(str(p)).extract(fj, HandlerContext(False))
    eng = DetectionEngine(store, store.profile("external"))
    key = lambda fs: sorted((f.segment_id, f.start, f.end, f.category, f.rule_id) for f in fs)
    old = DetectionEngine.BATCH_MIN_SEGMENTS
    try:
        DetectionEngine.BATCH_MIN_SEGMENTS = 10 ** 9
        a = key(eng.detect(fj.segments, "t.csv"))
        DetectionEngine.BATCH_MIN_SEGMENTS = 1
        b = key(eng.detect(fj.segments, "t.csv"))
    finally:
        DetectionEngine.BATCH_MIN_SEGMENTS = old
    assert a == b and len(a) > 600


def test_spanset():
    s = SpanSet([(10, 20), (15, 25), (40, 50)])
    assert s.overlaps(24, 30) and not s.overlaps(25, 40) and s.overlaps(0, 11) and not s.overlaps(0, 10)
    s.add(30, 35)
    assert s.overlaps(34, 36) and not s.overlaps(35, 40)
    s.add(20, 45)                                                          # 併合
    assert s.starts == [10] and s.ends == [50]


def test_apply_to_text_linear_equivalent():
    class F:
        def __init__(self, s, e, r, sel=True):
            self.start, self.end, self.replacement, self.selected = s, e, r, sel
    text = "abcdefghij"
    fs = [F(0, 2, "XX"), F(4, 5, ""), F(7, 10, "Y"), F(5, 6, "Z", sel=False)]
    assert apply_to_text(text, fs) == "XXcdfgY"
