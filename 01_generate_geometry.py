#!/usr/bin/env python3
"""01 形状生成: 回転楕円体トナカイ×8＋直方体ソリのSTLを隊形ごとに生成し、健全性チェック・座標CSV・確認画像を出力する。

使い方:
    python3 01_generate_geometry.py              # 全隊形
    python3 01_generate_geometry.py --formations A_traditional REF01
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from common import (GEOMETRY_DIR, GEOM_IMG_DIR, CSV_DIR, load_config, formation_bodies,  # noqa: E402
                    formation_extent, total_mass, write_json, Body)
import plotting  # noqa: E402


# --------------------------------------------------------------------------
# メッシュ生成
# --------------------------------------------------------------------------
def ellipsoid_mesh(a: float, b: float, c: float, n_axial: int, n_circ: int) -> trimesh.Trimesh:
    """X軸を長軸とする回転楕円体。極（先端・後端）は1点に集約し、縮退面を作らない。"""
    if n_axial < 4 or n_circ < 8:
        raise ValueError("分割数が小さすぎます (n_axial>=4, n_circ>=8)")
    th = np.linspace(0.0, math.pi, n_axial + 1)[1:-1]           # 極を除く軸方向角
    ph = np.linspace(0.0, 2 * math.pi, n_circ, endpoint=False)  # 周方向角
    T, P = np.meshgrid(th, ph, indexing="ij")
    x = -a * np.cos(T)                     # -a（先頭）→ +a（後端）
    y = b * np.sin(T) * np.cos(P)
    z = c * np.sin(T) * np.sin(P)
    ring = np.column_stack([x.ravel(), y.ravel(), z.ravel()])
    nose = np.array([[-a, 0.0, 0.0]])
    tail = np.array([[a, 0.0, 0.0]])
    verts = np.vstack([nose, ring, tail])
    i_nose, i_tail = 0, len(verts) - 1
    nr = len(th)

    def vid(i, j):
        return 1 + i * n_circ + (j % n_circ)

    faces = []
    for j in range(n_circ):
        faces.append([i_nose, vid(0, j + 1), vid(0, j)])
    for i in range(nr - 1):
        for j in range(n_circ):
            v00, v01 = vid(i, j), vid(i, j + 1)
            v10, v11 = vid(i + 1, j), vid(i + 1, j + 1)
            faces.append([v00, v01, v11])
            faces.append([v00, v11, v10])
    for j in range(n_circ):
        faces.append([i_tail, vid(nr - 1, j), vid(nr - 1, j + 1)])
    m = trimesh.Trimesh(vertices=verts, faces=np.array(faces), process=False)
    if m.volume < 0:          # 念のため外向きに統一
        m.invert()
    return m


def box_mesh(lx: float, ly: float, lz: float) -> trimesh.Trimesh:
    return trimesh.creation.box(extents=(lx, ly, lz))


def body_mesh(cfg: dict, body: Body) -> trimesh.Trimesh:
    if body.kind == "reindeer":
        r = cfg["reindeer"]
        m = ellipsoid_mesh(r["a"], r["b"], r["c"], r["stl_n_axial"], r["stl_n_circ"])
    else:
        m = box_mesh(body.lx, body.ly, body.lz)
    m.apply_translation([body.xc, body.yc, body.zc])
    return m


# --------------------------------------------------------------------------
# 健全性チェック
# --------------------------------------------------------------------------
def check_mesh(m: trimesh.Trimesh, body: Body, cfg: dict) -> dict:
    res = {"name": body.name}
    res["n_faces"] = int(len(m.faces))
    res["watertight"] = bool(m.is_watertight)
    res["winding_consistent"] = bool(m.is_winding_consistent)
    res["outward_normals"] = bool(m.volume > 0)
    areas = m.area_faces
    res["degenerate_faces"] = int(np.sum(areas < 1e-12))
    f_sorted = np.sort(m.faces, axis=1)
    res["duplicate_faces"] = int(len(f_sorted) - len(np.unique(f_sorted, axis=0)))
    # 凸形状なら自己交差は起こり得ない（楕円体・直方体はともに凸）
    res["convex_no_self_intersection"] = bool(m.is_convex)
    res["euler_number"] = int(m.euler_number)   # 球と同相なら 2（穴なし）
    ext = m.bounds[1] - m.bounds[0]
    res["extent_x"], res["extent_y"], res["extent_z"] = [float(v) for v in ext]
    target = np.array([body.lx, body.ly, body.lz])
    res["extent_ok"] = bool(np.allclose(ext, target, rtol=0, atol=1e-6))
    centre = (m.bounds[0] + m.bounds[1]) / 2
    res["centre_ok"] = bool(np.allclose(centre, [body.xc, body.yc, body.zc], atol=1e-6))
    if body.kind == "reindeer":
        r = cfg["reindeer"]
        v_exact = 4 / 3 * math.pi * r["a"] * r["b"] * r["c"]
    else:
        v_exact = body.lx * body.ly * body.lz
    res["volume"] = float(m.volume)
    res["volume_rel_err"] = float(abs(m.volume - v_exact) / v_exact)
    res["ok"] = all([res["watertight"], res["winding_consistent"], res["outward_normals"],
                     res["degenerate_faces"] == 0, res["duplicate_faces"] == 0,
                     res["convex_no_self_intersection"], res["euler_number"] == 2,
                     res["extent_ok"], res["centre_ok"], res["volume_rel_err"] < 0.02])
    return res


def check_overlaps(bodies: list[Body]) -> tuple[bool, float, str]:
    """全物体ペアのAABB（外接直方体）が離れていることを確認。凸体なのでAABB非重複なら形状も非重複。"""
    min_gap, worst = math.inf, ""
    for i in range(len(bodies)):
        for j in range(i + 1, len(bodies)):
            (a0, a1), (b0, b1) = bodies[i].bbox, bodies[j].bbox
            gaps = [max(b0[k] - a1[k], a0[k] - b1[k]) for k in range(3)]
            g = max(gaps)       # どれか1軸でも離れていれば非重複
            if g < min_gap:
                min_gap, worst = g, f"{bodies[i].name}-{bodies[j].name}"
    if len(bodies) < 2:
        return True, math.inf, ""
    return min_gap > 0, min_gap, worst


def check_domain(cfg: dict, bodies: list[Body]) -> list[str]:
    d = cfg["domain"]
    lo, hi = formation_extent(bodies)
    msgs = []
    if lo[0] - d["x"][0] < d["min_upstream_clearance"]:
        msgs.append(f"上流側の余白不足: {lo[0] - d['x'][0]:.1f} m")
    if d["x"][1] - hi[0] < d["min_downstream_clearance"]:
        msgs.append(f"下流側の余白不足: {d['x'][1] - hi[0]:.1f} m")
    for k, ax in ((1, "y"), (2, "z")):
        if min(lo[k] - d[ax][0], d[ax][1] - hi[k]) < d["min_lateral_clearance"]:
            msgs.append(f"{ax}方向の余白不足")
    return msgs


# --------------------------------------------------------------------------
# STL書き出し
#   個体別STL: バイナリ（単位 m）。OpenFOAMのパッチ名は snappyHexMeshDict の geometry 名で決まる。
#   確認用の結合STL: ASCII のマルチsolid（solid名＝パッチ名）。ParaView等で個体を区別できる。
# --------------------------------------------------------------------------
def write_binary_stl(path: Path, name: str, m: trimesh.Trimesh):
    data = trimesh.exchange.stl.export_stl(m)
    header = f"{name} (unit: m)".encode("ascii")[:80].ljust(80, b" ")
    path.write_bytes(header + data[80:])


def write_ascii_stl(path: Path, solids: list[tuple[str, trimesh.Trimesh]]):
    with open(path, "w", encoding="ascii") as f:
        for name, m in solids:
            f.write(f"solid {name}\n")
            v, n = m.vertices, m.face_normals
            for fi, tri in enumerate(m.faces):
                nx, ny, nz = n[fi]
                f.write(f"  facet normal {nx:.6e} {ny:.6e} {nz:.6e}\n    outer loop\n")
                for vi in tri:
                    x, y, z = v[vi]
                    f.write(f"      vertex {x:.9e} {y:.9e} {z:.9e}\n")
                f.write("    endloop\n  endfacet\n")
            f.write(f"endsolid {name}\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--formations", nargs="*", help="対象隊形（省略時は全隊形）")
    args = ap.parse_args()

    cfg = load_config()
    formations = args.formations or list(cfg["formations_to_run"])
    for f in formations:
        if f not in cfg["formations"]:
            sys.exit(f"[ERROR] config.json に未定義の隊形: {f}")
    GEOMETRY_DIR.mkdir(exist_ok=True)
    GEOM_IMG_DIR.mkdir(parents=True, exist_ok=True)
    CSV_DIR.mkdir(parents=True, exist_ok=True)

    rows, checks, all_ok = [], [], True
    for fm in formations:
        bodies = formation_bodies(cfg, fm)
        out = GEOMETRY_DIR / fm
        out.mkdir(parents=True, exist_ok=True)
        solids = []
        for b in bodies:
            m = body_mesh(cfg, b)
            c = check_mesh(m, b, cfg)
            c["formation"] = fm
            checks.append(c)
            if not c["ok"]:
                all_ok = False
                print(f"[NG] {fm}/{b.name}: {c}")
            write_binary_stl(out / f"{b.name}.stl", b.name, m)
            solids.append((b.name, m))
            rows.append({"formation": fm, **b.as_dict()})
        # 確認用の結合STL（バイナリ・単一solid）
        write_binary_stl(out / f"{fm}_combined.stl", f"{fm}_combined",
                         trimesh.util.concatenate([m for _, m in solids]))

        ok_ov, gap, pair = check_overlaps(bodies)
        dom_msgs = check_domain(cfg, bodies)
        if not ok_ov:
            all_ok = False
            print(f"[NG] {fm}: 形状が重複しています ({pair}, gap={gap:.3f} m)")
        for msg in dom_msgs:
            print(f"[WARN] {fm}: {msg}")
        lo, hi = formation_extent(bodies)
        print(f"[OK] {fm:22s} bodies={len(bodies)}  X[{lo[0]:6.2f},{hi[0]:6.2f}] "
              f"Y[{lo[1]:6.2f},{hi[1]:6.2f}]  min gap={gap if gap != math.inf else float('nan'):.2f} m ({pair})")

    df = pd.DataFrame(rows)
    # 座標一覧（全隊形・全物体の中心と外接直方体）と STL 健全性チェック結果
    df.to_csv(GEOMETRY_DIR / "coordinates_all.csv", index=False, float_format="%.6f")
    df.to_csv(CSV_DIR / "geometry_coordinates.csv", index=False, float_format="%.6f")
    pd.DataFrame(checks).to_csv(GEOMETRY_DIR / "stl_check.csv", index=False)
    write_json(GEOMETRY_DIR / "mass_parameters.json", {
        "reindeer_mass_kg": cfg["reindeer"]["mass_kg"], "reindeer_count": cfg["reindeer"]["count"],
        "sleigh_mass_kg": cfg["sleigh"]["mass_kg"], "total_mass_kg": total_mass(cfg),
        "note": "次フェーズ（加速計算）用。固定物体CFDでは使用しない。"})

    # 確認画像
    print("[INFO] 確認画像を作成中 ...")
    for fm in formations:
        plotting.plot_formation_views(cfg, fm, formation_bodies(cfg, fm), GEOM_IMG_DIR)
    plotting.plot_all_formations(cfg, [f for f in formations], GEOM_IMG_DIR / "all_formations_top.png")

    print(f"[INFO] 総質量 M = {total_mass(cfg):.0f} kg")
    if not all_ok:
        sys.exit("[ERROR] 形状チェックでNGがあります。geometry/stl_check.csv を確認してください。")
    print(f"[DONE] 形状生成完了 → STL: {GEOMETRY_DIR} / 画像: {GEOM_IMG_DIR}")


if __name__ == "__main__":
    main()
