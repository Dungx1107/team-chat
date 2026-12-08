"""Tổng hợp kết quả run_repeat.py.

    python summarize_repeat.py > results/repeat/report_summary.md

Cửa sổ "chạy đều": từ hết giai đoạn mở app (arrival_s) tới khi Locust dừng. Mỗi ô: trung vị
các lần lặp, (thấp nhất–cao nhất) nếu có nhiều lần.
"""
import gzip
import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "results" / "repeat"
QUALITY_P95_MS, QUALITY_ERR = 3000, 1.0


def pct(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))] if v else None


def kind(err):
    if not err:
        return None
    if "code=500" in err:
        return "500"
    if re.search(r"[Tt]ime ?out|timed out|RetriesExceeded|Connection", err):
        return "timeout"
    return "khác"


def analyze(path: Path):
    d = json.loads(path.read_text(encoding="utf-8"))
    with gzip.open(path.with_name(path.stem + "_samples.json.gz"), "rt", encoding="utf-8") as f:
        samples = json.load(f)
    t0, t_end = d["marks"]["t0"], d["marks"]["t_end"]
    lo, hi = t0 + d["config"]["arrival_s"], t_end
    w = [s for s in samples if lo <= s[0] < hi]
    rts = [s[1] for s in w]
    errs = [s for s in w if not s[2]]
    kinds = defaultdict(int)
    for s in errs:
        kinds[kind(s[3])] += 1
    by_name = defaultdict(list)
    for s in w:
        by_name[s[4]].append(s[1])
    lc = [r for r in d["locust_cpu"] if lo <= r[0] < hi]
    lc_all = d["locust_cpu"]
    dock = [r for r in d["resources"]["docker"] if lo <= r[0] < hi]
    pgr = [x for t, x in d["resources"]["pg"] if lo <= t < hi]
    cache = (d.get("health") or {}).get("cache") or {}
    avg = lambda v: statistics.mean(v) if v else None
    return {
        "plan": d["plan"], "users": d["users"], "cache": d["cache"], "rep": d["rep"],
        "n": len(w), "rps": len(w) / (hi - lo),
        "p50": pct(rts, 50), "p95": pct(rts, 95), "p99": pct(rts, 99),
        "err": 100 * len(errs) / len(w) if w else None, "kinds": dict(kinds),
        "rooms_p95": pct(by_name.get("GET rooms", []), 95),
        "history_p95": pct(by_name.get("GET history", []), 95),
        "send_p95": pct(by_name.get("POST message", []), 95),
        "db_qps": d["db_calls"] / (t_end - t0),
        "pool_timeout": d["log_counts"]["pool_timeout"],
        "host_cpu": avg([r[2] for r in lc]), "host_cpu_max_all": max((r[2] for r in lc_all), default=None),
        "locust_cpu": avg([r[1] for r in lc]),
        "be_cpu": avg([r[2] for r in dock if r[1] == "teamchat_bench_backend"]),
        "db_cpu": avg([r[2] for r in dock if r[1] == "teamchat_bench_db"]),
        "conns_max": max((x["conns"] for x in pgr), default=None),
        "full_hit": cache.get("full_hit_rate"), "key_hit": cache.get("hit_rate"),
    }


def med(vals, fmt="{:.0f}"):
    vals = [v for v in vals if v is not None]
    if not vals:
        return "—"
    s = fmt.format(statistics.median(vals))
    if len(vals) > 1 and min(vals) != max(vals):
        s += f" ({fmt.format(min(vals))}–{fmt.format(max(vals))})"
    return s


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    runs = [analyze(p) for p in sorted(ROOT.glob("R_*.json"))]
    groups = defaultdict(list)
    for r in runs:
        groups[(r["plan"], r["users"], r["cache"])].append(r)
    print("# Đo lặp Cache-Aside\n")
    print(f"Số lượt: {len(runs)}. Cửa sổ chạy đều (sau giai đoạn mở app). "
          f"Đạt chất lượng: p95 < {QUALITY_P95_MS} ms và lỗi < {QUALITY_ERR}%.\n")
    for plan in ("steady", "peak"):
        keys = sorted({(u, c) for (p, u, c) in groups if p == plan})
        if not keys:
            continue
        print(f"## {plan}\n")
        print("| Người | Cache | Lần | rps | p50 / p95 / p99 (ms) | Lỗi % | Loại lỗi | Đạt | "
              "p95 rooms / history / gửi tin | Truy vấn DB/s | Chờ pool quá hạn | "
              "CPU backend / DB | Kết nối DB max | Trúng cache: request / key | CPU máy TB (max cả lượt) / Locust |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for u, c in keys:
            rs = groups[(plan, u, c)]
            g = lambda k: [r[k] for r in rs]
            kinds = defaultdict(int)
            for r in rs:
                for k, v in r["kinds"].items():
                    kinds[k] += v
            ok = sum(1 for r in rs if r["p95"] < QUALITY_P95_MS and r["err"] < QUALITY_ERR)
            hit = lambda k: [None if r[k] is None else 100 * r[k] for r in rs]
            print(f"| {u} | {'bật' if c else 'tắt'} | {len(rs)} | {med(g('rps'), '{:.1f}')} | "
                  f"{med(g('p50'))} / {med(g('p95'))} / {med(g('p99'))} | {med(g('err'), '{:.2f}')} | "
                  f"{dict(kinds) or '—'} | {ok}/{len(rs)} | "
                  f"{med(g('rooms_p95'))} / {med(g('history_p95'))} / {med(g('send_p95'))} | "
                  f"{med(g('db_qps'))} | {med(g('pool_timeout'))} | {med(g('be_cpu'))}% / {med(g('db_cpu'))}% | "
                  f"{med(g('conns_max'))} | {med(hit('full_hit'), '{:.1f}')}% / {med(hit('key_hit'), '{:.1f}')}% | "
                  f"{med(g('host_cpu'))}% ({med(g('host_cpu_max_all'))}%) / {med(g('locust_cpu'))}% |")
        print()


if __name__ == "__main__":
    main()
