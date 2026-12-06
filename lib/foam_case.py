"""templates/incompressible/ のテンプレートから OpenFOAM v13 ケースを組み立てる。

テンプレート中の @@名前@@ を置換する。物体数に応じて変わる部分（geometry、refinementSurfaces、
forces など）はこのモジュールで文字列を作って差し込む。
"""
from __future__ import annotations

import re
from pathlib import Path

from common import TEMPLATES_DIR

TPL = TEMPLATES_DIR / "incompressible"


def vec(v) -> str:
    return "(" + " ".join(f"{x:.6g}" for x in v) + ")"


def render(rel: str, values: dict, src_root: Path = TPL) -> str:
    """テンプレートを読み、@@KEY@@ を values[KEY] で置換。未置換が残ればエラー。"""
    txt = (src_root / rel).read_text(encoding="utf-8")
    for k, v in values.items():
        txt = txt.replace(f"@@{k}@@", str(v))
    left = re.findall(r"@@(\w+)@@", txt)
    if left:
        raise KeyError(f"{rel}: 未置換のプレースホルダ {sorted(set(left))}")
    return txt


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------
# メッシュ関係
# --------------------------------------------------------------------------
def block_mesh(domain, base_cell, offset=(0.0, 0.0, 0.0)):
    """背景メッシュ。offset だけ全体をずらし、セル境界が形状の頂点・面と一致しないようにする。"""
    n = [max(1, round((b - a) / base_cell)) for a, b in domain]
    (x0, x1), (y0, y1), (z0, z1) = [(a + o, b + o) for (a, b), o in zip(domain, offset)]
    return render("system/blockMeshDict", {"X0": f"{x0:g}", "X1": f"{x1:g}", "Y0": f"{y0:g}", "Y1": f"{y1:g}",
                                           "Z0": f"{z0:g}", "Z1": f"{z1:g}", "NX": n[0], "NY": n[1], "NZ": n[2]})


def write_seed_axis(path: Path, body, fraction: float = 0.8, n: int = 8):
    """トナカイの長軸上（物体内部）に補助特徴線を OBJ 形式で書く。"""
    xs = [body.xc - fraction * body.lx / 2 + i * fraction * body.lx / n for i in range(n + 1)]
    lines = [f"v {x:.6f} {body.yc:.6f} {body.zc:.6f}" for x in xs]
    lines += [f"l {i + 1} {i + 2}" for i in range(n)]
    write(path, "# seed axis for snappyHexMesh feature refinement\n" + "\n".join(lines) + "\n")


def surface_features(names):
    return render("system/surfaceFeaturesDict", {"SURFACES": " ".join(f'"{n}.stl"' for n in names)})


def snappy(bodies, lv: dict, boxes: dict, layers: dict, inside_point):
    geo, feats, surfs, regions = [], [], [], []
    for b in bodies:
        geo.append(f'    {b.name}\n    {{\n        type triSurface;\n        file "{b.name}.stl";\n    }}')
        if b.kind == "sleigh":
            feats.append(f'        {{ file "{b.name}.eMesh"; level {lv["feature_level"]}; }}')
        else:   # 長軸上の補助特徴線（write_seed_axis で作成）
            feats.append(f'        {{ file "{b.name}_axis.obj"; level {lv.get("seed_level", 3)}; }}')
        lvl = lv["surface_reindeer"] if b.kind == "reindeer" else lv["surface_sleigh"]
        grp = "reindeers" if b.kind == "reindeer" else "sleighGroup"
        surfs.append(f"        {b.name}\n        {{\n            level ({lvl[0]} {lvl[1]});\n"
                     f"            patchInfo {{ type wall; inGroups (bodies {grp}); }}\n        }}")
        regions.append(f"        {b.name}\n        {{\n            mode    distance;\n"
                       f"            levels  (({lv['near_body_distance']:g} {lv['near_body_level']}));\n        }}")
    for name, (lo, hi) in boxes.items():
        geo.append(f"    {name}\n    {{\n        type box;\n        min {vec(lo)};\n        max {vec(hi)};\n    }}")
    regions.append(f"        formationBox\n        {{\n            mode    inside;\n            level   {lv['formation_box_level']};\n        }}")
    regions.append(f"        wakeBox\n        {{\n            mode    inside;\n            level   {lv['wake_box_level']};\n        }}")
    return render("system/snappyHexMeshDict", {
        "ADD_LAYERS": "true" if lv.get("add_layers", True) else "false",
        "GEOMETRY": "\n".join(geo), "MAX_GLOBAL_CELLS": lv["max_global_cells"],
        "N_BETWEEN": lv["n_cells_between_levels"], "FEATURES": "\n".join(feats),
        "REFINEMENT_SURFACES": "\n".join(surfs), "REFINEMENT_REGIONS": "\n".join(regions),
        "INSIDE_POINT": vec(inside_point), "N_LAYERS": lv.get("n_layers", 3),
        "FIRST_LAYER": f"{layers['first_layer_thickness_rel']:g}",
        "EXPANSION": f"{layers['expansion_ratio']:g}", "MIN_THICKNESS": f"{layers['min_thickness_rel']:g}"})


def mesh_quality():
    return render("system/meshQualityDict", {})


def decompose(n: int):
    return render("system/decomposeParDict", {"N_CORES": n})


# --------------------------------------------------------------------------
# 計算ケース
# --------------------------------------------------------------------------
def control(end_iter: int, write_interval: int, purge: int):
    return render("system/controlDict", {"END_ITER": end_iter, "WRITE_INTERVAL": write_interval, "PURGE": purge})


def fv_schemes():
    return render("system/fvSchemes", {})


def fv_solution():
    return render("system/fvSolution", {})


def physical_properties(nu: float):
    return render("constant/physicalProperties", {"NU": f"{nu:.6g}"})


def momentum_transport():
    return render("constant/momentumTransport", {})


def _farfield(field: str, bc: str, value: str) -> str:
    """側面・上下面（farfield グループ）の遠方境界条件。"""
    if bc == "slip":
        return "    farfield\n    {\n        type            slip;\n    }"
    typ = {"U": "freestreamVelocity", "P": "freestreamPressure"}.get(field, "freestream")
    return f"    farfield\n    {{\n        type            {typ};\n        freestreamValue {value};\n    }}"


def zero_fields(u: float, k: float, omega: float, farfield_bc: str) -> dict:
    U = f"uniform ({u:g} 0 0)"
    vals = {"U": f"{u:g}", "K": f"{k:.6g}", "OMEGA": f"{omega:.6g}",
            "FARFIELD_U": _farfield("U", farfield_bc, U),
            "FARFIELD_P": _farfield("P", farfield_bc, "uniform 0"),
            "FARFIELD_K": _farfield("K", farfield_bc, f"uniform {k:.6g}"),
            "FARFIELD_OMEGA": _farfield("OMEGA", farfield_bc, f"uniform {omega:.6g}")}
    out = {}
    for f in ("U", "p", "k", "omega", "nut"):
        txt = (TPL / "0" / f).read_text(encoding="utf-8")
        for key, v in vals.items():
            txt = txt.replace(f"@@{key}@@", v)
        if re.search(r"@@\w+@@", txt):
            raise KeyError(f"0/{f}: 未置換のプレースホルダ")
        out[f] = txt
    return out


def functions(bodies, cfg: dict, u: float, end_iter: int, planes: dict, sweep_x: list[float]) -> str:
    rho = cfg["air"]["density"]
    fc = cfg["forces"]
    names = [b.name for b in bodies]
    forces = []
    for n in names:
        forces.append(f"""forces_{n}
{{
    type            forces;
    libs            ("libforces.so");
    writeControl    timeStep;
    writeInterval   1;
    log             no;
    patches         ({n});
    rho             rhoInf;     // 非圧縮: p は動圧形式（p/rho）なので rhoInf を掛けて N に換算
    rhoInf          {rho:g};
    CofR            {vec(fc['CofR'])};
}}
""")
    total = f"""forces_total
{{
    type            forces;
    libs            ("libforces.so");
    writeControl    timeStep;
    writeInterval   1;
    log             yes;
    patches         ({' '.join(names)});
    rho             rhoInf;
    rhoInf          {rho:g};
    CofR            {vec(fc['CofR'])};
}}

// Cd = D / (0.5 rho U^2 Aref)、Aref = {fc['Aref_m2']:g} m^2（全隊形共通の基準面積）
forceCoeffs_total
{{
    type            forceCoeffs;
    libs            ("libforces.so");
    writeControl    timeStep;
    writeInterval   1;
    log             no;
    patches         ({' '.join(names)});
    rho             rhoInf;
    rhoInf          {rho:g};
    liftDir         (0 0 1);
    dragDir         (1 0 0);
    CofR            {vec(fc['CofR'])};
    pitchAxis       (0 1 0);
    magUInf         {u:g};
    lRef            {fc['lRef_m']:g};
    Aref            {fc['Aref_m2']:g};
}}
"""
    surf = []
    for name, (pt, nrm) in planes.items():
        surf.append(f"        {name}\n        {{\n            type            cutPlane;\n"
                    f"            planeType       pointAndNormal;\n            point           {vec(pt)};\n"
                    f"            normal          {vec(nrm)};\n            interpolate     false;\n        }}")
    plane_txt = f"""// 渦度（断面画像用）。断面サンプリングより先に計算する
vorticity
{{
    type            vorticity;
    libs            ("libfieldFunctionObjects.so");
    executeControl  writeTime;
    writeControl    writeTime;
}}

planes
{{
    type            surfaces;
    libs            ("libsampling.so");
    writeControl    writeTime;
    surfaceFormat   raw;
    fields          (p U k vorticity);
    interpolationScheme cell;
    surfaces
    {{
{chr(10).join(surf)}
    }}
}}

"""
    sweep = "// （このケースでは無効）"
    if sweep_x:
        sw = []
        for i, x in enumerate(sweep_x):
            sw.append(f"        x{i:03d}\n        {{\n            type            cutPlane;\n"
                      f"            planeType       pointAndNormal;\n            point           ({x:.4f} 0 0);\n"
                      f"            normal          (1 0 0);\n            interpolate     false;\n        }}")
        sweep = f"""wakeSweep
{{
    type            surfaces;
    libs            ("libsampling.so");
    writeControl    timeStep;
    writeInterval   {end_iter};    // 最終反復のみ書き出す
    surfaceFormat   raw;
    fields          (p U);
    interpolationScheme cell;
    surfaces
    {{
{chr(10).join(sw)}
    }}
}}
"""
    return render("system/functions", {"FORCES": "\n".join(forces), "FORCES_TOTAL": total,
                                       "PLANES": plane_txt, "WAKE_SWEEP": sweep})
