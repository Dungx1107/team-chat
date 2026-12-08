"""Tổng hợp kết quả run_fault.py thành bảng trước/sau.

    python summarize.py [thư mục results] > results/report_summary.md

Cửa sổ thời gian, tính theo thời điểm request BẮT ĐẦU (fs = lúc tạo sự cố):
    mốc        [fs-120, fs)     chat đều, chưa có sự cố
    sự cố      [fs, fs+60)
    sau sự cố  [fs+60, fs+180)  (H7/H7b: sự cố không gỡ, vẫn tính cửa sổ này)
Mỗi chỉ số lấy trung vị các lần lặp; trong ngoặc là thấp nhất–cao nhất.
"""
import gzip
import json
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

SLOW_MS = 5000
BUCKET_S = 5
RECOVERED_ERR_PCT = 2.0


def pct(values, p):
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))]


def err_kind(err):
    if not err:
        return None
    if "503" in err:
        return "503"
    if "500" in err:
        return "500"
    if re.search(r"[Tt]ime ?out|timed out|RetriesExceeded|ConnectionRefused|ConnectionReset", err):
        return "timeout"
    return "khác"


def window_stats(samples, lo, hi):
    w = [s for s in samples if lo <= s[0] < hi]
    rts = [s[1] for s in w]
    errs = [s for s in w if not s[2]]
    kinds = defaultdict(int)
    for s in errs:
        kinds[err_kind(s[3])] += 1
    return {
        "n": len(w), "rps": round(len(w) / (hi - lo), 1),
        "err_pct": round(100 * len(errs) / len(w), 2) if w else None,
        "p50": pct(rts, 50), "p95": pct(rts, 95), "p99": pct(rts, 99),
        "slow": sum(1 for r in rts if r > SLOW_MS), "kinds": dict(kinds),
    }


def recovery_time(samples, start, end):
    """Giây từ `start` tới đầu ô 5 s mà từ đó trở đi lỗi luôn dưới 2%. None: không phục hồi."""
    buckets = defaultdict(lambda: [0, 0])
    for s in samples:
        if start <= s[0] < end:
            b = int((s[0] - start) // BUCKET_S)
            buckets[b][0] += 1
            buckets[b][1] += 0 if s[2] else 1
    last = int((end - start) // BUCKET_S) - 1
    good_from = None
    for b in range(last, -1, -1):
        n, e = buckets.get(b, [0, 0])
        if n == 0 or 100 * e / n >= RECOVERED_ERR_PCT:
            break
        good_from = b
    return None if good_from is None else good_from * BUCKET_S


def log_time(line):
    ts = line.split()[0]
    ts = re.sub(r"(\.\d{6})\d*Z$", r"\1+00:00", ts)
    return datetime.fromisoformat(ts).timestamp()


def first_transition(lines, comp, to_state, after):
    for ln in lines:
        if f"health: {comp} " in ln and f"-> {to_state}" in ln:
            t = log_time(ln)
            if t >= after - 1:
                return round(t - after, 1)
    return None


def autoheal_time(log, after):
    for ln in log.splitlines():
        m = re.match(r"(\d\d)-(\d\d)-(\d{4}) (\d\d:\d\d:\d\d) .*unhealthy", ln)
        if m:
            d, mo, y, hms = m.groups()
            t = datetime.fromisoformat(f"{y}-{mo}-{d}T{hms}+00:00").timestamp()
            if t >= after - 1:
                return round(t - after, 1)
    return None


def probe_stats(probe, name, lo, hi):
    rows = [r for r in probe if r[0] == name and lo <= r[1] < hi]
    ok = [r for r in rows if isinstance(r[2], int) and 200 <= r[2] < 300]
    codes = defaultdict(int)
    for r in rows:
        codes[str(r[2]).split(":")[0]] += 1
    rts = [r[3] for r in rows]
    return {"n": len(rows), "ok_pct": round(100 * len(ok) / len(rows), 1) if rows else None,
            "p50": pct(rts, 50), "max": max(rts) if rts else None, "codes": dict(codes)}


def first_fast_503(probe, name, after, max_ms=500):
    for r in sorted((r for r in probe if r[0] == name and r[1] >= after), key=lambda r: r[1]):
        if r[2] == 503 and r[3] <= max_ms:
            return round(r[1] - after, 1)
    return None


def resource_stats(res, lo, hi):
    """Trung bình/cao nhất trong cửa sổ; None nếu lượt đo chưa ghi tài nguyên."""
    if not res:
        return None
    def series(name, i):
        return [row[i] for row in res["docker"] if row[1] == name and lo <= row[0] < hi]
    be_cpu, be_mem = series("teamchat_bench_backend", 2), series("teamchat_bench_backend", 3)
    db_cpu = series("teamchat_bench_db", 2)
    pg = [(t, d) for t, d in res["pg"] if lo <= t < hi]
    xact_rate = None
    if len(pg) >= 2:
        xact_rate = (pg[-1][1]["xact"] - pg[0][1]["xact"]) / (pg[-1][0] - pg[0][0])
    avg = lambda v: sum(v) / len(v) if v else None
    return {
        "be_cpu": avg(be_cpu), "be_mem_max": max(be_mem) if be_mem else None, "db_cpu": avg(db_cpu),
        "conns_max": max((d["conns"] for _, d in pg), default=None),
        "active_max": max((d["active"] for _, d in pg), default=None),
        "lock_wait_max": max((d["lock_wait"] for _, d in pg), default=None),
        "xact_rate": xact_rate,
    }


def analyze(path: Path):
    d = json.loads(path.read_text(encoding="utf-8"))
    with gzip.open(path.with_name(path.stem + "_samples.json.gz"), "rt", encoding="utf-8") as f:
        samples = json.load(f)
    m, probe = d["marks"], d["probe"]
    fs, t_end = m["fault_start"], m["t_end"]
    steady0 = m["t0"] + d["config"]["arrival_s"]
    r = {
        "case": d["case"], "users": d["users"], "label": d["label"], "rep": d["rep"],
        "base": window_stats(samples, fs - 120, fs),
        "fault": window_stats(samples, fs, fs + 60),
        "after": window_stats(samples, fs + 60, fs + 180),
        "steady": window_stats(samples, steady0, t_end),
        "probe_fault": {n: probe_stats(probe, n, fs, fs + 60) for n in ("health", "rooms", "send", "group")},
        "restarts": d["backend_state"],
        "res": {w: resource_stats(d.get("resources"), lo, hi) for w, (lo, hi) in
                {"base": (fs - 120, fs), "fault": (fs, fs + 60), "after": (fs + 60, fs + 180)}.items()},
    }
    recover_from = m.get("fault_end", fs)
    r["recovery_s"] = recovery_time(samples, recover_from, t_end)
    log = d["health_log"]
    r["mttd_db"] = first_transition(log, "database", "down", fs)
    r["mttd_lk"] = first_transition(log, "livekit", "down", fs)
    r["db_down_events"] = sum(1 for ln in log if "health: database " in ln and "-> down" in ln)
    r["db_degraded_events"] = sum(1 for ln in log if "health: database " in ln and "-> degraded" in ln)
    r["fast503_rooms"] = first_fast_503(probe, "rooms", fs)
    r["fast503_group"] = first_fast_503(probe, "group", fs)
    r["unhealthy_s"] = autoheal_time(d.get("autoheal_log", ""), fs)
    return r


def med(values, fmt="{:.0f}"):
    vals = [v for v in values if v is not None]
    missing = len(values) - len(vals)
    if not vals:
        return "không" if values else "—"
    s = fmt.format(statistics.median(vals))
    if len(vals) > 1 and min(vals) != max(vals):
        s += f" ({fmt.format(min(vals))}–{fmt.format(max(vals))})"
    if missing:
        s += f", {missing}/{len(values)} lần không"
    return s


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "results"
    runs = [analyze(p) for p in sorted(root.glob("*.json"))]
    groups = defaultdict(list)
    for r in runs:
        groups[(r["case"], r["users"], r["label"])].append(r)

    def rows_for(case, users):
        return [(lab, groups.get((case, users, lab), [])) for lab in ("before", "after")]

    def g(rs, f):
        return [f(r) for r in rs]

    print("# Kết quả đo Health Endpoint Monitoring\n")
    print(f"Số lượt: {len(runs)}. Trung vị các lần lặp, (thấp nhất–cao nhất). "
          f"\"chậm\" = request quá {SLOW_MS // 1000} s.\n")

    cases = sorted({(r["case"], r["users"]) for r in runs}, key=lambda x: (x[0], x[1]))
    for case, users in cases:
        print(f"## {case}, {users} người dùng\n")
        print("| Bản | Lần | Mốc: p95 / lỗi | Sự cố: p95 / lỗi | Sự cố: request chậm | Sự cố: rps | "
              "Sau sự cố: p95 / lỗi | Phục hồi (s) |")
        print("|---|---|---|---|---|---|---|---|")
        for lab, rs in rows_for(case, users):
            if not rs:
                continue
            print(f"| {lab} | {len(rs)} | {med(g(rs, lambda r: r['base']['p95']))} ms / "
                  f"{med(g(rs, lambda r: r['base']['err_pct']), '{:.2f}')}% | "
                  f"{med(g(rs, lambda r: r['fault']['p95']))} ms / {med(g(rs, lambda r: r['fault']['err_pct']), '{:.1f}')}% | "
                  f"{med(g(rs, lambda r: r['fault']['slow']))} | {med(g(rs, lambda r: r['fault']['rps']), '{:.1f}')} | "
                  f"{med(g(rs, lambda r: r['after']['p95']))} ms / {med(g(rs, lambda r: r['after']['err_pct']), '{:.2f}')}% | "
                  f"{med(g(rs, lambda r: r['recovery_s']))} |")
        print()
        print("| Bản | Phát hiện (log) | 503 nhanh đầu tiên: rooms / group | /health lúc sự cố: p50 / max | "
              "Gửi tin lúc sự cố: thành công | Gọi nhóm lúc sự cố: p50 / mã | Loại lỗi (Locust, lúc sự cố) |")
        print("|---|---|---|---|---|---|---|")
        for lab, rs in rows_for(case, users):
            if not rs:
                continue
            mttd = med(g(rs, lambda r: r["mttd_db"] if r["mttd_db"] is not None else r["mttd_lk"]), "{:.1f}")
            if case.startswith("H7"):
                mttd = "unhealthy sau " + med(g(rs, lambda r: r["unhealthy_s"]), "{:.0f}") + " s"
            kinds = defaultdict(int)
            for r in rs:
                for k, v in r["fault"]["kinds"].items():
                    kinds[k] += v
            codes = defaultdict(int)
            for r in rs:
                for k, v in r["probe_fault"]["group"]["codes"].items():
                    codes[k] += v
            print(f"| {lab} | {mttd} | {med(g(rs, lambda r: r['fast503_rooms']), '{:.1f}')} / "
                  f"{med(g(rs, lambda r: r['fast503_group']), '{:.1f}')} | "
                  f"{med(g(rs, lambda r: r['probe_fault']['health']['p50']))} / "
                  f"{med(g(rs, lambda r: r['probe_fault']['health']['max']))} ms | "
                  f"{med(g(rs, lambda r: r['probe_fault']['send']['ok_pct']), '{:.0f}')}% | "
                  f"{med(g(rs, lambda r: r['probe_fault']['group']['p50']))} ms / {dict(codes)} | "
                  f"{dict(kinds) or '—'} |")
        if any(r["res"]["base"] for _, rs in rows_for(case, users) for r in rs):
            print()
            print("Tài nguyên (chỉ các lượt có ghi). CPU: % của một nhân, cộng mọi tiến trình; "
                  "kết nối DB: số kết nối của app tới Postgres.\n")
            print("| Bản | Cửa sổ | CPU backend TB | RAM backend max (MiB) | CPU DB TB | "
                  "Kết nối DB max / đang chạy max / chờ khóa max | Giao dịch DB/s |")
            print("|---|---|---|---|---|---|---|")
            for lab, rs in rows_for(case, users):
                rs = [r for r in rs if r["res"]["base"]]
                if not rs:
                    continue
                for w, wname in (("base", "mốc"), ("fault", "sự cố"), ("after", "sau sự cố")):
                    v = lambda k: g(rs, lambda r: r["res"][w][k])
                    print(f"| {lab} ({len(rs)}) | {wname} | {med(v('be_cpu'))}% | {med(v('be_mem_max'))} | "
                          f"{med(v('db_cpu'))}% | {med(v('conns_max'))} / {med(v('active_max'))} / "
                          f"{med(v('lock_wait_max'))} | {med(v('xact_rate'), '{:.1f}')} |")
        if case in ("H0", "H8"):
            print()
            print("| Bản | Toàn đoạn chat đều: p50 / p95 / p99 / lỗi | rps | DB bị báo down (lần) | DB báo degraded (lần) |")
            print("|---|---|---|---|---|")
            for lab, rs in rows_for(case, users):
                if not rs:
                    continue
                print(f"| {lab} | {med(g(rs, lambda r: r['steady']['p50']))} / {med(g(rs, lambda r: r['steady']['p95']))} / "
                      f"{med(g(rs, lambda r: r['steady']['p99']))} ms / {med(g(rs, lambda r: r['steady']['err_pct']), '{:.2f}')}% | "
                      f"{med(g(rs, lambda r: r['steady']['rps']), '{:.1f}')} | "
                      f"{med(g(rs, lambda r: r['db_down_events']))} | {med(g(rs, lambda r: r['db_degraded_events']))} |")
        print()


if __name__ == "__main__":
    main()
