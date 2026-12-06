#!/usr/bin/env python3
"""05 結果集計: postProcessing から抗力・揚力を取得し、収束判定と CSV を作成する（仕様書15〜17章）。

出力（results/csv/）:
    summary_results.csv       ケースごとの集計（仕様書16章の列）
    individual_forces.csv     物体ごとの抗力・揚力（仕様書16章の列）
    acceleration_input.csv    次フェーズ（加速計算）用。速度0の行は data_type=physical_boundary_condition
    convergence_report.csv    収束判定の詳細（残差・連続の式・抗力の変動）
    drag_reduction.csv        抗力低減率 R（基準: 8×REF01＋REF02）と R_traditional（基準: Case A）
    mesh_dependency.csv       メッシュ依存性（coarse/medium/fine）※ results/mesh_validation にも保存
    domain_study.csv          領域依存性
    yplus_summary.csv         物体表面の y+
    convergence_histories/    抗力履歴（06 のグラフ用）

値はすべて最後の 500 反復（config.json の convergence.window_iterations）の平均。
未収束ケース（convergence_status != converged）は低減率・加速計算用データの「正常な結果」には含めない。

使い方:
    python3 05_collect_results.py
    python3 05_collect_results.py --mesh coarse
    python3 05_collect_results.py --include-unfinished    # 計算途中のケースも参考集計（status=running）
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from common import (CASES_DIR, MESHES_DIR, CSV_DIR, MESH_VAL_DIR, load_config, read_json,  # noqa: E402
                    speed_of_sound, total_mass)
from foam_io import read_forces, read_residuals, read_yplus  # noqa: E402
import convergence as CV  # noqa: E402

SUMMARY_COLS = ["case_id", "formation", "velocity_ms", "velocity_kmh", "mach", "air_density", "mesh_level",
                "cell_count", "drag_total_N", "drag_reindeer_total_N", "drag_sleigh_N", "drag_pressure_N",
                "drag_viscous_N", "lift_total_N", "CdA_m2", "drag_power_W", "drag_power_kW",
                "drag_reduction_pct", "convergence_status", "calculation_time_sec"]
INDIV_COLS = ["case_id", "formation", "velocity_ms", "object_name", "center_x", "center_y", "center_z",
              "drag_N", "lift_N", "pressure_drag_N", "viscous_drag_N"]


def collect_case(cfg, cdir: Path):
    """1ケース分の集計。forces が無ければ None。"""
    info = read_json(cdir / "case_info.json")
    w = cfg["convergence"]["window_iterations"]
    hist, rows = {}, []
    for name in info["patches"]:
        df = read_forces(cdir, f"forces_{name}")
        if df is None:
            return None
        hist[name] = df.set_index("iter")
    # 全物体で共通の反復だけを使う
    common_it = sorted(set.intersection(*[set(h.index) for h in hist.values()]))
    for name in hist:
        hist[name] = hist[name].loc[common_it]
    D_total = sum(h["Fx"] for h in hist.values())

    def wmean(s):              # 最後の w 反復の平均
        return float(s.iloc[-w:].mean())

    sums = dict(D=0.0, L=0.0, Dp=0.0, Dv=0.0, Dr=0.0, Ds=np.nan)
    for name, h in hist.items():
        b = next(x for x in info["bodies"] if x["name"] == name)
        d, l, dp, dv = wmean(h["Fx"]), wmean(h["Fz"]), wmean(h["Fpx"]), wmean(h["Fvx"])
        rows.append({"case_id": info["case_id"], "formation": info["formation"], "velocity_ms": info["U"],
                     "object_name": name, "center_x": b["xc"], "center_y": b["yc"], "center_z": b["zc"],
                     "drag_N": d, "lift_N": l, "pressure_drag_N": dp, "viscous_drag_N": dv})
        sums["D"] += d
        sums["L"] += l
        sums["Dp"] += dp
        sums["Dv"] += dv
        if name.startswith("reindeer"):
            sums["Dr"] += d
        else:
            sums["Ds"] = d

    res = read_residuals(cdir)
    cont = CV.continuity_error(cdir)
    conv = CV.judge(D_total, res, cont, cfg)
    status = conv["status"] if (cdir / ".cfd_done").exists() else "running"
    U, rho = info["U"], info["rho"]
    q = 0.5 * rho * U ** 2
    mesh_rep = read_json(MESHES_DIR / info["mesh_id"] / "mesh_report.json", {})
    timing = read_json(cdir / "logs" / "timing.json", {})
    summary = {
        "case_id": info["case_id"], "formation": info["formation"], "velocity_ms": U,
        "velocity_kmh": U * 3.6, "mach": U / speed_of_sound(cfg), "air_density": rho,
        "mesh_level": info["mesh"], "cell_count": mesh_rep.get("cells"),
        "drag_total_N": sums["D"], "drag_reindeer_total_N": sums["Dr"] if info["formation"] != "REF02" else 0.0,
        "drag_sleigh_N": sums["Ds"] if np.isfinite(sums["Ds"]) else 0.0,
        "drag_pressure_N": sums["Dp"], "drag_viscous_N": sums["Dv"], "lift_total_N": sums["L"],
        "CdA_m2": sums["D"] / q, "drag_power_W": sums["D"] * U, "drag_power_kW": sums["D"] * U / 1000,
        "drag_reduction_pct": np.nan, "convergence_status": status,
        "calculation_time_sec": timing.get("elapsed_s"),
        # 以下は CSV には出さない補助情報
        "_domain_scale": info.get("domain_scale", 1.0),
    }
    # forces_total（全物体一括）との照合
    tot = read_forces(cdir, "forces_total")
    conv["D_total_check_N"] = float(tot["Fx"].iloc[-w:].mean()) if tot is not None else None
    conv.update(case_id=info["case_id"], convergence_status=status)
    yp = read_yplus(cdir)
    yrows = []
    if yp is not None and "patch" in yp.columns:
        last = yp[yp["Time"] == yp["Time"].max()]
        for _, r in last.iterrows():
            yrows.append({"case_id": info["case_id"], "patch": r["patch"], "yplus_min": r.get("min"),
                          "yplus_max": r.get("max"), "yplus_average": r.get("average")})
    hist_df = pd.DataFrame({"iteration": common_it, **{f"drag_{n}_N": h["Fx"].to_numpy() for n, h in hist.items()},
                            "drag_total_N": D_total.to_numpy()})
    return summary, rows, conv, yrows, hist_df


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mesh", choices=["coarse", "medium", "fine"], help="この水準だけを集計")
    ap.add_argument("--include-unfinished", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    (CSV_DIR / "convergence_histories").mkdir(exist_ok=True)

    S, I, C, Y = [], [], [], []
    cases = sorted(p for p in CASES_DIR.iterdir() if (p / "case_info.json").exists()) if CASES_DIR.exists() else []
    for cdir in cases:
        info = read_json(cdir / "case_info.json")
        if args.mesh and info["mesh"] != args.mesh:
            continue
        if not (cdir / ".cfd_done").exists() and not args.include_unfinished:
            continue
        out = collect_case(cfg, cdir)
        if out is None:
            print(f"[WARN] {cdir.name}: forces 出力がありません")
            continue
        s, rows, conv, yrows, hist = out
        S.append(s)
        I += rows
        C.append(conv)
        Y += yrows
        hist.to_csv(CSV_DIR / "convergence_histories" / f"{cdir.name}.csv", index=False, float_format="%.6g")
        print(f"[{s['convergence_status']:>15s}] {cdir.name:32s} D_total={s['drag_total_N']:10.3f} N  "
              f"CdA={s['CdA_m2']:.4f} m²")
        if conv.get("reasons"):
            print(f"{'':18s}理由: {conv['reasons']}")
    if not S:
        sys.exit("[ERROR] 集計できるケースがありません（計算完了 .cfd_done のあるケースが対象）")

    summ = pd.DataFrame(S)
    ok = summ["convergence_status"] == "converged"
    # テスト用ダミーデータが混ざっている場合は印を付ける（図に透かしが入る）
    if any((CASES_DIR / c / "DUMMY_DATA").exists() for c in summ.case_id):
        (CSV_DIR / "DUMMY_DATA").write_text("dummy data included\n")

    # ---- 抗力低減率（17章）: 同一速度・同一メッシュ水準・収束済みどうしで比較 ----
    red = []
    base = summ[(summ["_domain_scale"] == 1.0) & ok]
    for (mesh, u), g in base.groupby(["mesh_level", "velocity_ms"]):
        r1 = g[g.formation == "REF01"]["drag_total_N"]
        r2 = g[g.formation == "REF02"]["drag_total_N"]
        ra = g[g.formation == "A_traditional"]["drag_total_N"]
        d_ref = 8 * r1.iloc[0] + r2.iloc[0] if len(r1) and len(r2) else np.nan
        d_trad = ra.iloc[0] if len(ra) else np.nan
        for _, r in g[~g.formation.str.startswith("REF")].iterrows():
            R = (1 - r.drag_total_N / d_ref) * 100 if np.isfinite(d_ref) else np.nan
            Rt = (1 - r.drag_total_N / d_trad) * 100 if np.isfinite(d_trad) else np.nan
            red.append({"case_id": r.case_id, "formation": r.formation, "velocity_ms": u, "mesh_level": mesh,
                        "drag_total_N": r.drag_total_N, "D_reference_N": d_ref, "R_pct": R,
                        "D_traditional_N": d_trad, "R_traditional_pct": Rt})
            summ.loc[summ.case_id == r.case_id, "drag_reduction_pct"] = R
    red = pd.DataFrame(red, columns=["case_id", "formation", "velocity_ms", "mesh_level", "drag_total_N",
                                     "D_reference_N", "R_pct", "D_traditional_N", "R_traditional_pct"])
    red.to_csv(CSV_DIR / "drag_reduction.csv", index=False, float_format="%.6g")

    summ[SUMMARY_COLS].to_csv(CSV_DIR / "summary_results.csv", index=False, float_format="%.6g")
    pd.DataFrame(I)[INDIV_COLS].to_csv(CSV_DIR / "individual_forces.csv", index=False, float_format="%.6g")
    pd.DataFrame(C).to_csv(CSV_DIR / "convergence_report.csv", index=False, float_format="%.6g")
    if Y:
        pd.DataFrame(Y).to_csv(CSV_DIR / "yplus_summary.csv", index=False, float_format="%.4g")

    # ---- 加速計算用（16章）: CFD 値は実際に計算した速度のみ。速度0は物理的境界条件として追加 ----
    acc = []
    use = summ[summ["_domain_scale"] == 1.0]
    for fm, g in use.groupby("formation"):
        for mesh, gm in g.groupby("mesh_level"):
            acc.append({"formation": fm, "mesh_level": mesh, "velocity_ms": 0.0, "drag_total_N": 0.0, "CdA_m2": np.nan,
                        "air_density": cfg["air"]["density"], "total_mass_kg": total_mass(cfg),
                        "convergence_status": "n/a", "data_type": "physical_boundary_condition"})
            for _, r in gm.sort_values("velocity_ms").iterrows():
                acc.append({"formation": fm, "mesh_level": mesh, "velocity_ms": r.velocity_ms,
                            "drag_total_N": r.drag_total_N, "CdA_m2": r.CdA_m2, "air_density": r.air_density,
                            "total_mass_kg": total_mass(cfg), "convergence_status": r.convergence_status,
                            "data_type": "CFD"})
    pd.DataFrame(acc)[["formation", "velocity_ms", "drag_total_N", "CdA_m2", "air_density", "total_mass_kg",
                       "convergence_status", "data_type", "mesh_level"]].to_csv(
        CSV_DIR / "acceleration_input.csv", index=False, float_format="%.6g")

    # ---- メッシュ依存性（20章）----
    ms = cfg["mesh_study"]
    md = summ[(summ["_domain_scale"] == 1.0) & summ.formation.isin(ms["formations"]) &
              (abs(summ.velocity_ms - ms["velocity_ms"]) < 1e-6)]
    if md.mesh_level.nunique() >= 2:
        order = {"coarse": 0, "medium": 1, "fine": 2}
        md = md.assign(_o=md.mesh_level.map(order)).sort_values(["formation", "_o"])
        rows = []
        for fm, g in md.groupby("formation"):
            fine = g[g.mesh_level == "fine"]["drag_total_N"]
            for _, r in g.iterrows():
                rows.append({"formation": fm, "mesh_level": r.mesh_level, "cell_count": r.cell_count,
                             "drag_total_N": r.drag_total_N, "CdA_m2": r.CdA_m2,
                             "rel_diff_vs_fine": r.drag_total_N / fine.iloc[0] - 1 if len(fine) else np.nan,
                             "convergence_status": r.convergence_status})
        mdf = pd.DataFrame(rows)
        mdf.to_csv(CSV_DIR / "mesh_dependency.csv", index=False, float_format="%.6g")
        MESH_VAL_DIR.mkdir(parents=True, exist_ok=True)
        mdf.to_csv(MESH_VAL_DIR / "mesh_dependency.csv", index=False, float_format="%.6g")
        print("[INFO] メッシュ依存性:\n" + mdf.to_string(index=False))

    # ---- 領域依存性 ----
    ds = cfg["domain_study"]
    dsel = summ[(summ.formation == ds["formation"]) & (summ.mesh_level == ds["mesh"]) &
                (abs(summ.velocity_ms - ds["velocity_ms"]) < 1e-6)]
    if (dsel["_domain_scale"] != 1.0).any() and (dsel["_domain_scale"] == 1.0).any():
        b = dsel[dsel["_domain_scale"] == 1.0]["drag_total_N"].iloc[0]
        d2 = dsel[["case_id", "_domain_scale", "drag_total_N", "lift_total_N", "convergence_status"]].rename(
            columns={"_domain_scale": "domain_scale"})
        d2["rel_diff_vs_base"] = d2["drag_total_N"] / b - 1
        d2.to_csv(CSV_DIR / "domain_study.csv", index=False, float_format="%.6g")
        print("[INFO] 領域依存性:\n" + d2.to_string(index=False))

    n_bad = int((~ok).sum())
    if n_bad:
        print(f"[WARN] 収束判定を満たさないケース {n_bad} 件: 低減率・比較の対象から除外しました（convergence_report.csv 参照）")
    print(f"[DONE] {len(summ)} ケースを集計 → {CSV_DIR}")


if __name__ == "__main__":
    main()
