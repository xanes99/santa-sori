#!/usr/bin/env python3
"""03 メッシュ作成: surfaceFeatures → blockMesh → snappyHexMesh → checkMesh を順に実行する。

  - 各コマンドの終了コードとログ（FOAM FATAL）を確認し、異常時は後続処理を停止
  - ログはメッシュごとに cases/phase1/_meshes/<mesh_id>/logs/ に保存し、checkMesh ログと判定結果を
    results/mesh_validation/ にも保存
  - 作成済みメッシュ（.mesh_done あり）は再生成しない
  - 同じ隊形・同じメッシュ設定なら、流速の異なるケースはこのメッシュを共有する

注意（OpenFOAM v13）: snappyHexMesh は既定で上書き動作です。仕様どおり -overwrite を付けていますが、
      v13 では「非推奨（既定動作）」のオプションとして受け付けられます。

使い方:
    python3 03_run_mesh.py --test                   # REF01/REF02/A の coarse メッシュ
    python3 03_run_mesh.py --mesh medium             # medium の全隊形
    python3 03_run_mesh.py --mesh-ids REF01_coarse     # 1つだけ
    python3 03_run_mesh.py --mesh coarse --serial    # snappyHexMesh を1コアで実行
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from common import (MESHES_DIR, MESH_VAL_DIR, load_config, run_foam, tail, foam_log_has_fatal, check_foam_version,  # noqa: E402
                    safe_n_cores, warn_if_windows_fs, mesh_id, write_json, read_json, system_resources)
import foam_case as FC  # noqa: E402

HARD_ERRORS = ["Zero or negative cell volume", "negative volume", "Error in face pyramids",
               "Open cells", "Incorrect", "Wrong", "Boundary openness", "upper triangular",
               "illegal", "Number of edges not aligned"]


def parse_checkmesh(log_text: str, expected_patches: list[str], cfg) -> dict:
    r = {"cells": None, "max_non_ortho": None, "avg_non_ortho": None, "max_skewness": None,
         "mesh_ok": "Mesh OK." in log_text, "failed_checks": 0, "warnings": [], "hard_errors": [],
         "patches": {}}
    if m := re.search(r"^\s*cells:\s+(\d+)", log_text, re.M):
        r["cells"] = int(m.group(1))
    if m := re.search(r"Mesh non-orthogonality Max:\s*([\d.eE+-]+)\s+average:\s*([\d.eE+-]+)", log_text):
        r["max_non_ortho"], r["avg_non_ortho"] = float(m.group(1)), float(m.group(2))
    if m := re.search(r"Max skewness = ([\d.eE+-]+)", log_text):
        r["max_skewness"] = float(m.group(1))
    if m := re.search(r"Failed (\d+) mesh checks", log_text):
        r["failed_checks"] = int(m.group(1))
    for line in log_text.splitlines():
        s = line.strip()
        if s.startswith("***"):
            if any(k.lower() in s.lower() for k in HARD_ERRORS):
                r["hard_errors"].append(s)
            else:
                r["warnings"].append(s)
    # パッチ一覧（"Patch  Faces  Points ..." 表）
    for name in expected_patches + ["inlet", "outlet", "side_left", "side_right", "top", "bottom"]:
        if m := re.search(rf"^\s*{name}\s+(\d+)\s+(\d+)", log_text, re.M):
            r["patches"][name] = int(m.group(1))
    lim = cfg["mesh"]["check"]
    if r["max_non_ortho"] is not None and r["max_non_ortho"] > lim["abort_max_non_ortho"]:
        r["hard_errors"].append(f"max non-orthogonality {r['max_non_ortho']} > {lim['abort_max_non_ortho']}")
    if r["max_skewness"] is not None and r["max_skewness"] > lim["abort_max_skewness"]:
        r["hard_errors"].append(f"max skewness {r['max_skewness']} > {lim['abort_max_skewness']}")
    missing = [p for p in expected_patches if r["patches"].get(p, 0) <= 0]
    if missing:
        r["hard_errors"].append(f"物体パッチが存在しない／面数0: {missing}")
    if r["cells"] is None:
        r["hard_errors"].append("checkMesh の出力からセル数を読み取れません")
    return r


def parse_layers(snappy_log: str) -> dict:
    """snappyHexMesh ログの層追加サマリ（patch faces layers thickness）を読む（取れなければ空）。"""
    out = {}
    for m in re.finditer(r"^\s*(reindeer_\d\d|sleigh)\s+(\d+)\s+([\d.]+)\s+([\d.eE+-]+)\s+([\d.]+)",
                         snappy_log, re.M):
        out[m.group(1)] = {"faces": int(m.group(2)), "avg_layers": float(m.group(3)),
                           "thickness_m": float(m.group(4)), "thickness_pct": float(m.group(5))}
    return out


def run_mesh(cfg, mid: str, n: int, parallel: bool) -> bool:
    mdir = MESHES_DIR / mid
    info = read_json(mdir / "mesh_info.json")
    if info is None:
        print(f"[ERROR] {mid}: mesh_info.json がありません。02_generate_cases.py を先に実行してください。")
        return False
    if (mdir / ".mesh_done").exists() and (mdir / "constant" / "polyMesh").exists():
        print(f"[SKIP] {mid}: メッシュ作成済み")
        return True
    # 途中で失敗した残骸を整理（メッシュ用ケース内のみ）
    for p in list(mdir.glob("processor*")) + [mdir / "constant" / "polyMesh"]:
        if p.exists():
            shutil.rmtree(p)
    logs = mdir / "logs"
    logs.mkdir(exist_ok=True)
    (mdir / "system" / "decomposeParDict").write_text(FC.decompose(n), encoding="utf-8")

    steps = []
    if (mdir / "system" / "surfaceFeaturesDict").exists():
        steps.append(("surfaceFeatures", "surfaceFeatures", 1))
    steps.append(("blockMesh", "blockMesh", 1))
    if parallel and n > 1:
        steps += [("decomposePar", "decomposePar -force", 1),
                  ("snappyHexMesh", "snappyHexMesh -overwrite", n),
                  ("reconstructPar", "reconstructPar -constant", 1)]
    else:
        steps.append(("snappyHexMesh", "snappyHexMesh -overwrite", 1))
    steps.append(("checkMesh", "checkMesh", 1))

    t_all = time.time()
    for label, cmd, np_ in steps:
        log = logs / f"log.{label}"
        print(f"  - {label:16s} ... ", end="", flush=True)
        rc, dt = run_foam(cfg, cmd, mdir, log, np_)
        fatal = foam_log_has_fatal(log)
        # checkMesh はメッシュ不良時に非0終了することがあるため、結果は後段で判定する
        if (rc != 0 and label != "checkMesh") or fatal:
            print(f"NG (exit={rc}, {dt:.0f}s)")
            print(f"[ERROR] {mid}: {label} が異常終了しました。ログ: {log}\n----- log tail -----\n{tail(log, 30)}")
            if label == "reconstructPar":
                print("[HINT] 並列メッシュの再構成に失敗した場合は --serial で再実行してください。")
            return False
        print(f"OK ({dt:.0f}s)")
        if label == "reconstructPar":
            for p in mdir.glob("processor*"):
                shutil.rmtree(p)

    rep = parse_checkmesh((logs / "log.checkMesh").read_text(errors="replace"), info["patches"], cfg)
    snappy_log = (logs / "log.snappyHexMesh").read_text(errors="replace")
    rep["layers"] = parse_layers(snappy_log)
    rep["elapsed_s"] = round(time.time() - t_all, 1)
    write_json(mdir / "mesh_report.json", rep)
    MESH_VAL_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(logs / "log.checkMesh", MESH_VAL_DIR / f"{mid}_checkMesh.log")
    write_json(MESH_VAL_DIR / f"{mid}_mesh_report.json", rep)
    print(f"  cells={rep['cells']}  maxNonOrtho={rep['max_non_ortho']}  maxSkew={rep['max_skewness']}  "
          f"failedChecks={rep['failed_checks']}")
    for w in rep["warnings"]:
        print(f"  [WARN] {w}")
    if rep["hard_errors"]:
        for e in rep["hard_errors"]:
            print(f"  [ERROR] {e}")
        print(f"[ERROR] {mid}: 重大なメッシュ不良のため CFD 計算に進みません。")
        return False
    ncpu, mem = system_resources()
    if mem and rep["cells"] and rep["cells"] / 1e6 * 1.2 > mem * 0.7:
        print(f"  [WARN] セル数 {rep['cells']:,} に対しメモリ {mem:.1f} GB は不足気味です。")
    (mdir / ".mesh_done").write_text(time.ctime())
    print(f"[DONE] {mid}  ({rep['elapsed_s']:.0f}s)")
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mesh", choices=["coarse", "medium", "fine"])
    ap.add_argument("--formations", nargs="*")
    ap.add_argument("--mesh-ids", nargs="*", help="cases/phase1/_meshes/ 以下のディレクトリ名を直接指定")
    ap.add_argument("--test", action="store_true", help="テスト計算の3ケース（REF01/REF02/A）の coarse メッシュ")
    ap.add_argument("--mesh-study", action="store_true", help="メッシュ依存性確認ケースのメッシュ")
    ap.add_argument("--cores", type=int)
    ap.add_argument("--serial", action="store_true", help="snappyHexMesh を並列化しない")
    ap.add_argument("--keep-going", action="store_true", help="失敗しても次のメッシュに進む")
    args = ap.parse_args()

    cfg = load_config()
    warn_if_windows_fs()
    check_foam_version(cfg)
    n = safe_n_cores(cfg, args.cores)
    parallel = cfg["mesh"]["parallel"] and not args.serial

    if args.mesh_ids:
        mids = args.mesh_ids
    elif args.test:
        mids = [mesh_id(f, args.mesh or "coarse") for f, _ in cfg["run"]["test_cases"]]
    elif args.mesh_study:
        ms = cfg["mesh_study"]
        mids = [mesh_id(f, lv) for f in ms["formations"] for lv in ms["levels"]]
    else:
        mesh = args.mesh or "coarse"
        fms = args.formations or list(cfg["formations_to_run"])
        mids = [mesh_id(f, mesh) for f in fms]
        mids += sorted(p.name for p in MESHES_DIR.glob(f"*_{mesh}_dom*") if not args.formations)
    mids = list(dict.fromkeys(mids))

    ok_all = True
    for i, mid in enumerate(mids, 1):
        print(f"[{i}/{len(mids)}] {mid}")
        if not (MESHES_DIR / mid).exists():
            print(f"[ERROR] cases/phase1/_meshes/{mid} がありません。02_generate_cases.py を先に実行してください。")
            ok_all = False
            if not args.keep_going:
                break
            continue
        if not run_mesh(cfg, mid, n, parallel):
            ok_all = False
            if not args.keep_going:
                break
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
