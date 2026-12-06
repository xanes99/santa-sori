#!/usr/bin/env python3
"""07 CFD流れ場の可視化（仕様書19章）。

1) Matplotlib（常に実行）: 計算中に書き出した断面データ（raw 形式）から作図。ParaView 不要。
     上面 z=0 と側面 y=0, y=0.75 の  U/U∞（無次元流速）・圧力係数 Cp・後流の速度欠損 1-Ux/U∞・渦度
   全隊形で同一の表示範囲・縮尺・カラーバー範囲（config.json の graphs.*_range）。
2) ParaView（pvpython があれば実行）: lib/pv_render.py で断面・物体表面の圧力分布・流線を出力。
   pvpython が無い場合は各ケースの case.foam を ParaView で開く手動手順を README に記載。

出力: results/flow_images/<case_id>_*.png（pvpython 分は results/flow_images/paraview/）

使い方:
    python3 07_visualize_cfd.py                    # 計算完了の全ケース（既定は config の flow_image_velocity_ms のみ）
    python3 07_visualize_cfd.py --all-velocities
    python3 07_visualize_cfd.py --cases REF01_coarse_U030 --no-paraview
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from common import CASES_DIR, FLOW_DIR, load_config, read_json, Body  # noqa: E402
import flowfield as FF  # noqa: E402
import plotting as P  # noqa: E402
from plotting import jp  # noqa: E402

FIELDS = {
    # キー: (配列名, カラーマップ, 範囲キー or 固定範囲, ラベル)
    "U_ratio": ("umag", "turbo", "umag_range", jp("無次元流速 |U|/U∞", "|U|/U_inf")),
    "Cp": ("cp", "RdBu_r", "cp_range", jp("圧力係数 Cp = p/(½ρU∞²)", "Cp")),
    "wake_deficit": ("deficit", "magma_r", (0.0, 0.6), jp("後流の速度欠損 1 - Ux/U∞（大きいほど遅い）", "1 - Ux/U_inf")),
    "vorticity": ("vort_n", "coolwarm", "vorticity_range", jp("渦度（断面に垂直な成分）[1/s]", "Vorticity [1/s]")),
}


def bodies_of(info):
    return [Body(b["name"], b["kind"], b["xc"], b["yc"], b["zc"], b["lx"], b["ly"], b["lz"], b["mass"])
            for b in info["bodies"]]


def draw_section(ax, info, normal, off):
    """断面と交差する物体は塗りつぶし、交差しない物体は投影輪郭（白線）で描く。"""
    view = "top" if normal == "z" else "side"
    hit, other = [], []
    for b in bodies_of(info):
        c = {"y": b.yc, "z": b.zc}[normal]
        h = {"y": b.ly, "z": b.lz}[normal] / 2
        (hit if abs(off - c) < h else other).append(b)
    P.draw_bodies_2d(ax, hit, view=view)
    P.draw_bodies_2d(ax, other, view=view, facecolor="none", edgecolor="white", alpha=0.7, lw=0.8)


def mpl_images(cfg, cdir: Path, info, out: Path):
    U = info["U"]
    dummy = (cdir / "DUMMY_DATA").exists()
    g = cfg["graphs"]
    n = 0
    for pname in info.get("planes", []):
        normal, off = pname[0], float(pname[1:].replace("p", "."))
        grid = FF.grid_plane(cdir, "planes", pname, normal, off, info["bodies"], U)
        if grid is None:
            continue
        a1, a2 = FF.VIEW[normal]["axes"]
        ext = [grid["X"][0], grid["X"][-1], grid["Y"][0], grid["Y"][-1]]
        for key, (arr, cmap, rng, lab) in FIELDS.items():
            if key == "vorticity" and not (grid[arr] == grid[arr]).any():
                continue                   # 渦度データなし
            vmin, vmax = g[rng] if isinstance(rng, str) else rng
            fig, ax = P.hd_figure(cfg)
            im = ax.imshow(grid[arr], origin="lower", extent=ext, cmap=cmap, vmin=vmin, vmax=vmax,
                           interpolation="bilinear", aspect="equal")
            draw_section(ax, info, normal, off)
            cb = fig.colorbar(im, ax=ax, orientation="horizontal", fraction=0.05, pad=0.12)
            cb.set_label(lab, fontsize=12)
            ax.set_xlabel(f"{a1.upper()} [m]")
            ax.set_ylabel(f"{a2.upper()} [m]")
            P.flow_arrow(ax, ext[0] + 0.5, ext[3] - (ext[3] - ext[2]) * 0.08, 3.0)
            plane_j = jp(f"{'上面' if normal == 'z' else '側面'}断面 {normal}={off:g} m", f"plane {normal}={off:g} m")
            ax.set_title(f"{info['label']}   U∞ = {U:g} m/s（{U * 3.6:.0f} km/h）   {plane_j}", fontsize=15)
            fig.text(0.01, 0.01, jp("定常RANS k-ω SST（OpenFOAM v13）。全隊形で同一の表示範囲・カラーバー範囲",
                                    "Steady RANS k-omega SST, same range for all formations"),
                     fontsize=9, color="0.4")
            if dummy:
                fig.text(0.5, 0.5, "DUMMY DATA", fontsize=90, color="red", alpha=0.15, ha="center", va="center",
                         rotation=20)
            P.save_figure(fig, out / f"{info['case_id']}_{pname}_{key}", cfg)
            n += 1
    return n


def paraview_images(cfg, cdir: Path, info, out: Path, pvpython: str):
    """pvpython で断面・表面圧力・流線を出力（カメラは全隊形共通）。"""
    g = cfg["graphs"]
    opt = {
        "width": g["width_px"], "height": g["height_px"], "umag_range": g["umag_range"], "cp_range": g["cp_range"],
        "vorticity_range": g["vorticity_range"],
        "camera": {
            "top": {"position": [20, 0, 100], "focal": [20, 0, 0], "up": [0, 1, 0], "scale": 14},
            "side": {"position": [20, -100, 0], "focal": [20, 0, 0], "up": [0, 0, 1], "scale": 14},
            "iso": {"position": [-15, -30, 18], "focal": [12, 0, 0], "up": [0, 0, 1], "scale": 12},
        },
        "stream_seed": {"p1": [-3, -6, 0.05], "p2": [-3, 6, 0.05], "n": 120, "length": 80},
    }
    out.mkdir(parents=True, exist_ok=True)
    log = out / f"{info['case_id']}_pvpython.log"
    with open(log, "w") as fh:
        rc = subprocess.run([pvpython, str(Path(__file__).parent / "lib" / "pv_render.py"), str(cdir / "case.foam"),
                             str(out), str(info["U"]), info["case_id"], json.dumps(opt)],
                            stdout=fh, stderr=subprocess.STDOUT).returncode
    print(f"   pvpython: exit {rc}（ログ: {log}）")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", nargs="*")
    ap.add_argument("--all-velocities", action="store_true")
    ap.add_argument("--no-paraview", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    P.setup_japanese_font()
    FLOW_DIR.mkdir(parents=True, exist_ok=True)
    pv = None if args.no_paraview else shutil.which("pvpython")
    if pv:
        print(f"[INFO] pvpython を使用: {pv}")
    else:
        print("[INFO] pvpython が見つからないため Matplotlib のみで作図します。"
              "ParaView での手動表示は README の「ParaView での可視化」を参照（各ケースの case.foam を開く）。")
    u_img = cfg["graphs"]["flow_image_velocity_ms"]
    cases = sorted(p for p in CASES_DIR.iterdir() if (p / ".cfd_done").exists()) if CASES_DIR.exists() else []
    if args.cases:
        cases = [c for c in cases if c.name in args.cases]
    for cdir in cases:
        info = read_json(cdir / "case_info.json")
        if not args.all_velocities and not args.cases and abs(info["U"] - u_img) > 1e-6:
            continue
        n = mpl_images(cfg, cdir, info, FLOW_DIR)
        print(f"[OK] {cdir.name}: Matplotlib 画像 {n} 枚")
        if pv:
            paraview_images(cfg, cdir, info, FLOW_DIR / "paraview", pv)
    print(f"[DONE] → {FLOW_DIR}")


if __name__ == "__main__":
    main()
