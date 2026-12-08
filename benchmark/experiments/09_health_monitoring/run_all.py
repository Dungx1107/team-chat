"""Chạy toàn bộ ma trận đo trước/sau. Chạy lại được: bỏ qua lượt đã có kết quả.

    python run_all.py --before-repo ../team-chat-main-wt

--before-repo: bản mã nguồn TRƯỚC cải tiến (git worktree của main). Bản SAU là repo chứa script này.
Thứ tự: lặp theo lượt lặp, trong mỗi lượt chạy xen kẽ trước/sau cho từng kịch bản, để nếu
máy chậm dần theo thời gian thì hai bản chịu ảnh hưởng như nhau.
"""
import argparse
import ctypes
import sys
import time
import traceback
from pathlib import Path

from run_fault import HERE, ROOT, run_one

# (kịch bản, số người dùng, số lần lặp)
MATRIX = [
    ("H0", 200, 3), ("H0", 500, 3),     # chi phí lúc bình thường
    ("H2", 200, 3), ("H2", 500, 3),     # DB treo: lỗi lan rộng tăng theo tải
    ("H2", 800, 3),                     # DB treo gần ngưỡng chịu tải (bể kết nối gần đầy)
    ("H5", 500, 3),                     # LiveKit chết, có 2 cuộc gọi nhóm đang diễn ra
    ("H7", 500, 3),                     # backend treo toàn bộ
    ("H8", 1000, 3),                    # quá tải, không sự cố: có báo động nhầm không
    ("H7b", 500, 1),                    # một trong 4 worker treo: điểm mù đã biết
]


def keep_awake():
    """Giữ máy không ngủ trong lúc đo (Windows), tự hết hiệu lực khi tiến trình kết thúc."""
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    except Exception:
        pass


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("--before-repo", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, default=HERE / "results")
    p.add_argument("--only", nargs="*", help="chỉ chạy các kịch bản này, vd. H2 H5")
    a = p.parse_args()
    keep_awake()
    repos = {"before": a.before_repo.resolve(), "after": ROOT}

    plan = []
    for rep in range(1, 4):
        for case, users, reps in MATRIX:
            if rep <= reps and (not a.only or case in a.only):
                plan += [(case, users, rep, label) for label in ("before", "after")]
    todo = [x for x in plan if not (a.out_dir / f"{x[0]}_u{x[1]}_{x[3]}_r{x[2]}.json").exists()]
    print(f"{len(todo)}/{len(plan)} lượt cần chạy, ~{len(todo) * 8} phút", flush=True)

    for i, (case, users, rep, label) in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}]", end=" ", flush=True)
        for attempt in (1, 2):
            try:
                run_one(repos[label], label, case, users, rep, a.out_dir)
                break
            except Exception:
                traceback.print_exc()
                print(f"   lượt lỗi (lần {attempt}), thử lại sau 30 s", flush=True)
                time.sleep(30)
    print(f"XONG TOÀN BỘ ({time.strftime('%H:%M:%S')})", flush=True)


if __name__ == "__main__":
    main()
