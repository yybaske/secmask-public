"""ログ系サンプル（Splunk エクスポート・Linux/Windows の OS ログ・Web/FW ログ）を生成する。

IPアドレス等が大量に含まれるテキストに対するマスキング精度・速度の評価用。
すべて架空のデータ（ドメインは *.example、組織名は「架空商事」）。乱数シード固定で毎回同じ内容になる。

使い方: python samples/generate_log_samples.py [出力フォルダ] [--large-lines N]
出力:
  linux_auth.log / syslog_messages.log / apache_access.log / windows_security.csv
  splunk_export.csv / splunk_export.json / splunk_large.log（速度評価用）
  manifest.json … 正解データ（マスクされるべき値 / 残るべき値）
"""
from __future__ import annotations

import csv
import io
import ipaddress
import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

SEED = 20261128
rnd = random.Random(SEED)

# ------------------------------------------------------------------ 架空の環境
DOMAIN = "corp.kakuu-shoji.example"
NETBIOS = "KAKUU"
USERS = ["yamada.taro", "sato.hanako", "suzuki.ichiro", "takahashi.yui", "tanaka.ken", "watanabe.mai",
         "ito.shota", "nakamura.aoi", "kobayashi.ren", "kato.sakura", "svc_backup", "svc_splunk"]
GENERIC_USERS = ["root", "admin", "administrator", "test", "guest", "oracle", "ubuntu"]  # 総当たり攻撃で使われる一般名
SERVERS = ["prd-web-01", "prd-web-02", "prd-app-01", "prd-db-01", "stg-web-01", "kks-dc01", "kks-file02", "kks-mail01"]
WORKSTATIONS = [f"KKS-PC{n:04d}" for n in rnd.sample(range(1, 9999), 40)]
FW_NAME, FW_SERIAL = "FGT-KKS-01", "FG100F3G19000123"


def _int_ip() -> str:
    net = rnd.choice(["10.10", "10.20", "172.16", "192.168"])
    return f"{net}.{rnd.randint(0, 254)}.{rnd.randint(1, 254)}"


def _ext_ip() -> str:
    while True:
        ip = ipaddress.IPv4Address(rnd.randint(0x01000000, 0xDFFFFFFF))
        if ip.is_global:
            return str(ip)


INT_IPS = sorted({_int_ip() for _ in range(220)})
EXT_IPS = sorted({_ext_ip() for _ in range(320)})
IPV6 = sorted({f"2001:db8:{rnd.randint(0, 0xffff):x}:{rnd.randint(0, 0xffff):x}::{rnd.randint(1, 0xffff):x}" for _ in range(40)}
              | {f"fe80::{rnd.randint(0, 0xffff):x}:{rnd.randint(0, 0xff):x}ff:fe{rnd.randint(0, 0xff):02x}:{rnd.randint(0, 0xffff):x}" for _ in range(10)})
MACS = sorted({":".join(f"{rnd.randint(0, 255):02x}" for _ in range(6)) for _ in range(60)})
MACS_WIN = sorted({"-".join(f"{rnd.randint(0, 255):02X}" for _ in range(6)) for _ in range(20)})
SIDS = {u: f"S-1-5-21-3623811015-3361044348-30300820-{1100 + i}" for i, u in enumerate(USERS)}
HOST_IP = {h: rnd.choice(INT_IPS) for h in SERVERS + WORKSTATIONS}

# 残るべき値（機密ではない技術情報）。マスクされたら過検出として数える。
DECOYS = {
    "version_4part": ["Chrome/120.0.0.0", "agent version 2.10.0.1", "Edg/120.0.2210.91", "build 10.0.19045.3803"],
    "version": ["OpenSSL 3.0.2", "nginx/1.24.0", "OpenSSH_8.9p1", "5.15.0-91-generic", "ntpd 4.2.8p15"],
    "oid": ["1.3.6.1.4.1.2021.10.1.3.1", "1.3.6.1.2.1.1.3.0"],
    "event_id": ["4624", "4625", "4672", "4740"],
    "logon_id": ["0x3E7"],
    "well_known_sid": ["S-1-5-18", "S-1-0-0"],
    "netmask": ["255.255.255.0"],
    "loopback": ["127.0.0.1"],
    "any_addr": ["0.0.0.0"],
    "public_dns": ["8.8.8.8", "1.1.1.1"],
}

START = datetime(2026, 11, 28, 0, 0, 0)


def _ts(i: int, step: float = 1.7) -> datetime:
    return START + timedelta(seconds=i * step + rnd.random())


# ------------------------------------------------------------------ Linux auth.log
def linux_auth(n=2000) -> str:
    out = []
    for i in range(n):
        t = _ts(i).strftime("%b %d %H:%M:%S")
        h = rnd.choice(SERVERS[:5])
        pid = rnd.randint(1000, 65000)
        r = rnd.random()
        if r < 0.45:
            u = rnd.choice(GENERIC_USERS)
            out.append(f"{t} {h} sshd[{pid}]: Failed password for invalid user {u} from {rnd.choice(EXT_IPS)} port {rnd.randint(1024, 65535)} ssh2")
        elif r < 0.6:
            u = rnd.choice(USERS)
            out.append(f"{t} {h} sshd[{pid}]: Accepted publickey for {u} from {rnd.choice(INT_IPS)} port {rnd.randint(1024, 65535)} ssh2: RSA SHA256:{''.join(rnd.choice('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/') for _ in range(43))}")
        elif r < 0.7:
            u = rnd.choice(USERS)
            out.append(f"{t} {h} sshd[{pid}]: pam_unix(sshd:session): session opened for user {u}(uid={1000 + USERS.index(u)}) by (uid=0)")
        elif r < 0.8:
            u = rnd.choice(USERS[:10])
            out.append(f"{t} {h} sudo: {u} : TTY=pts/{rnd.randint(0, 5)} ; PWD=/home/{u} ; USER=root ; COMMAND=/usr/bin/systemctl restart nginx")
        elif r < 0.9:
            out.append(f"{t} {h} sshd[{pid}]: Received disconnect from {rnd.choice(EXT_IPS)} port {rnd.randint(1024, 65535)}:11: Bye Bye [preauth]")
        else:
            out.append(f"{t} {h} sshd[{pid}]: Server listening on 0.0.0.0 port 22.")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ syslog (messages)
def syslog(n=2000) -> str:
    out = []
    for i in range(n):
        t = _ts(i).strftime("%b %d %H:%M:%S")
        h = rnd.choice(SERVERS)
        r = rnd.random()
        if r < 0.3:
            # UFW/iptables の MAC= は「宛先MAC:送信元MAC:EtherType」の14バイト連結
            dmac, smac = rnd.choice(MACS), rnd.choice(MACS)
            out.append(f"{t} {h} kernel: [{rnd.randint(1000, 999999)}.{rnd.randint(0, 999999):06d}] [UFW BLOCK] IN=eth0 OUT= "
                       f"MAC={dmac}:{smac}:08:00 SRC={rnd.choice(EXT_IPS)} DST={HOST_IP[h]} LEN=60 TOS=0x00 PREC=0x00 TTL={rnd.randint(40, 120)} "
                       f"ID={rnd.randint(1, 65535)} DF PROTO=TCP SPT={rnd.randint(1024, 65535)} DPT={rnd.choice([22, 23, 445, 3389])} WINDOW=64240 RES=0x00 SYN URGP=0")
        elif r < 0.45:
            mac = rnd.choice(MACS)
            ip = rnd.choice(INT_IPS)
            out += [f"{t} {h} NetworkManager[812]: <info>  dhcp4 (eth0): address {ip}",
                    f"{t} {h} NetworkManager[812]: <info>  dhcp4 (eth0): plen 24 (255.255.255.0)",
                    f"{t} {h} NetworkManager[812]: <info>  dhcp4 (eth0): gateway {ip.rsplit('.', 1)[0]}.1",
                    f"{t} {h} NetworkManager[812]: <info>  dhcp4 (eth0): nameserver '8.8.8.8'",
                    f"{t} {h} NetworkManager[812]: <info>  device (eth0): hwaddr {mac}"]
        elif r < 0.55:
            out.append(f"{t} {h} kernel: IPv6: ADDRCONF(NETDEV_CHANGE): eth0: link becomes ready, addr {rnd.choice(IPV6)}")
        elif r < 0.65:
            out.append(f"{t} {h} chronyd[655]: Selected source {rnd.choice(INT_IPS)} ({h}.{DOMAIN})")
        elif r < 0.72:
            out.append(f"{t} {h} snmpd[1201]: Connection from UDP: [{rnd.choice(INT_IPS)}]:{rnd.randint(1024, 65535)}->[127.0.0.1]:161 "
                       f"OID {rnd.choice(DECOYS['oid'])}")
        elif r < 0.8:
            out.append(f"{t} {h} kernel: Linux version 5.15.0-91-generic (buildd@lcy02-amd64-045) OpenSSL 3.0.2 ntpd 4.2.8p15")
        elif r < 0.88:
            out.append(f"{t} {h} monitoring-agent[2210]: agent version 2.10.0.1 started, reporting to https://{rnd.choice(SERVERS)}.{DOMAIN}:8089/")
        else:
            u = rnd.choice(USERS)
            out.append(f"{t} {h} postfix/smtp[3321]: to=<{u}@kakuu-shoji.example>, relay={rnd.choice(SERVERS)}.{DOMAIN}[{rnd.choice(INT_IPS)}]:25, status=sent")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ Apache access log
UAS = ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.2210.91",
       "curl/8.4.0", "python-requests/2.31.0", "nginx/1.24.0 health-check"]


def apache(n=3000) -> str:
    out = []
    for i in range(n):
        t = _ts(i, 0.9).strftime("%d/%b/%Y:%H:%M:%S +0900")
        internal = rnd.random() < 0.5
        ip = rnd.choice(INT_IPS if internal else EXT_IPS)
        u = rnd.choice(USERS) if internal and rnd.random() < 0.6 else "-"
        path = rnd.choice(["/portal/", f"/portal/api/v1/users?id={rnd.randint(1000, 9999)}", "/login", "/wp-login.php", "/.env", "/static/app.js"])
        st = rnd.choice([200, 200, 200, 302, 401, 403, 404])
        xff = f" xff=\"{rnd.choice(EXT_IPS)}, {rnd.choice(INT_IPS)}\"" if rnd.random() < 0.2 else ""
        out.append(f'{ip} - {u} [{t}] "GET {path} HTTP/1.1" {st} {rnd.randint(200, 90000)} '
                   f'"https://intra.kakuu-shoji.example/portal/" "{rnd.choice(UAS)}"{xff}')
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ Windows Security (イベントビューアーの CSV 保存形式)
def windows_csv(n=600) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["Level", "Date and Time", "Source", "Event ID", "Task Category", "Description"])
    for i in range(n):
        t = _ts(i, 11).strftime("%Y/%m/%d %H:%M:%S")
        u = rnd.choice(USERS)
        ws = rnd.choice(WORKSTATIONS)
        r = rnd.random()
        if r < 0.55:
            desc = ("An account was successfully logged on.\r\n\r\nSubject:\r\n\tSecurity ID:\t\tS-1-5-18\r\n"
                    "\tAccount Name:\t\tKKS-DC01$\r\n\tAccount Domain:\t\t" + NETBIOS + "\r\n\tLogon ID:\t\t0x3E7\r\n\r\n"
                    "New Logon:\r\n\tSecurity ID:\t\t" + SIDS[u] + "\r\n\tAccount Name:\t\t" + u + "\r\n"
                    "\tAccount Domain:\t\t" + NETBIOS + "\r\n\tLogon ID:\t\t0x" + f"{rnd.randint(0x100000, 0xFFFFFFF):X}" + "\r\n\r\n"
                    "Network Information:\r\n\tWorkstation Name:\t" + ws + "\r\n\tSource Network Address:\t" + HOST_IP[ws] + "\r\n"
                    "\tSource Port:\t\t" + str(rnd.randint(49152, 65535)))
            w.writerow(["Information", t, "Microsoft Windows security auditing.", "4624", "Logon", desc])
        elif r < 0.85:
            desc = ("An account failed to log on.\r\n\r\nSubject:\r\n\tSecurity ID:\t\tS-1-0-0\r\n\r\n"
                    "Account For Which Logon Failed:\r\n\tAccount Name:\t\t" + u + "\r\n\tAccount Domain:\t\t" + NETBIOS + "\r\n\r\n"
                    "Network Information:\r\n\tWorkstation Name:\t" + ws + "\r\n\tSource Network Address:\t" + rnd.choice(EXT_IPS + INT_IPS) + "\r\n"
                    "\tSource Port:\t\t0")
            w.writerow(["Information", t, "Microsoft Windows security auditing.", "4625", "Logon", desc])
        elif r < 0.95:
            desc = ("Special privileges assigned to new logon.\r\n\r\nSubject:\r\n\tSecurity ID:\t\t" + SIDS[u] + "\r\n"
                    "\tAccount Name:\t\t" + u + "\r\n\tAccount Domain:\t\t" + NETBIOS + "\r\n\tPrivileges:\t\tSeBackupPrivilege")
            w.writerow(["Information", t, "Microsoft Windows security auditing.", "4672", "Special Logon", desc])
        else:
            desc = ("A user account was locked out.\r\n\r\nAccount That Was Locked Out:\r\n\tSecurity ID:\t\t" + SIDS[u] + "\r\n"
                    "\tAccount Name:\t\t" + u + "\r\n\r\nAdditional Information:\r\n\tCaller Computer Name:\t" + ws +
                    "\r\n\tPhysical Address:\t" + rnd.choice(MACS_WIN))
            w.writerow(["Information", t, "Microsoft Windows security auditing.", "4740", "User Account Management", desc])
    return buf.getvalue()


# ------------------------------------------------------------------ Splunk エクスポート（FortiGate トラフィックログ）
def _forti(i: int):
    t = _ts(i, 0.5)
    src_h = rnd.choice(WORKSTATIONS)
    src, dst = HOST_IP[src_h], rnd.choice(EXT_IPS)
    u = rnd.choice(USERS)
    sport, dport = rnd.randint(49152, 65535), rnd.choice([443, 443, 80, 53, 22, 3389])
    act = rnd.choice(["accept", "accept", "accept", "deny"])
    mac = rnd.choice(MACS)
    raw = (f'date={t:%Y-%m-%d} time={t:%H:%M:%S} devname="{FW_NAME}" devid="{FW_SERIAL}" logid="0000000013" type="traffic" '
           f'subtype="forward" level="notice" srcip={src} srcport={sport} srcintf="port1" srcname="{src_h}" srcmac="{mac}" '
           f'dstip={dst} dstport={dport} dstintf="wan1" proto=6 action="{act}" policyid=12 service="HTTPS" '
           f'sentbyte={rnd.randint(100, 99999)} rcvdbyte={rnd.randint(100, 999999)} user="{u}" group="KKS-Users"')
    return dict(_time=t.strftime("%Y-%m-%dT%H:%M:%S.000+09:00"), host=FW_NAME, source="udp:514", sourcetype="fortigate_traffic",
                src_ip=src, dest_ip=dst, src_port=sport, dest_port=dport, user=u, action=act, _raw=raw)


def splunk_csv(n=2000) -> str:
    buf = io.StringIO()
    rows = [_forti(i) for i in range(n)]
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\r\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def splunk_json(n=1000) -> str:
    # Splunk の「エクスポート（JSON）」形式: 1行1オブジェクト
    return "\n".join(json.dumps({"preview": False, "offset": i, "result": _forti(i)}, ensure_ascii=False) for i in range(n)) + "\n"


def large(lines: int) -> str:
    parts = []
    gens = [lambda: linux_auth(1), lambda: syslog(1), lambda: apache(1), lambda: _forti(0)["_raw"] + "\n"]
    for _ in range(lines):
        parts.append(rnd.choice(gens)())
    return "".join(parts)


def main() -> None:
    argv = sys.argv[1:]
    big = 100_000
    if "--large-lines" in argv:
        i = argv.index("--large-lines")
        big = int(argv[i + 1])
        del argv[i:i + 2]
    args = [a for a in argv if not a.startswith("--")]
    out = Path(args[0]) if args else Path(__file__).resolve().parent / "logs"
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "linux_auth.log": linux_auth(), "syslog_messages.log": syslog(), "apache_access.log": apache(),
        "windows_security.csv": windows_csv(), "splunk_export.csv": splunk_csv(), "splunk_export.json": splunk_json(),
    }
    if big:
        files["splunk_large.log"] = large(big)
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8", newline="")
    manifest = {
        "note": "sensitive=マスクされるべき値 / decoys=残るべき値（技術情報）。すべて架空データ。",
        "sensitive": {
            "ipv4_internal": INT_IPS, "ipv4_external": EXT_IPS, "ipv6": IPV6, "mac": MACS + MACS_WIN,
            "user": USERS, "server_hostname": SERVERS, "workstation": WORKSTATIONS, "domain": [DOMAIN, "kakuu-shoji.example"],
            "netbios_domain": [NETBIOS], "user_sid": list(SIDS.values()), "firewall": [FW_NAME], "device_serial": [FW_SERIAL],
        },
        "generic_users": GENERIC_USERS,
        "decoys": DECOYS,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    for name in files:
        p = out / name
        print(f"{name:24s} {p.stat().st_size / 1024:8.0f} KB  {sum(1 for _ in open(p, encoding='utf-8')):7d} 行")
    print(f"出力先: {out}")


if __name__ == "__main__":
    main()
