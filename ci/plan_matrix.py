#!/usr/bin/env python3
"""GitHub Actions 用: 実行モードから計算ケースの一覧（ジョブの matrix）を作る。

    python3 ci/plan_matrix.py --mode test
    python3 ci/plan_matrix.py --mode phase1 --mesh medium
    python3 ci/plan_matrix.py --mode custom --mesh coarse --formations "A_traditional E_v_formation" --velocities "30"

標準出力に {"include": [{"formation", "velocity", "mesh", "scale", "case_id"}, ...]} の JSON を1行で出す。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from common import load_config, case_id  # noqa: E402


def plan(cfg, mode, mesh, formations, velocities):
    if mode == "test":                       # テスト計算（REF01 / REF02 / Case A, 30 m/s）
        jobs = [(f, u, mesh or "coarse", 1.0) for f, u in cfg["run"]["test_cases"]]
    elif mode == "phase1":                   # 全隊形 × 全速度
        jobs = [(f, u, mesh or "medium", 1.0) for f in cfg["formations_to_run"] for u in cfg["flow"]["velocities_ms"]]
    elif mode == "mesh-study":               # メッシュ依存性（REF01・Case A × 3水準）
        ms = cfg["mesh_study"]
        jobs = [(f, ms["velocity_ms"], lv, 1.0) for f in ms["formations"] for lv in ms["levels"]]
    elif mode == "domain-study":             # 領域依存性
        ds = cfg["domain_study"]
        jobs = [(ds["formation"], ds["velocity_ms"], ds["mesh"], s) for s in [1.0] + ds["scales"]]
    elif mode == "collect-only":             # 計算はせず、過去の実行結果を集計し直す（ジョブは実行されない）
        return {"include": [{"formation": "-", "velocity": 0, "mesh": "-", "scale": 1.0, "case_id": "collect-only"}]}
    elif mode == "custom":                   # 隊形・速度を指定
        fms = formations or cfg["formations_to_run"]
        vels = velocities or cfg["flow"]["velocities_ms"]
        jobs = [(f, u, mesh or "medium", 1.0) for f in fms for u in vels]
    else:
        raise SystemExit(f"未知のモード: {mode}")
    for f, *_ in jobs:
        if f not in cfg["formations"]:
            raise SystemExit(f"config.json に未定義の隊形: {f}")
    inc = [{"formation": f, "velocity": u, "mesh": m, "scale": s, "case_id": case_id(f, m, u, s)}
           for f, u, m, s in jobs]
    if len(inc) > 256:
        raise SystemExit("1回の実行で 256 ジョブまで（GitHub Actions の matrix 上限）")
    return {"include": inc}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True)
    ap.add_argument("--mesh", default="")
    ap.add_argument("--formations", default="", help="空白区切り（custom 用）")
    ap.add_argument("--velocities", default="", help="空白区切り（custom 用）")
    a = ap.parse_args()
    cfg = load_config()
    m = plan(cfg, a.mode, a.mesh or None, a.formations.split(), [float(v) for v in a.velocities.split()])
    print(json.dumps(m, ensure_ascii=False))
    print(f"[INFO] {len(m['include'])} ジョブ: " + ", ".join(j["case_id"] for j in m["include"]), file=sys.stderr)


if __name__ == "__main__":
    main()
