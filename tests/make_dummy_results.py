#!/usr/bin/env python3
"""【テスト用】OpenFOAM v13 と同じ書式のダミー出力を作り、05/06 の動作確認を行う。

物理的に正しい結果ではありません。出力図には "DUMMY DATA" の透かしが入ります。
実プロジェクトとは別のコピーで実行してください（各ケースに DUMMY_DATA マーカーを置きます）。

    python3 tests/make_dummy_results.py              # 生成済みの全ケース
    python3 tests/make_dummy_results.py --mesh medium
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
from common import CASES_DIR, MESHES_DIR, load_config, read_json, write_json  # noqa: E402

rng = np.random.default_rng(0)


def wake_deficit(bodies, x, y, z):
    """各物体の後流を簡易ガウス分布で重ね合わせた速度欠損（0〜1）。"""
    d = np.zeros_like(x, dtype=float)
    for b in bodies:
        xr = b["xc"] + b["lx"] / 2
        s = np.clip(x - xr, 0, None)
        sig_y = b["ly"] / 2 * (1 + 0.12 * s)
        sig_z = b["lz"] / 2 * (1 + 0.12 * s)
        amp = (0.55 if b["kind"] == "sleigh" else 0.4) / (1 + 0.08 * s)
        g = amp * np.exp(-((y - b["yc"]) ** 2) / (2 * sig_y ** 2) - ((z - b["zc"]) ** 2) / (2 * sig_z ** 2))
        g *= 1 / (1 + np.exp(-(x - xr + 0.5) * 4))
        d = 1 - (1 - d) * (1 - g)
    return d


def synthetic_field(bodies, U, x, y, z):
    deficit = wake_deficit(bodies, x, y, z)
    ux = U * (1 - deficit)
    uy = np.zeros_like(ux)
    uz = np.zeros_like(ux)
    cp = np.zeros_like(ux)
    for b in bodies:
        dx = (x - b["xc"]) / (b["lx"] / 2)
        dy = (y - b["yc"]) / (b["ly"] / 2)
        dz = (z - b["zc"]) / (b["lz"] / 2)
        r2 = dx ** 2 + dy ** 2 + dz ** 2
        bump = np.exp(-np.clip(r2 - 1, 0, None) * 1.5)
        ux += U * 0.15 * bump * np.where(np.abs(dx) < 0.8, 1, -1.5)
        cp += np.where(dx < -0.6, 0.9, -0.3) * bump
        # 後流の縦渦（交差断面アニメ用の見た目）
        xr = b["xc"] + b["lx"] / 2
        s = np.clip(x - xr, 0, None)
        for sgn in (-1, 1):
            yy = y - (b["yc"] + sgn * b["ly"] / 2.5)
            zz = z - b["zc"]
            rr = yy ** 2 + zz ** 2 + 0.02
            core = (b["ly"] / 3) * (1 + 0.08 * s)
            gam = 0.08 * U * (s > 0) / (1 + 0.05 * s)
            uy += -sgn * gam * zz / rr * (1 - np.exp(-rr / core ** 2))
            uz += sgn * gam * yy / rr * (1 - np.exp(-rr / core ** 2))
    p = 0.5 * U ** 2 * (cp - 0.3 * deficit)
    return p, ux, uy, uz


def plane_points(normal, off, lim, n, bodies):
    (a0, a1), (b0, b1) = lim
    u = rng.uniform(a0, a1, n)
    v = rng.uniform(b0, b1, n)
    # 物体近傍を密に（非構造メッシュの面中心を模擬）
    extra = []
    for b in bodies:
        c = {"x": b["xc"], "y": b["yc"], "z": b["zc"]}
        ax = {"z": ("x", "y"), "y": ("x", "z"), "x": ("y", "z")}[normal]
        extra.append(np.column_stack([rng.normal(c[ax[0]], 1.2, n // 20), rng.normal(c[ax[1]], 0.8, n // 20)]))
    uv = np.vstack([np.column_stack([u, v])] + extra)
    if normal == "z":
        return uv[:, 0], uv[:, 1], np.full(len(uv), off)
    if normal == "y":
        return uv[:, 0], np.full(len(uv), off), uv[:, 1]
    return np.full(len(uv), off), uv[:, 0], uv[:, 1]


def write_xy(path, x, y, z, p, ux, uy, uz, k=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = [x, y, z, p, ux, uy, uz] + ([k] if k is not None else [])
    hdr = "face_x face_y face_z p U_x U_y U_z" + (" k" if k is not None else "")
    if k is not None:                       # 渦度のダミー（勾配から簡易計算）
        wz = np.gradient(uy) - np.gradient(ux)
        cols += [np.zeros_like(x), np.zeros_like(x), np.clip(wz, -30, 30)]
        hdr += " vorticity_x vorticity_y vorticity_z"
    np.savetxt(path, np.column_stack(cols), fmt="%.6g", header=hdr, comments="#   ")


def write_forces(path, iters, Fp, Fv):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        f.write("# Forces\n# CofR          : (0 0 0)\n# Time          forces(pressure viscous)\tmoments(pressure viscous)\n")
        for i, it in enumerate(iters):
            a, b = Fp[i], Fv[i]
            f.write(f"{it:g}\t(({a[0]:.6e} {a[1]:.6e} {a[2]:.6e}) ({b[0]:.6e} {b[1]:.6e} {b[2]:.6e})) "
                    f"((0 0 0) (0 0 0))\n")


def make_case(cfg, cdir: Path):
    info = read_json(cdir / "case_info.json")
    bodies, U, n_it = info["bodies"], info["U"], info["end_iterations"]
    q = 0.5 * cfg["air"]["density"] * U ** 2
    mesh_fac = {"coarse": 1.06, "medium": 1.01, "fine": 1.0}[info["mesh"]]
    iters = np.arange(1, n_it + 1)
    pp = cdir / "postProcessing"
    Ftot_p, Ftot_v = np.zeros((n_it, 3)), np.zeros((n_it, 3))
    for b in bodies:
        shield = 1 - wake_deficit([o for o in bodies if o["xc"] < b["xc"] - 0.5],
                                  np.array([b["xc"]]), np.array([b["yc"]]), np.array([b["zc"]]))[0]
        cda = (0.06 if b["kind"] == "reindeer" else 1.6) * shield ** 2 * (30 / U) ** 0.1
        D = q * cda * mesh_fac
        trans = 1 + 0.6 * np.exp(-iters / (n_it / 8)) * np.cos(iters / 25)
        noise = 1 + 0.002 * rng.standard_normal(n_it)
        Fp = np.column_stack([0.8 * D * trans * noise, 0.01 * D * noise, 0.05 * D * trans])
        Fv = np.column_stack([0.2 * D * trans * noise, np.zeros(n_it), np.zeros(n_it)])
        write_forces(pp / f"forces_{b['name']}" / "0" / "forces.dat", iters, Fp, Fv)
        Ftot_p += Fp
        Ftot_v += Fv
    write_forces(pp / "forces_total" / "0" / "forces.dat", iters, Ftot_p, Ftot_v)
    res = pp / "residuals" / "0" / "residuals.dat"
    res.parent.mkdir(parents=True, exist_ok=True)
    with open(res, "w") as f:
        f.write("# Residuals\n# Time\tp\tUx\tUy\tUz\tk\tomega\n")
        for it in iters:
            base = 1e-1 * np.exp(-it / (n_it / 6)) + 2e-6
            f.write(f"{it}\t{base:.4e}\t{base * 0.3:.4e}\t{base * 0.4:.4e}\t{base * 0.4:.4e}\t{base * 0.05:.4e}\t{base * 0.02:.4e}\n")
    lg = cdir / "logs" / "log.foamRun"
    lg.parent.mkdir(parents=True, exist_ok=True)
    lg.write_text("".join(f"Time = {it}s\ntime step continuity errors : sum local = {2e-6 * np.exp(-it / 300) + 1e-8:.3e}, "
                          f"global = 1e-12, cumulative = 1e-10\n" for it in iters[-50:]))
    write_json(cdir / "logs" / "timing.json", {"elapsed_s": 1234.5, "sessions": 1})
    mr = MESHES_DIR / info["mesh_id"] / "mesh_report.json"
    if not mr.exists():
        write_json(mr, {"cells": {"coarse": 380000, "medium": 1100000, "fine": 2900000}[info["mesh"]], "dummy": True})
    yp = pp / "yPlus" / "0" / "yPlus.dat"
    yp.parent.mkdir(parents=True, exist_ok=True)
    with open(yp, "w") as f:
        f.write("# y+ ()\n# Time\tpatch\tmin\tmax\taverage\n")
        for b in bodies:
            f.write(f"{n_it}\t{b['name']}\t{5 * U / 30:.3g}\t{400 * U / 30:.3g}\t{120 * U / 30:.3g}\n")
    import flowfield as FF
    for z in cfg["sampling"]["planes_z"]:
        x, y, zz = plane_points("z", z, FF.VIEW["z"]["lim"], 60000, bodies)
        p, ux, uy, uz = synthetic_field(bodies, U, x, y, zz)
        write_xy(pp / "planes" / f"{n_it}" / f"z{z:+.2f}".replace(".", "p").replace("+", "") + ".xy" if False else
                 pp / "planes" / f"{n_it}" / (f"z{z:+.2f}".replace(".", "p").replace("+", "") + ".xy"),
                 x, y, zz, p, ux, uy, uz, np.full_like(x, 0.1))
    for yv in cfg["sampling"]["planes_y"]:
        x, y, zz = plane_points("y", yv, FF.VIEW["y"]["lim"], 40000, bodies)
        p, ux, uy, uz = synthetic_field(bodies, U, x, y, zz)
        write_xy(pp / "planes" / f"{n_it}" / (f"y{yv:+.2f}".replace(".", "p").replace("+", "") + ".xy"),
                 x, y, zz, p, ux, uy, uz, np.full_like(x, 0.1))
    fn = (cdir / "system" / "functions").read_text()
    if "wakeSweep" in fn:
        import re
        xs = [float(v) for v in re.findall(r"point\s+\(([-\d.]+) 0 0\);", fn)]
        for i, xv in enumerate(xs):
            x, y, zz = plane_points("x", xv, FF.VIEW["x"]["lim"], 9000, bodies)
            p, ux, uy, uz = synthetic_field(bodies, U, x, y, zz)
            write_xy(pp / "wakeSweep" / f"{n_it}" / f"x{i:03d}.xy", x, y, zz, p, ux, uy, uz)
    (cdir / "DUMMY_DATA").write_text("synthetic test data — not CFD results\n")
    write_json(cdir / ".cfd_done", {"dummy": True, "iterations": n_it})
    print(f"[DUMMY] {cdir.name}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mesh", default=None)
    args = ap.parse_args()
    cfg = load_config()
    for cdir in sorted(p for p in CASES_DIR.iterdir() if (p / "case_info.json").exists()):
        info = read_json(cdir / "case_info.json")
        if info and (args.mesh is None or info["mesh"] == args.mesh):
            make_case(cfg, cdir)


if __name__ == "__main__":
    main()
