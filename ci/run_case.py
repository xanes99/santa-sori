#!/usr/bin/env python3
"""GitHub Actions 用: 1ケース分を「形状 → ケース生成 → メッシュ → CFD」まで実行する。

    python3 ci/run_case.py --formation A_traditional --velocity 30 --mesh medium [--scale 1.0] [--max-hours 5.3]

GitHub のジョブは最長6時間で強制終了されるため、--max-hours を超えたら計算を止めて、
途中までの結果（postProcessing とログ）を残す。止めたケースは .cfd_done が無いため、
05 の集計では「未完了」として扱われる（正常な結果として集計しない）。
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
from common import case_id, mesh_id  # noqa: E402

T0 = time.time()


def step(args: list[str], limit_s: float | None = None) -> int:
    """子スクリプトを実行（出力はそのまま GitHub のログに出る）。limit_s を超えたら停止。"""
    print(f"\n::group::python3 {' '.join(args)}", flush=True)
    p = subprocess.Popen([sys.executable] + args, cwd=ROOT, start_new_session=True)
    try:
        rc = p.wait(timeout=limit_s)
    except subprocess.TimeoutExpired:
        print(f"::warning::制限時間に達したため計算を停止します（{limit_s / 3600:.2f} h）", flush=True)
        os.killpg(p.pid, signal.SIGTERM)          # mpirun と foamRun をまとめて停止
        try:
            p.wait(timeout=60)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
        rc = 124
    print("::endgroup::", flush=True)
    return rc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--formation", required=True)
    ap.add_argument("--velocity", type=float, required=True)
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--cores", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--max-hours", type=float, default=5.3, help="形状生成から計算終了までの上限時間")
    a = ap.parse_args()
    cores = ["--cores", str(a.cores)]
    cid = case_id(a.formation, a.mesh, a.velocity, a.scale)
    mid = mesh_id(a.formation, a.mesh, a.scale)
    print(f"[INFO] ケース {cid}（メッシュ {mid}）、並列数 {a.cores}", flush=True)

    for args in (["01_generate_geometry.py", "--formations", a.formation],
                 ["02_generate_cases.py", "--formations", a.formation, "--velocities", str(a.velocity),
                  "--mesh", a.mesh, "--domain-scale", str(a.scale)] + cores,
                 ["03_run_mesh.py", "--mesh-ids", mid] + cores):
        rc = step(args)
        if rc != 0:
            print(f"::error::{args[0]} が失敗しました（終了コード {rc}）")
            sys.exit(rc)

    remaining = a.max_hours * 3600 - (time.time() - T0)
    rc = step(["04_run_cfd.py", "--cases", cid] + cores, limit_s=max(remaining, 60))
    if rc != 0:
        print(f"::error::04_run_cfd.py が終了コード {rc} で終わりました（124 = 制限時間で停止）")
        sys.exit(rc)
    print(f"[DONE] {cid}  {(time.time() - T0) / 60:.1f} 分")


if __name__ == "__main__":
    main()
