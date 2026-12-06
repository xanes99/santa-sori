#!/usr/bin/env python3
"""06 グラフ生成（仕様書18章）。05_collect_results.py の CSV から作図する。

出力（results/graphs/、PNG 1920×1080 と SVG）:
  01_drag_total_by_formation      隊形別の総抗力比較
  02_velocity_vs_drag             飛行速度と総抗力
  03_velocity_vs_CdA              飛行速度と CdA
  04_drag_stack_U<速度>           隊形別のトナカイ抗力とソリ抗力の積み上げ
  05_individual_drag_U<速度>      トナカイ個体別の抗力比較
  06_reduction_vs_traditional     従来型（Case A）に対する抗力低減率
  07_velocity_vs_drag_power       速度と、抗力に打ち勝つための動力
  08_convergence/<case>           抗力の収束履歴
  09_mesh_dependency              メッシュ依存性確認
隊形の色は config.json の graphs.colors で全グラフ共通（A青・B赤・C緑・Dオレンジ・E紫・F茶）。
未収束ケースは比較グラフに含めない（収束履歴のグラフは全ケース作成）。

使い方:
    python3 06_plot_results.py                # 既定は medium（無ければデータのある水準）
    python3 06_plot_results.py --mesh coarse
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from matplotlib.ticker import FuncFormatter

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from common import CSV_DIR, GRAPHS_DIR, load_config  # noqa: E402
import plotting as P  # noqa: E402
from plotting import jp  # noqa: E402

ORDER = ["A_traditional", "B_single_file", "C_side_by_side", "D_four_by_two", "E_v_formation", "F_staggered",
         "REF01", "REF02"]


def conditions_text(cfg, mesh):
    a = cfg["air"]
    return jp(f"条件: 定常RANS k-ω SST（OpenFOAM v13）/ ρ={a['density']} kg/m³, ν={a['kinematic_viscosity']:.3g} m²/s, "
              f"T={a['temperature_K']} K / メッシュ: {mesh} / 抗力は最後の{cfg['convergence']['window_iterations']}反復の平均・収束ケースのみ",
              f"Steady RANS k-omega SST (OpenFOAM v13), rho={a['density']}, mesh={mesh}, converged cases only")


def footer(fig, cfg, mesh, dummy=False):
    fig.text(0.01, 0.01, conditions_text(cfg, mesh), fontsize=9, color="0.35", ha="left", va="bottom")
    if dummy:
        fig.text(0.5, 0.5, "DUMMY DATA", fontsize=90, color="red", alpha=0.15, ha="center", va="center",
                 rotation=20, zorder=100)


def label(cfg, f):
    return cfg["formations"][f]["short"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mesh", choices=["coarse", "medium", "fine"])
    args = ap.parse_args()
    cfg = load_config()
    P.setup_japanese_font()
    f = CSV_DIR / "summary_results.csv"
    if not f.exists():
        sys.exit("[ERROR] results/csv/summary_results.csv がありません。05_collect_results.py を先に実行してください。")
    S = pd.read_csv(f)
    I = pd.read_csv(CSV_DIR / "individual_forces.csv")
    R = pd.read_csv(CSV_DIR / "drag_reduction.csv") if (CSV_DIR / "drag_reduction.csv").exists() else pd.DataFrame()
    dummy = (CSV_DIR / "DUMMY_DATA").exists()
    mesh = args.mesh or ("medium" if (S.mesh_level == "medium").any() else S.mesh_level.iloc[0])
    S = S[~S.case_id.str.contains("_dom")]                     # 領域依存性ケースは除外
    Sm = S[(S.mesh_level == mesh)]
    Sc = Sm[Sm.convergence_status == "converged"]
    excluded = sorted(set(Sm.case_id) - set(Sc.case_id))
    if excluded:
        print(f"[INFO] 未収束のため比較グラフから除外: {excluded}")
    out = GRAPHS_DIR
    out.mkdir(parents=True, exist_ok=True)
    fms = [f for f in ORDER if f in set(Sc.formation)]
    vels = sorted(Sc.velocity_ms.unique())
    made = []

    # 1. 隊形別の総抗力
    if len(Sc):
        fig, ax = P.hd_figure(cfg)
        w = 0.8 / max(len(vels), 1)
        alphas = np.linspace(0.45, 1.0, len(vels))
        for i, u in enumerate(vels):
            vals = [Sc[(Sc.formation == fm) & (Sc.velocity_ms == u)].drag_total_N.mean() for fm in fms]
            bars = ax.bar(np.arange(len(fms)) + (i - (len(vels) - 1) / 2) * w, vals, w,
                          color=[P.formation_color(cfg, fm) for fm in fms], alpha=alphas[i],
                          edgecolor="k", lw=0.5, label=f"{u:g} m/s")
            ax.bar_label(bars, fmt="%.0f", fontsize=8)
        ax.set_xticks(np.arange(len(fms)), [label(cfg, fm) for fm in fms], fontsize=13)
        ax.set_ylabel(jp("総抗力 D_total [N]", "Total drag [N]"), fontsize=13)
        if len(vels) > 1:
            ax.set_yscale("log")
        ax.grid(axis="y", alpha=0.3, which="both")
        ax.legend(title=jp("飛行速度（濃いほど高速）", "Velocity"))
        ax.set_title(jp("隊形別の総抗力（トナカイ8頭＋ソリ）", "Total drag by formation"), fontsize=16)
        footer(fig, cfg, mesh, dummy)
        P.save_figure(fig, out / "01_drag_total_by_formation", cfg)
        made.append("01")

    # 2・3・7. 速度との関係
    for key, ylab, fname, logy in (
            ("drag_total_N", jp("総抗力 [N]", "Total drag [N]"), "02_velocity_vs_drag", True),
            ("CdA_m2", jp("抗力面積 CdA [m²]", "CdA [m²]"), "03_velocity_vs_CdA", False),
            ("drag_power_kW", jp("抗力に打ち勝つ動力 D·U [kW]", "Drag power [kW]"), "07_velocity_vs_drag_power", True)):
        if not len(Sc):
            break
        fig, ax = P.hd_figure(cfg)
        for fm in fms:
            d = Sc[Sc.formation == fm].sort_values("velocity_ms")
            ax.plot(d.velocity_ms, d[key], "o-", lw=2.2, ms=8, color=P.formation_color(cfg, fm),
                    label=cfg["formations"][fm]["label"])
        if logy:
            ax.set_xscale("log")
            ax.set_yscale("log")
            ax.set_xticks(vels, [f"{v:g}" for v in vels])
        ax.set_xlabel(jp("飛行速度 U [m/s]", "U [m/s]"), fontsize=13)
        ax.set_ylabel(ylab, fontsize=13)
        ax.grid(alpha=0.3, which="both")
        ax.legend(fontsize=10, ncol=2)
        ttl = {"02": jp("飛行速度と総抗力", "Velocity vs drag"), "03": jp("飛行速度と CdA", "Velocity vs CdA"),
               "07": jp("速度と、空気抵抗に打ち勝つための動力（加速に必要な総出力ではない）",
                        "Velocity vs drag power (not total acceleration power)")}[fname[:2]]
        ax.set_title(ttl, fontsize=16)
        footer(fig, cfg, mesh, dummy)
        P.save_figure(fig, out / fname, cfg)
        made.append(fname[:2])

    # 4・5. 速度ごと
    for u in vels:
        su = Sc[Sc.velocity_ms == u]
        fu = [fm for fm in fms if fm in set(su.formation)]
        fig, ax = P.hd_figure(cfg)
        x = np.arange(len(fu))
        r = [su[su.formation == fm].drag_reindeer_total_N.mean() for fm in fu]
        s = [su[su.formation == fm].drag_sleigh_N.mean() for fm in fu]
        ax.bar(x, r, color=[P.formation_color(cfg, fm) for fm in fu], edgecolor="k",
               label=jp("トナカイ合計（色=隊形）", "Reindeer total"))
        ax.bar(x, s, bottom=r, color="white", edgecolor=[P.formation_color(cfg, fm) for fm in fu], hatch="//",
               lw=1.5, label=jp("ソリ（斜線）", "Sleigh (hatched)"))
        for xi, (ri, si) in enumerate(zip(r, s)):
            ax.text(xi, ri + si, f"{ri + si:.0f} N", ha="center", va="bottom", fontsize=10)
        ax.set_xticks(x, [label(cfg, fm) for fm in fu], fontsize=13)
        ax.set_ylabel(jp("抗力 [N]", "Drag [N]"), fontsize=13)
        ax.grid(axis="y", alpha=0.3)
        ax.legend()
        ax.set_title(jp(f"トナカイ抗力とソリ抗力の内訳  U = {u:g} m/s（{u * 3.6:.0f} km/h）",
                        f"Reindeer vs sleigh drag U={u:g} m/s"), fontsize=16)
        footer(fig, cfg, mesh, dummy)
        P.save_figure(fig, out / f"04_drag_stack_U{int(u):03d}", cfg)

        iu = I[(I.velocity_ms == u) & I.case_id.isin(su.case_id) & I.object_name.str.startswith("reindeer")]
        ref = iu[iu.formation == "REF01"].drag_N.mean()
        fset = [fm for fm in fu if not fm.startswith("REF")]
        if fset:
            fig, ax = P.hd_figure(cfg)
            w = 0.8 / len(fset)
            for j, fm in enumerate(fset):
                d = iu[iu.formation == fm].sort_values("object_name")
                ax.bar(np.arange(1, 9) + (j - (len(fset) - 1) / 2) * w, d.drag_N.to_numpy()[:8], w,
                       color=P.formation_color(cfg, fm), label=label(cfg, fm), edgecolor="k", lw=0.3)
            if np.isfinite(ref):
                ax.axhline(ref, color="k", ls="--", lw=1.2, label=jp(f"単独1頭（REF01）{ref:.1f} N", f"REF01 {ref:.1f} N"))
            ax.set_xticks(range(1, 9), [f"reindeer_{i:02d}" for i in range(1, 9)], fontsize=11)
            ax.set_ylabel(jp("トナカイ1頭あたりの抗力 [N]", "Drag per reindeer [N]"), fontsize=13)
            ax.grid(axis="y", alpha=0.3)
            ax.legend(ncol=4)
            ax.set_title(jp(f"トナカイ個体別の抗力  U = {u:g} m/s（番号は先頭→後方、同列は左→右）",
                            f"Individual reindeer drag U={u:g} m/s"), fontsize=16)
            footer(fig, cfg, mesh, dummy)
            P.save_figure(fig, out / f"05_individual_drag_U{int(u):03d}", cfg)
    if vels:
        made += ["04", "05"]

    # 6. 従来型に対する抗力低減率
    if len(R):
        Rm = R[(R.mesh_level == mesh) & R.case_id.isin(Sc.case_id)]
        fr = [fm for fm in fms if fm in set(Rm.formation) and fm != "A_traditional"]
        if fr:
            fig, axes = P.hd_figure(cfg, 1, 2)
            for ax, col, ttl in ((axes[0], "R_traditional_pct", jp("従来型 Case A に対する低減率 R_traditional",
                                                                     "Reduction vs Case A")),
                                 (axes[1], "R_pct", jp("干渉なし基準（8×REF01＋REF02）に対する低減率 R",
                                                       "Reduction vs non-interacting reference"))):
                frs = fr if col == "R_traditional_pct" else [fm for fm in fms if fm in set(Rm.formation)]
                w = 0.8 / len(vels)
                for i, u in enumerate(vels):
                    vals = [Rm[(Rm.formation == fm) & (Rm.velocity_ms == u)][col].mean() for fm in frs]
                    b = ax.bar(np.arange(len(frs)) + (i - (len(vels) - 1) / 2) * w, vals, w,
                               color=[P.formation_color(cfg, fm) for fm in frs],
                               alpha=np.linspace(0.45, 1, len(vels))[i], edgecolor="k", lw=0.5, label=f"{u:g} m/s")
                    ax.bar_label(b, fmt="%.1f", fontsize=8)
                ax.axhline(0, color="k", lw=0.8)
                ax.set_xticks(np.arange(len(frs)), [label(cfg, fm) for fm in frs], fontsize=12)
                ax.set_ylabel(jp("抗力低減率 [%]（正＝抗力が小さい）", "Reduction [%]"), fontsize=12)
                ax.set_title(ttl, fontsize=13)
                ax.grid(axis="y", alpha=0.3)
                ax.legend(fontsize=9)
            footer(fig, cfg, mesh, dummy)
            P.save_figure(fig, out / "06_reduction_vs_traditional", cfg)
            made.append("06")

    # 8. 収束履歴（全ケース）
    hdir = CSV_DIR / "convergence_histories"
    cdir = out / "08_convergence"
    rep = pd.read_csv(CSV_DIR / "convergence_report.csv") if (CSV_DIR / "convergence_report.csv").exists() else None
    w = cfg["convergence"]["window_iterations"]
    for hf in sorted(hdir.glob("*.csv")) if hdir.exists() else []:
        h = pd.read_csv(hf)
        fig, ax = P.hd_figure(cfg)
        for c in h.columns:
            if c.startswith("drag_") and c != "drag_total_N":
                ax.plot(h.iteration, h[c], lw=0.8, alpha=0.8, label=c.replace("drag_", "").replace("_N", ""))
        ax.plot(h.iteration, h.drag_total_N, "k", lw=2, label="total")
        if len(h) >= w:
            it0 = h.iteration.iloc[-w]
            ax.axvspan(it0, h.iteration.iloc[-1], color="gold", alpha=0.2,
                       label=jp(f"判定区間（最後の{w}反復）", f"last {w} iterations"))
        tail = h.drag_total_N.iloc[len(h) // 3:]
        if len(tail) > 10:
            lo, hi = np.nanpercentile(tail, [0.5, 99.5])
            pad = 0.6 * (hi - lo) + 0.05 * abs(hi)
            ax.set_ylim(min(0, lo - pad), hi + pad)
        status = ""
        if rep is not None and (rep.case_id == hf.stem).any():
            rr = rep[rep.case_id == hf.stem].iloc[0]
            status = f"  [{rr.convergence_status}]"
        ax.set_xlabel(jp("反復回数", "Iteration"), fontsize=13)
        ax.set_ylabel(jp("抗力 [N]", "Drag [N]"), fontsize=13)
        ax.grid(alpha=0.3)
        ax.legend(ncol=5, fontsize=9)
        ax.set_title(jp(f"抗力の収束履歴  {hf.stem}{status}", f"Drag history {hf.stem}{status}"), fontsize=16)
        footer(fig, cfg, hf.stem.split("_U")[0].split("_")[-1], dummy)
        P.save_figure(fig, cdir / hf.stem, cfg)
    made.append("08")

    # 9. メッシュ依存性（隊形ごとの総抗力・CdA と、fine に対する差 [%]）
    mf = CSV_DIR / "mesh_dependency.csv"
    if mf.exists():
        md = pd.read_csv(mf)
        groups = list(md.groupby("formation"))
        t = cfg["mesh_study"]["target_medium_fine_diff"]
        fig, axes = P.hd_figure(cfg, 1, len(groups) + 1)
        for ax, (fm, g) in zip(axes, groups):
            col = P.formation_color(cfg, fm)
            ax.plot(g.cell_count, g.drag_total_N, "o-", ms=10, lw=2.2, color=col)
            for _, r in g.iterrows():
                ax.annotate(f"{r.mesh_level}\n{r.drag_total_N:.1f} N\nCdA {r.CdA_m2:.4f}", (r.cell_count, r.drag_total_N),
                            textcoords="offset points", xytext=(6, 8), fontsize=9)
            fine = g[g.mesh_level == "fine"].drag_total_N
            if len(fine):
                ax.axhspan(fine.iloc[0] * (1 - t), fine.iloc[0] * (1 + t), color=col, alpha=0.12,
                           label=jp(f"fine ±{t:.0%}", f"fine ±{t:.0%}"))
                ax.legend(loc="upper right")
            ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v / 1e6:.1f}M"))
            ax.set_xlabel(jp("セル数（百万）", "Cells (million)"), fontsize=12)
            ax.set_ylabel(jp("総抗力 [N]", "Total drag [N]"), fontsize=12)
            ax.set_title(cfg["formations"][fm]["label"], fontsize=13)
            ax.grid(alpha=0.3, which="both")
            ax.margins(x=0.25, y=0.3)
        ax = axes[-1]
        for fm, g in groups:
            ax.plot(g.mesh_level, g.rel_diff_vs_fine * 100, "o-", ms=9, lw=2, color=P.formation_color(cfg, fm),
                    label=cfg["formations"][fm]["short"])
        ax.axhspan(-t * 100, t * 100, color="0.85", label=jp(f"目標 ±{t:.0%}（medium と fine）", f"target ±{t:.0%}"))
        ax.axhline(0, color="k", lw=0.8)
        ax.set_ylabel(jp("fine に対する総抗力の差 [%]", "Diff vs fine [%]"), fontsize=12)
        ax.set_title(jp("fine との差", "Difference vs fine"), fontsize=13)
        ax.grid(alpha=0.3)
        ax.legend()
        fig.suptitle(jp(f"メッシュ依存性の確認（U = {cfg['mesh_study']['velocity_ms']:g} m/s）",
                        "Mesh dependency"), fontsize=16)
        footer(fig, cfg, "coarse/medium/fine", dummy)
        P.save_figure(fig, out / "09_mesh_dependency", cfg)
        made.append("09")
    else:
        print("[INFO] mesh_dependency.csv が無いため 09 は作成しません（run_all.py --mode mesh-study の後に作成）")
    print(f"[DONE] グラフ {sorted(set(made))} → {out}")


if __name__ == "__main__":
    main()
