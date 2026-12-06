#!/usr/bin/env python3
"""02 計算ケースの自動生成（OpenFOAM Foundation v13 / incompressibleFluid / 定常RANS k-omega SST）。

templates/incompressible/ のテンプレートを config.json の値で置換して、以下を作成する。
    cases/phase1/_meshes/<隊形>_<mesh>/        メッシュ作成用（blockMesh・surfaceFeatures・snappyHexMesh）
    cases/phase1/<隊形>_<mesh>_U030/           流速別の計算ケース（0/, constant/, system/）
同じ隊形・同じメッシュ設定のメッシュは、流速の異なるケース間で共有する（04 実行時にコピー）。

使い方:
    python3 02_generate_cases.py --test                    # REF01 / REF02 / Case A の 30 m/s（coarse）
    python3 02_generate_cases.py --mesh medium             # config の formations_to_run × velocities_ms
    python3 02_generate_cases.py --formations A_traditional --velocities 30 --mesh fine
    python3 02_generate_cases.py --mesh-study              # メッシュ依存性（REF01, Case A, 30 m/s × 3水準）
    python3 02_generate_cases.py --domain-study            # 領域依存性（計算領域を拡大した代表ケース）
既存ケースは上書きしない。辞書だけ作り直す場合は --update-dicts（0/ と計算結果は保持）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from common import (GEOMETRY_DIR, MESHES_DIR, CASES_DIR, load_config, formation_bodies,  # noqa: E402
                    formation_extent, mesh_id, case_id, scaled_domain, turbulence_inlet,
                    speed_of_sound, write_json, read_json)
import foam_case as FC  # noqa: E402


def refinement_boxes(cfg, bodies):
    """隊形ごとの局所細分化領域（隊形内部ボックスと後流ボックス）を自動生成する。"""
    lo, hi = formation_extent(bodies)
    fm, wk = cfg["mesh"]["formation_box_margin"], cfg["mesh"]["wake_box"]
    fbox = ([lo[0] - fm["front"], lo[1] - fm["side"], lo[2] - fm["vertical"]],
            [hi[0] + fm["rear"], hi[1] + fm["side"], hi[2] + fm["vertical"]])
    wbox = ([lo[0] - fm["front"], lo[1] - wk["side"], lo[2] - wk["vertical"]],
            [hi[0] + wk["length_behind_sleigh"], hi[1] + wk["side"], hi[2] + wk["vertical"]])
    return {"formationBox": fbox, "wakeBox": wbox}


def check_inside_point(cfg, domain, boxes, bodies):
    p = cfg["mesh"]["inside_point"]
    for k in range(3):
        if not (domain[k][0] < p[k] < domain[k][1]):
            sys.exit(f"[ERROR] insidePoint {p} が計算領域の外です。config.json の mesh.inside_point を修正してください。")
    for lo, hi in list(boxes.values()) + [b.bbox for b in bodies]:
        if all(lo[k] <= p[k] <= hi[k] for k in range(3)):
            print(f"[WARN] insidePoint {p} が細分化領域内です。")


def settings_hash(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:12]


def plane_name(axis: str, v: float) -> str:
    return f"{axis}{v:+.2f}".replace(".", "p").replace("+", "")


# --------------------------------------------------------------------------
def make_mesh_case(cfg, formation, mesh, scale, n_cores, update=False):
    bodies = formation_bodies(cfg, formation)
    mid = mesh_id(formation, mesh, scale)
    mdir = MESHES_DIR / mid
    domain = scaled_domain(cfg, bodies, scale)
    lv = cfg["mesh"]["levels"][mesh]
    boxes = refinement_boxes(cfg, bodies)
    check_inside_point(cfg, domain, boxes, bodies)
    spec = {"formation": formation, "mesh": mesh, "domain": domain, "levels": lv, "boxes": boxes,
            "background_offset": cfg["mesh"].get("background_offset"),
            "seed_axis_fraction": cfg["mesh"].get("seed_axis_fraction"),
            "layers": cfg["mesh"]["layers"], "base_cell": cfg["mesh"]["base_cell"],
            "reindeer": cfg["reindeer"], "sleigh": cfg["sleigh"], "layout": cfg["layout"],
            "positions": cfg["formations"][formation]}
    h = settings_hash(spec)
    info = read_json(mdir / "mesh_info.json", {})
    if (mdir / "constant" / "polyMesh").exists():
        if info.get("hash") != h:
            print(f"[WARN] {mid}: 既存メッシュと現在の設定が異なります（作り直す場合は Allclean --meshes で退避・削除）")
        else:
            print(f"[SKIP] {mid}: メッシュ作成済み")
        return mid
    if mdir.exists() and not update and info.get("hash") == h:
        print(f"[SKIP] {mid}: メッシュケース生成済み（未実行）")
        return mid

    # STL のコピー（単位 m）
    geo = mdir / "constant" / "geometry"
    geo.mkdir(parents=True, exist_ok=True)
    for b in bodies:
        f = GEOMETRY_DIR / formation / f"{b.name}.stl"
        if not f.exists():
            sys.exit(f"[ERROR] {f} がありません。先に 01_generate_geometry.py を実行してください。")
        shutil.copy2(f, geo / f.name)
        if b.kind == "reindeer":
            FC.write_seed_axis(geo / f"{b.name}_axis.obj", b, cfg["mesh"].get("seed_axis_fraction", 0.8))

    sysd = mdir / "system"
    FC.write(sysd / "blockMeshDict", FC.block_mesh(domain, cfg["mesh"]["base_cell"],
                                                   cfg["mesh"].get("background_offset", [0, 0, 0])))
    feature = [b.name for b in bodies if b.kind == "sleigh"]
    if feature:                                    # 楕円体には稜線がないため、ソリのみ特徴線を抽出
        FC.write(sysd / "surfaceFeaturesDict", FC.surface_features(feature))
    FC.write(sysd / "snappyHexMeshDict", FC.snappy(bodies, lv, boxes, cfg["mesh"]["layers"],
                                                   cfg["mesh"]["inside_point"]))
    FC.write(sysd / "meshQualityDict", FC.mesh_quality())
    FC.write(sysd / "decomposeParDict", FC.decompose(n_cores))
    FC.write(sysd / "controlDict", FC.control(100, 100, 0))
    FC.write(sysd / "fvSchemes", FC.fv_schemes())
    FC.write(sysd / "fvSolution", FC.fv_solution())
    write_json(mdir / "mesh_info.json", {**spec, "hash": h, "mesh_id": mid,
                                         "patches": [b.name for b in bodies]})
    (mdir / "mesh.foam").touch()
    print(f"[NEW ] mesh {mid}: 領域 X{domain[0]} Y{domain[1]} Z{domain[2]}")
    return mid


def sweep_positions(cfg, formation, u, bodies):
    sw = cfg["sampling"]["wake_sweep"]
    if not sw["enabled"] or formation not in sw["formations"]:
        return []
    if not any(abs(u - v) < 1e-6 for v in sw["velocities_ms"]):
        return []
    lo, hi = formation_extent(bodies)
    xs = np.arange(lo[0] + sw["x_start_offset"], hi[0] + sw["x_end_offset_behind_sleigh"] + 1e-9, sw["dx"])
    return [float(x) + 1e-3 for x in xs]          # セル面と一致しないよう僅かにずらす


def make_flow_case(cfg, formation, mesh, u, scale, mid, n_cores, update=False):
    bodies = formation_bodies(cfg, formation)
    cid = case_id(formation, mesh, u, scale)
    cdir = CASES_DIR / cid
    has_results = cdir.exists() and (any(cdir.glob("processor*")) or (cdir / "postProcessing").exists())
    if cdir.exists() and not update:
        print(f"[SKIP] {cid}: ケース作成済み（辞書の更新は --update-dicts）")
        return cid
    end_iter = cfg["run"]["max_iterations"][mesh]
    k, omega = turbulence_inlet(cfg, u)

    # constant/
    FC.write(cdir / "constant" / "physicalProperties", FC.physical_properties(cfg["air"]["kinematic_viscosity"]))
    FC.write(cdir / "constant" / "momentumTransport", FC.momentum_transport())
    geo = cdir / "constant" / "geometry"
    geo.mkdir(parents=True, exist_ok=True)
    for b in bodies:
        shutil.copy2(GEOMETRY_DIR / formation / f"{b.name}.stl", geo / f"{b.name}.stl")

    # system/
    planes = {plane_name("z", z): ((0, 0, z + 1e-3), (0, 0, 1)) for z in cfg["sampling"]["planes_z"]}
    planes.update({plane_name("y", y): ((0, y + 1e-3, 0), (0, 1, 0)) for y in cfg["sampling"]["planes_y"]})
    sysd = cdir / "system"
    FC.write(sysd / "controlDict", FC.control(end_iter, min(cfg["run"]["write_interval"], end_iter),
                                              cfg["run"]["purge_write"]))
    FC.write(sysd / "fvSchemes", FC.fv_schemes())
    FC.write(sysd / "fvSolution", FC.fv_solution())
    FC.write(sysd / "decomposeParDict", FC.decompose(n_cores))
    FC.write(sysd / "functions", FC.functions(bodies, cfg, u, end_iter, planes,
                                              sweep_positions(cfg, formation, u, bodies)))

    # 0/（計算結果がある場合は保持）
    if not has_results:
        for name, txt in FC.zero_fields(u, k, omega, cfg["domain"]["farfield_bc"]).items():
            FC.write(cdir / "0" / name, txt)
    else:
        print(f"[INFO] {cid}: 計算結果があるため 0/ は更新しません")

    (cdir / "case.foam").touch()                    # ParaView で開く用
    a = speed_of_sound(cfg)
    write_json(cdir / "case_info.json", {
        "case_id": cid, "formation": formation, "label": cfg["formations"][formation]["label"],
        "mesh": mesh, "mesh_id": mid, "domain_scale": scale, "U": u, "mach": u / a,
        "rho": cfg["air"]["density"], "nu": cfg["air"]["kinematic_viscosity"],
        "k_inlet": k, "omega_inlet": omega, "Re_reindeer_length": u * 2 * cfg["reindeer"]["a"] / cfg["air"]["kinematic_viscosity"],
        "end_iterations": end_iter, "patches": [b.name for b in bodies],
        "bodies": [b.as_dict() for b in bodies], "Aref_m2": cfg["forces"]["Aref_m2"],
        "planes": list(planes),
    })
    print(f"[{'UPD ' if update else 'NEW '}] case {cid}: U={u:g} m/s (Mach {u / a:.3f})  k={k:.4g}  omega={omega:.4g}")
    return cid


def job_list(cfg, args):
    """生成対象 (隊形, 流速, メッシュ水準, 領域倍率) の一覧。"""
    if args.test:
        return [(f, u, args.mesh or "coarse", 1.0) for f, u in cfg["run"]["test_cases"]]
    if args.domain_study:
        ds = cfg["domain_study"]
        return [(ds["formation"], ds["velocity_ms"], ds["mesh"], s) for s in [1.0] + ds["scales"]]
    if args.mesh_study:
        ms = cfg["mesh_study"]
        return [(f, ms["velocity_ms"], lv, 1.0) for f in ms["formations"] for lv in ms["levels"]]
    fms = args.formations or cfg["formations_to_run"]
    vels = args.velocities or cfg["flow"]["velocities_ms"]
    return [(f, u, args.mesh or "medium", args.domain_scale) for f in fms for u in vels]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mesh", choices=["coarse", "medium", "fine"])
    ap.add_argument("--formations", nargs="*")
    ap.add_argument("--velocities", nargs="*", type=float)
    ap.add_argument("--test", action="store_true", help="テスト計算用の3ケース（REF01/REF02/A, 30 m/s, coarse）")
    ap.add_argument("--mesh-study", action="store_true", help="メッシュ依存性確認ケース")
    ap.add_argument("--domain-study", action="store_true", help="領域依存性確認ケース")
    ap.add_argument("--domain-scale", type=float, default=1.0, help="計算領域の拡大倍率（領域依存性の個別ケース用）")
    ap.add_argument("--cores", type=int, help="並列数（既定: config.json の run.n_cores）")
    ap.add_argument("--update-dicts", action="store_true", help="既存ケースの辞書を再生成（結果は保持）")
    ap.add_argument("--dry-run", action="store_true", help="生成対象の表示のみ")
    args = ap.parse_args()

    cfg = load_config()
    n = args.cores or cfg["run"]["n_cores"]
    jobs = job_list(cfg, args)
    for f, *_ in jobs:
        if f not in cfg["formations"]:
            sys.exit(f"[ERROR] config.json に未定義の隊形: {f}")
    print(f"[INFO] 生成対象 {len(jobs)} ケース → {CASES_DIR}")
    for f, u, m, s in jobs:
        print(f"   - {case_id(f, m, u, s)}")
    if args.dry_run:
        return
    CASES_DIR.mkdir(parents=True, exist_ok=True)
    MESHES_DIR.mkdir(parents=True, exist_ok=True)
    made = []
    for f, u, m, s in jobs:
        mid = make_mesh_case(cfg, f, m, s, n, args.update_dicts)
        made.append(make_flow_case(cfg, f, m, u, s, mid, n, args.update_dicts))
    print(f"[DONE] {len(made)} ケース")


if __name__ == "__main__":
    main()
