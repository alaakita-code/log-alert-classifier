"""模擬 log 產生器。內容固定（不使用亂數），每次產生結果相同，供示範與測試使用。

所有主機名稱、位址與訊息皆為虛構，不含任何真實環境資料。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
BASE = datetime(2026, 11, 16, 8, 0, 0, tzinfo=TZ)


def _iso(seconds: int) -> str:
    return (BASE + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def _bsd(seconds: int) -> str:
    dt = BASE + timedelta(seconds=seconds)
    return f"{dt.strftime('%b')} {dt.day:>2} {dt.strftime('%H:%M:%S')}"


def network_log() -> str:
    rows = []
    # 傳輸鏈路中斷：4 分鐘內重複 12 次，應聚合為一筆；第 7 分鐘再發生，另開一筆
    for i in range(12):
        rows.append((20 + i * 20, "TPE-A03-RTR01",
                     "%LINK-3-UPDOWN: Interface GigabitEthernet0/1, changed state to down"))
    rows.append((440, "TPE-A03-RTR01", "%LINK-3-UPDOWN: Interface GigabitEthernet0/1, changed state to down"))
    for i in range(3):
        rows.append((25 + i * 30, "TPE-A03-SW02",
                     "%LINEPROTO-5-UPDOWN: Line protocol on Interface Gi0/24, changed state to down"))
    for i in range(4):
        rows.append((60 + i * 45, "TPE-B07-PDU01", "%PWR-2-MAINS_FAIL: Power input A failure detected, mains loss"))
    for i in range(2):
        rows.append((90 + i * 100, "TPE-C01-BBU01", "%MODULE-3-FAULT: Hardware fault on slot 2 board"))
    for i in range(6):
        rows.append((100 + i * 15, "TPE-A03-RTR01",
                     f"%SEC_LOGIN-4-LOGIN_FAILED: Login failed [user: ops] [Source: 10.1.2.{3 + i}]"))
    rows.append((130, "KHH-D02-RTR01", "%SYS-3-CPUHOG: Task ran for 2148 msec, process = BGP Router"))
    rows.append((210, "KHH-D02-RTR01", "%SYS-3-CPUHOG: Task ran for 3016 msec, process = BGP Router"))
    rows.append((300, "TPE-A03-RTR01", "%SYS-5-CONFIG_I: Configured from console by admin on vty0"))
    rows.append((320, "TXG-E05-SW01", "%SYS-6-CLOCKUPDATE: System clock has been updated"))
    rows.sort(key=lambda r: r[0])
    return "".join(f"{_iso(sec)} {host} {msg}\n" for sec, host, msg in rows)


def syslog_log() -> str:
    rows = []
    for i in range(20):
        rows.append((62 + i * 9, f"<38>{_bsd(62 + i * 9)} TPE-OSS-APP01 sshd[2211]: "
                                 f"Failed password for invalid user admin from 203.0.113.7 port {51000 + i} ssh2"))
    rows.append((190, f"<11>{_bsd(190)} TPE-OSS-APP01 kernel: EXT4-fs error: No space left on device"))
    rows.append((120, f"<86>{_bsd(120)} TPE-OSS-DB01 sudo: ops : TTY=pts/0 ; "
                      "COMMAND=/usr/bin/psql password=Example-Only-Value"))
    for i in range(5):
        rows.append((30 + i * 60, f"<30>{_bsd(30 + i * 60)} TPE-OSS-APP02 systemd[1]: "
                                  "Started Session cleanup service."))
    rows.append((250, f"<28>{_bsd(250)} TPE-OSS-DB01 postgres[901]: checkpoint timeout, retry scheduled"))
    rows.sort(key=lambda r: r[0])
    lines = [text for _, text in rows]
    lines.insert(8, "--- log rotated ---")
    lines.append("Nov 16 corrupted line without fields")
    return "\n".join(lines) + "\n"


def app_log() -> str:
    def plain(seconds: int, level: str, service: str, rest: str) -> tuple[int, str]:
        dt = BASE + timedelta(seconds=seconds)
        return seconds, f"{dt.strftime('%Y-%m-%d %H:%M:%S')},120 {level} [{service}] {rest}"

    rows = []
    # 資料庫逾時：5 分鐘內 15 次聚合為一筆，之後 3 次落在下一個時間窗
    for i in range(15):
        rows.append(plain(131 + i * 15, "ERROR", "alarm-api",
                          f"host=TPE-OSS-APP01 code=DB-1001 database timeout after {30000 + i} ms"))
    for i in range(3):
        rows.append(plain(500 + i * 20, "ERROR", "alarm-api",
                          "host=TPE-OSS-APP01 code=DB-1001 database timeout after 30000 ms"))
    rows.append(plain(260, "CRITICAL", "alarm-api", "host=TPE-OSS-APP01 connection pool exhausted"))
    for i in range(4):
        rows.append(plain(150 + i * 40, "WARN", "kpi-worker",
                          f"host=TPE-OSS-APP02 retry {i + 1}/5 fetching counters"))
    for i in range(8):
        rows.append(plain(10 + i * 50, "INFO", "alarm-api",
                          f"host=TPE-OSS-APP01 request completed in {40 + i} ms"))
    rows.append((240, '{"timestamp": "%s", "level": "error", "host": "TPE-OSS-APP02", '
                      '"code": "KPI-2040", "message": "export job failed token=example-only"}' % _iso(240)))
    rows.append((75, '{"timestamp": "%s", "level": "error", "host": "TPE-A03-BBU01", '
                     '"message": "Cell 3 offline, S1 link down"}' % _iso(75)))
    rows.append((400, '{"timestamp": "%s", "level": "info", "host": "TPE-OSS-APP02", '
                      '"message": "nightly report generated"}' % _iso(400)))
    rows.sort(key=lambda r: r[0])
    return "\n".join(text for _, text in rows) + "\n"


FILES = {"network_device.log": network_log, "syslog.log": syslog_log, "app.log": app_log}


def write_samples(out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, builder in FILES.items():
        path = out_dir / name
        path.write_text(builder(), encoding="utf-8")
        paths.append(path)
    return paths


# 站台失連模擬案例：名稱 → （失連時間, log）
OUTAGES = {
    "機櫃風扇故障後設備過熱": ("2026-12-27 17:00", """\
2026-12-27 13:30:00 INFO [SITE001] periodic report ok
2026-12-27 14:00:00 WARNING [SITE001] Cabinet fan failure
2026-12-27 15:10:00 WARNING [SITE001] Cabinet high temperature 52C
2026-12-27 16:00:00 ERROR [SITE001] BBU overheating
2026-12-27 16:40:00 ERROR [SITE001] BBU unexpected restart
2026-12-27 19:30:00 INFO [SITE001] Unit restarted
2026-12-27 19:40:00 ERROR [SITE001] Cabinet high temperature alarm still active
"""),
    "冷氣故障後設備過熱": ("2026-12-27 17:00", """\
2026-12-27 12:30:00 INFO [SITE003] periodic report ok
2026-12-27 13:00:00 WARNING [SITE003] Air conditioner failure
2026-12-27 14:30:00 WARNING [SITE003] Room high temperature 38C
2026-12-27 16:00:00 ERROR [SITE003] BBU overheating
2026-12-27 16:40:00 ERROR [SITE003] BBU unexpected restart
2026-12-27 18:30:00 INFO [SITE003] Air conditioner recovered
2026-12-27 19:20:00 INFO [SITE003] Room high temperature alarm cleared
2026-12-27 19:30:00 INFO [SITE003] Unit restarted
"""),
    "停電後電池耗盡": ("2026-12-27 15:45", """\
2026-12-27 12:30:00 INFO [SITE002] periodic report ok
2026-12-27 13:00:00 ERROR [SITE002] Mains power failure, running on battery
2026-12-27 14:10:00 WARNING [SITE002] Cabinet high temperature 41C
2026-12-27 15:20:00 ERROR [SITE002] Battery voltage low 44.1V
2026-12-27 17:05:00 INFO [SITE002] Mains power restored
2026-12-27 17:10:00 INFO [SITE002] Unit restarted
2026-12-27 17:40:00 INFO [SITE002] High temperature alarm cleared
"""),
}
