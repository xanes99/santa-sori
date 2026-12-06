#!/usr/bin/env python3
"""04 CFD実行（OpenFOAM v13: foamRun / incompressibleFluid, 定常RANS k-omega SST）。

機能: 指定ケース/指定速度/全ケース実行、並列計算、コア数指定、途中再開、完了ケースのスキップ、
      計算時間の記録（results/run_times.csv）、進捗表示、エラー時の停止または次ケースへの移行。

使い方:
    python3 04_run_cfd.py --test                         # REF01/REF02/A の 30 m/s（coarse）
    python3 04_run_cfd.py --mesh medium --all            # medium の全ケース
    python3 04_run_cfd.py --mesh medium --velocities 30  # 30 m/s のみ
    python3 04_run_cfd.py --cases REF01_coarse_U030 --cores 4
    python3 04_run_cfd.py --mesh medium --all --on-error continue
中断したケースは同じコマンドを再実行すると最新の反復から再開します。
"""
from __future__ import annotations

import argparse
import csv
import fnmatch
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from common import (CASES_DIR, MESHES_DIR, CSV_DIR, load_config, run_foam, tail, foam_log_has_fatal,  # noqa: E402
                    foam_prefix, check_foam_version, safe_n_cores, warn_if_windows_fs, case_id,
                    read_json, write_json)
import foam_case as FC  # noqa: E402


def time_dirs(path: Path) -> list[float]:
    out = []
    for p in path.iterdir() if path.exists() else []:
        if p.is_dir():
            try:
                out.append(float(p.name))
            except ValueError:
                pass
    return sorted(out)


def latest_iteration(cdir: Path) -> float:
    proc0 = cdir / "processor0"
    t = time_dirs(proc0) if proc0.exists() else time_dirs(cdir)
    return t[-1] if t else 0.0


def n_processor_dirs(cdir: Path) -> int:
    return len(list(cdir.glob("processor[0-9]*")))


def run_with_progress(cfg, cmd: str, cdir: Path, log: Path, n: int, end_iter: int, start_iter: float, desc: str):
    """foamRun を実行し、ログの "Time = N" を読んで進捗バーを表示する。"""
    if n > 1:
      　cmd = f"mpirun --oversubscribe -np {n} {cmd} -parallel"
    full = foam_prefix(cfg) + cmd
    log.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    pat = re.compile(rb"^Time = ([0-9.eE+-]+)", re.M)
    with open(log, "w", encoding="utf-8") as fh:
        fh.write(f"# command: {cmd}\n# started: {time.ctime()}\n")
        fh.flush()
        proc = subprocess.Popen(["bash", "-c", full], cwd=cdir, stdout=fh, stderr=subprocess.STDOUT)
        bar = tqdm(total=end_iter, initial=int(start_iter), desc=desc, unit="it", leave=True,
                   dynamic_ncols=True)
        last = start_iter
        while proc.poll() is None:
            time.sleep(5)
            try:
                with open(log, "rb") as rf:
                    rf.seek(max(0, log.stat().st_size - 20000))
                    hits = pat.findall(rf.read())
                if hits:
                    it = float(hits[-1])
                    if it > last:
                        bar.update(int(it - last))
                        last = it
            except OSError:
                pass
        bar.close()
    dt = time.time() - t0
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n# exit code: {proc.returncode}\n# elapsed [s]: {dt:.1f}\n")
    return proc.returncode, dt


def record_time(row: dict):
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    f = CSV_DIR / "run_times.csv"
    new = not f.exists()
    with open(f, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)


def prepare_mesh(cid: str, info: dict) -> bool:
    cdir = CASES_DIR / cid
    mdir = MESHES_DIR / info["mesh_id"]
    dst = cdir / "constant" / "polyMesh"
    if dst.exists():
        return True
    if not (mdir / ".mesh_done").exists():
        print(f"[ERROR] {cid}: メッシュ {info['mesh_id']} が未作成です。03_run_mesh.py を先に実行してください。")
        return False
    shutil.copytree(mdir / "constant" / "polyMesh", dst)
    return True


def run_case(cfg, cid: str, n: int) -> str:
    """戻り値: 'done' | 'skipped' | 'failed'"""
    cdir = CASES_DIR / cid
    info = read_json(cdir / "case_info.json")
    if info is None:
        print(f"[ERROR] {cid}: case_info.json がありません")
        return "failed"
    if (cdir / ".cfd_done").exists():
        print(f"[SKIP] {cid}: 計算完了済み")
        return "skipped"
    if not prepare_mesh(cid, info):
        return "failed"

    end_iter = info["end_iterations"]
    logs = cdir / "logs"
    logs.mkdir(exist_ok=True)
    nproc_existing = n_processor_dirs(cdir)
    restart = latest_iteration(cdir) > 0
    if restart and nproc_existing and nproc_existing != n:
        print(f"[WARN] {cid}: 既存の分割数 {nproc_existing} で再開します（指定 {n} は無視）")
        n = nproc_existing
    (cdir / "system" / "decomposeParDict").write_text(FC.decompose(n), encoding="utf-8")

    t0 = time.time()
    steps = []
    if not restart:
        if n > 1:
            steps.append(("decomposePar", "decomposePar -force", 1))
        if cfg["run"]["potential_init"]:
            # v13 の potentialFoam は既定で関数オブジェクトを実行しない（-noFunctionObjects は無い）
            steps.append(("potentialFoam", "potentialFoam", n))
    for label, cmd, np_ in steps:
        log = logs / f"log.{label}"
        rc, dt = run_foam(cfg, cmd, cdir, log, np_)
        if rc != 0 or foam_log_has_fatal(log):
            print(f"[ERROR] {cid}: {label} 失敗 (exit={rc})\n{tail(log, 30)}")
            return "failed"

    start = latest_iteration(cdir)
    k = len(list(logs.glob("log.foamRun*")))
    log = logs / ("log.foamRun" if k == 0 else f"log.foamRun.{k}")
    if restart:
        print(f"[INFO] {cid}: 反復 {start:g} から再開")
    rc, dt = run_with_progress(cfg, "foamRun", cdir, log, n, end_iter, start, cid)
    if rc != 0 or foam_log_has_fatal(log):
        timing = read_json(logs / "timing.json", {"elapsed_s": 0.0, "sessions": 0})
        write_json(logs / "timing.json", {"elapsed_s": round(timing["elapsed_s"] + time.time() - t0, 1),
                                          "sessions": timing["sessions"] + 1})
        print(f"[ERROR] {cid}: foamRun 異常終了 (exit={rc})。ログ: {log}\n{tail(log, 40)}")
        return "failed"
    txt = log.read_text(errors="replace")
    reached = latest_iteration(cdir)
    converged_by_residual = "reached convergence criteria" in txt or "converged in" in txt
    if reached < end_iter and not converged_by_residual:
        print(f"[ERROR] {cid}: 反復 {reached:g}/{end_iter} で停止しました（中断?）。再実行すると再開します。")
        return "failed"

    if n > 1:
        rlog = logs / "log.reconstructPar"
        rc, _ = run_foam(cfg, "reconstructPar -latestTime", cdir, rlog, 1)
        if rc != 0 or foam_log_has_fatal(rlog):
            print(f"[ERROR] {cid}: reconstructPar 失敗\n{tail(rlog, 30)}")
            return "failed"
    # 計算時間は再開分も含めて累積（logs/timing.json）
    timing = read_json(logs / "timing.json", {"elapsed_s": 0.0, "sessions": 0})
    total = timing["elapsed_s"] + (time.time() - t0)
    write_json(logs / "timing.json", {"elapsed_s": round(total, 1), "sessions": timing["sessions"] + 1})
    write_json(cdir / ".cfd_done", {"finished": time.ctime(), "iterations": reached, "cores": n,
                                    "elapsed_s": round(total, 1), "residual_converged": converged_by_residual})
    mesh_rep = read_json(MESHES_DIR / info["mesh_id"] / "mesh_report.json", {})
    record_time({"case_id": cid, "formation": info["formation"], "mesh": info["mesh"], "U": info["U"],
                 "cells": mesh_rep.get("cells"), "cores": n, "iterations": reached,
                 "elapsed_s": round(total, 1), "finished": time.strftime("%Y-%m-%d %H:%M:%S")})
    print(f"[DONE] {cid}: {reached:g} 反復, {total / 60:.1f} 分")
    return "done"


def select_cases(cfg, args) -> list[str]:
    allc = sorted(p.name for p in CASES_DIR.iterdir() if (p / "case_info.json").exists()) if CASES_DIR.exists() else []
    if args.test:
        return [case_id(f, args.mesh or "coarse", u) for f, u in cfg["run"]["test_cases"]]
    if args.mesh_study:
        ms = cfg["mesh_study"]
        return [case_id(f, lv, ms["velocity_ms"]) for f in ms["formations"] for lv in ms["levels"]]
    if args.cases:
        sel = [c for c in allc if any(fnmatch.fnmatch(c, pat) or c == pat for pat in args.cases)]
        return sel
    if not (args.all or args.formations or args.velocities):
        sys.exit("[ERROR] --test / --all / --cases / --formations / --velocities / --mesh-study のいずれかを指定してください。")
    sel = []
    for c in allc:
        info = read_json(CASES_DIR / c / "case_info.json")
        if args.mesh and info["mesh"] != args.mesh:
            continue
        if args.formations and info["formation"] not in args.formations:
            continue
        if args.velocities and not any(abs(info["U"] - v) < 1e-6 for v in args.velocities):
            continue
        sel.append(c)
    # 基準ケース → 隊形の順に、低速から実行
    sel.sort(key=lambda c: (not c.startswith("REF"), read_json(CASES_DIR / c / "case_info.json")["U"], c))
    return sel


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", nargs="*", help="ケース名（ワイルドカード可: 'A_*_U030'）")
    ap.add_argument("--formations", nargs="*")
    ap.add_argument("--velocities", nargs="*", type=float)
    ap.add_argument("--mesh", choices=["coarse", "medium", "fine"])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--test", action="store_true", help="テスト計算の3ケース（REF01/REF02/A, 30 m/s, coarse）")
    ap.add_argument("--mesh-study", action="store_true", help="メッシュ依存性確認ケース")
    ap.add_argument("--cores", type=int)
    ap.add_argument("--on-error", choices=["stop", "continue"])
    ap.add_argument("--dry-run", action="store_true", help="対象ケースの表示のみ")
    args = ap.parse_args()

    cfg = load_config()
    cases = select_cases(cfg, args)
    if not cases:
        sys.exit("[ERROR] 対象ケースがありません（02_generate_cases.py で生成済みか確認してください）")
    print(f"[INFO] 対象 {len(cases)} ケース: " + ", ".join(cases))
    if args.dry_run:
        return
    warn_if_windows_fs()
    check_foam_version(cfg)
    n = safe_n_cores(cfg, args.cores)
    on_error = args.on_error or cfg["run"]["on_error"]

    summary = {"done": [], "skipped": [], "failed": []}
    t0 = time.time()
    for i, c in enumerate(cases, 1):
        print(f"\n===== [{i}/{len(cases)}] {c} =====")
        st = run_case(cfg, c, n)
        summary[st].append(c)
        if st == "failed" and on_error == "stop":
            print("[STOP] エラーのため停止しました（--on-error continue で次ケースへ進めます）")
            break
    print(f"\n[SUMMARY] 完了 {len(summary['done'])} / スキップ {len(summary['skipped'])} / "
          f"失敗 {len(summary['failed'])}   経過 {(time.time() - t0) / 60:.1f} 分")
    if summary["failed"]:
        print("  失敗: " + ", ".join(summary["failed"]))
        sys.exit(1)


if __name__ == "__main__":
    main()
