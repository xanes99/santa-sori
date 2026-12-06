"""断面データを規則格子に補間し（キャッシュ付き）、物体内部をマスクする。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy.interpolate import griddata

from foam_io import read_raw_surface, latest_surface_dir

# 全隊形で共通の表示範囲（同一縮尺で比較するため）
VIEW = {
    "z": {"axes": ("x", "y"), "lim": ((-6.0, 46.0), (-9.0, 9.0)), "h": 0.05},
    "y": {"axes": ("x", "z"), "lim": ((-6.0, 46.0), (-4.0, 4.0)), "h": 0.05},
    "x": {"axes": ("y", "z"), "lim": ((-8.0, 8.0), (-4.0, 4.0)), "h": 0.04},
}


def body_mask(bodies: list[dict], normal: str, offset: float, G1, G2):
    """断面と物体の交差部分を True とするマスク。bodies は case_info.json の bodies。"""
    m = np.zeros_like(G1, dtype=bool)
    for b in bodies:
        c = {"x": b["xc"], "y": b["yc"], "z": b["zc"]}
        h = {"x": b["lx"] / 2, "y": b["ly"] / 2, "z": b["lz"] / 2}
        a1, a2 = VIEW[normal]["axes"]
        if b["kind"] == "reindeer":
            s = 1 - ((offset - c[normal]) / h[normal]) ** 2
            if s <= 0:
                continue
            m |= ((G1 - c[a1]) / h[a1]) ** 2 + ((G2 - c[a2]) / h[a2]) ** 2 <= s
        else:
            if abs(offset - c[normal]) > h[normal]:
                continue
            m |= (np.abs(G1 - c[a1]) <= h[a1]) & (np.abs(G2 - c[a2]) <= h[a2])
    return m


def grid_plane(case: Path, fo: str, surface: str, normal: str, offset: float, bodies, U: float,
               lim=None, h=None, cache=True):
    """戻り値 dict: X, Y（格子軸）, umag(=|U|/U∞), ux, cp, u1, u2（面内速度/U∞）, vort_n（法線方向渦度 1/s）,
    deficit（=1-Ux/U∞, 後流の速度欠損）, mask（物体内部）"""
    d = latest_surface_dir(case, fo)
    if d is None or not (d / f"{surface}.xy").exists():
        return None
    src = d / f"{surface}.xy"
    lim = lim or VIEW[normal]["lim"]
    h = h or VIEW[normal]["h"]
    cache_f = case / "postProcessing" / "_grid_cache" / f"{fo}_{surface}_{h:g}_v2.npz"
    if cache and cache_f.exists() and cache_f.stat().st_mtime > src.stat().st_mtime:
        z = np.load(cache_f)
        return {k: z[k] for k in z.files}
    df = read_raw_surface(src)
    a1, a2 = VIEW[normal]["axes"]
    (l1, u1), (l2, u2) = lim
    sel = (df[a1] > l1 - 1) & (df[a1] < u1 + 1) & (df[a2] > l2 - 1) & (df[a2] < u2 + 1)
    df = df[sel]
    g1 = np.arange(l1, u1 + 1e-9, h)
    g2 = np.arange(l2, u2 + 1e-9, h)
    G1, G2 = np.meshgrid(g1, g2)
    pts = df[[a1, a2]].to_numpy()

    def interp(col):
        return griddata(pts, df[col].to_numpy(), (G1, G2), method="linear")

    Ux, Uy, Uz = interp("U_x"), interp("U_y"), interp("U_z")
    comp = {"x": Ux, "y": Uy, "z": Uz}
    out = {
        "X": g1, "Y": g2,
        "umag": np.sqrt(Ux ** 2 + Uy ** 2 + Uz ** 2) / U,
        "ux": Ux / U,
        "cp": interp("p") / (0.5 * U ** 2),        # p は動圧形式（p/rho）
        "u1": comp[a1] / U, "u2": comp[a2] / U,
        "mask": body_mask(bodies, normal, offset, G1, G2),
    }
    # 渦度（断面に垂直な成分）と後流の速度欠損 1 - Ux/U∞
    if f"vorticity_{normal}" in df.columns:
        out["vort_n"] = interp(f"vorticity_{normal}")
    else:
        out["vort_n"] = np.full_like(G1, np.nan)
    out["deficit"] = 1.0 - out["ux"]
    for k in ("umag", "ux", "cp", "u1", "u2", "vort_n", "deficit"):
        out[k] = np.where(out["mask"], np.nan, out[k])
    if cache:
        cache_f.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(cache_f, **out)
    return out
