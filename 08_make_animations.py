#!/usr/bin/env python3
"""08 YouTube向けアニメーション（任意・仕様外の追加機能）: 05_collect_results.py の後に実行する。

作成する動画（results/animations/、未収束ケースは使わない、1920×1080・30fps・H.264 mp4）:
  1. formation_tour_<mesh>_U030.mp4   6隊形の上面（z=0）流速分布を順に切り替え、全体抗力をカウントアップ表示
  2. wake_sweep_<隊形>_<mesh>_U030.mp4 後流の断面（Y-Z面）を下流へ移動しながら表示（左に位置インジケータ）
  3. drag_ranking_<mesh>_U030.mp4     隊形別の全体抗力ランキング（棒グラフが伸びる）

ffmpeg が無い場合は GIF（低解像度）で保存します。ffmpeg の導入: sudo apt install ffmpeg

使い方:
    python3 08_make_animations.py --mesh medium
    python3 08_make_animations.py --mesh medium --only tour ranking
    python3 08_make_animations.py --mesh coarse --formations A_traditional --only sweep
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from common import CASES_DIR, CSV_DIR, ANIM_DIR, load_config, read_json, case_id  # noqa: E402
import flowfield as FF  # noqa: E402
import plotting as P  # noqa: E402
from plotting import plt, jp  # noqa: E402
from matplotlib import animation  # noqa: E402
from matplotlib.patches import Ellipse, Rectangle  # noqa: E402

TOUR = ["A_traditional", "B_single_file", "C_side_by_side", "D_four_by_two", "E_v_formation", "F_staggered"]
BG = "#0E1117"
FG = "#F5F5F5"
ACCENT = "#FFD54F"


def ease(t):
    t = np.clip(t, 0, 1)
    return 1 - (1 - t) ** 3


def new_fig(cfg):
    a = cfg["animation"]
    fig = plt.figure(figsize=(a["width_px"] / 100, a["height_px"] / 100), dpi=100, facecolor=BG)
    return fig


def style_ax(ax):
    ax.set_facecolor(BG)
    for s in ax.spines.values():
        s.set_color("#555")
    ax.tick_params(colors="#BBB", labelsize=11)
    ax.xaxis.label.set_color("#DDD")
    ax.yaxis.label.set_color("#DDD")


def get_writer(cfg, out: Path):
    fps = cfg["animation"]["fps"]
    if shutil.which("ffmpeg"):
        return animation.FFMpegWriter(fps=fps, codec="libx264", bitrate=-1,
                                      extra_args=["-pix_fmt", "yuv420p", "-crf", "18", "-preset", "veryfast"]), out
    print("[WARN] ffmpeg が見つからないため GIF で保存します（sudo apt install ffmpeg で mp4 になります）")
    return animation.PillowWriter(fps=min(fps, 15)), out.with_suffix(".gif")


def body_patches(ax, bodies, view="top", alpha=1.0):
    ps = []
    for b in bodies:
        yc = b["yc"] if view == "top" else b["zc"]
        w = b["ly"] if view == "top" else b["lz"]
        col = P.body_color(b["kind"])
        if b["kind"] == "reindeer":
            p = Ellipse((b["xc"], yc), b["lx"], w, fc=col, ec="k", lw=0.6, alpha=alpha, zorder=5)
        else:
            p = Rectangle((b["xc"] - b["lx"] / 2, yc - w / 2), b["lx"], w, fc=col, ec="k", lw=0.6,
                          alpha=alpha, zorder=5)
        ax.add_patch(p)
        ps.append(p)
    return ps


def dummy_note(fig, cases):
    if any((CASES_DIR / c / "DUMMY_DATA").exists() for c in cases):
        fig.text(0.5, 0.5, "DUMMY DATA", fontsize=110, color="red", alpha=0.15, ha="center", va="center",
                 rotation=20, zorder=100)


def load_summary():
    """収束済みケースの集計結果（05_collect_results.py の summary_results.csv）。"""
    f = CSV_DIR / "summary_results.csv"
    if not f.exists():
        sys.exit("[ERROR] results/csv/summary_results.csv がありません。先に 05_collect_results.py を実行してください。")
    s = pd.read_csv(f)
    return s[(s.convergence_status == "converged") & ~s.case_id.str.contains("_dom")]


# --------------------------------------------------------------------------
# 1. 隊形ツアー
# --------------------------------------------------------------------------
def make_tour(cfg, mesh, U, outdir):
    summ = load_summary()
    items = []
    for f in TOUR:
        cid = case_id(f, mesh, U)
        cdir = CASES_DIR / cid
        info = read_json(cdir / "case_info.json")
        if info is None or not (cdir / ".cfd_done").exists():
            print(f"[WARN] tour: {cid} が未計算のためスキップ")
            continue
        g = FF.grid_plane(cdir, "planes", "z0p00", "z", 0.0, info["bodies"], U)
        r = summ[summ.case_id == cid]
        if g is None or r.empty:
            print(f"[WARN] tour: {cid} の断面がないか、未収束です")
            continue
        items.append((f, info, g, float(r.drag_total_N.iloc[0]), float(r.CdA_m2.iloc[0])))
    if not items:
        return None
    a = cfg["animation"]
    fps = a["fps"]
    n_hold = int(a["seconds_per_formation"] * fps)
    n_fade = int(0.6 * fps)
    d_ref = next((it[3] for it in items if it[0] == "A_traditional"), items[0][3])

    fig = new_fig(cfg)
    ax = fig.add_axes([0.04, 0.12, 0.70, 0.70])
    style_ax(ax)
    ext = [items[0][2]["X"][0], items[0][2]["X"][-1], items[0][2]["Y"][0], items[0][2]["Y"][-1]]
    cmap = plt.get_cmap("turbo").copy()
    cmap.set_bad("#222")
    im0 = ax.imshow(items[0][2]["umag"], origin="lower", extent=ext, cmap=cmap, vmin=0, vmax=1.3,
                    interpolation="bilinear", aspect="equal")
    im1 = ax.imshow(items[0][2]["umag"], origin="lower", extent=ext, cmap=cmap, vmin=0, vmax=1.3,
                    interpolation="bilinear", aspect="equal", alpha=0.0)
    ax.set_xlabel("X [m]")
    ax.set_ylabel("Y [m]")
    cax = fig.add_axes([0.04, 0.06, 0.70, 0.018])
    cb = fig.colorbar(im0, cax=cax, orientation="horizontal")
    cb.set_label(jp("流速 / 飛行速度  |U|/U∞（上から見た水平断面 z=0）", "|U|/U_inf (horizontal plane z=0)"), color=FG, fontsize=13)
    cb.ax.tick_params(colors="#BBB")
    ax.annotate("", xy=(ext[0] + 4.5, ext[3] - 1.2), xytext=(ext[0] + 0.8, ext[3] - 1.2),
                arrowprops=dict(arrowstyle="-|>", color="white", lw=2.5))
    ax.text(ext[0] + 0.8, ext[3] - 2.4, jp("空気の流れ", "air flow"), color="white", fontsize=13)
    title = fig.text(0.04, 0.90, "", fontsize=40, color=FG, weight="bold")
    fig.text(0.04, 0.855, jp(f"サンタのトナカイ隊形と空気抵抗  —  飛行速度 {U:g} m/s（{U * 3.6:.0f} km/h）",
                             f"Reindeer formations & drag — {U:g} m/s"), fontsize=18, color="#BBB")
    fig.text(0.78, 0.70, jp("全体の空気抵抗", "Total drag"), fontsize=22, color="#BBB")
    val = fig.text(0.78, 0.58, "", fontsize=60, color=ACCENT, weight="bold")
    cda = fig.text(0.78, 0.50, "", fontsize=20, color=FG)
    rel = fig.text(0.78, 0.44, "", fontsize=20, color=FG)
    pw = fig.text(0.78, 0.38, "", fontsize=20, color=FG)
    fig.text(0.78, 0.14, jp("CFD: OpenFOAM v13 定常RANS (k-ω SST)\n形状は回転楕円体と直方体で簡略化",
                            "CFD: OpenFOAM v13 steady RANS (k-omega SST)"), fontsize=12, color="#888")
    dummy_note(fig, [case_id(it[0], mesh, U) for it in items])
    state = {"patches": body_patches(ax, items[0][1]["bodies"]), "old": []}

    seq = []   # (item index, frame-in-item)
    for i in range(len(items)):
        seq += [(i, k) for k in range(n_hold + (n_fade if i else 0))]
    seq += [(len(items) - 1, n_hold + n_fade + k) for k in range(fps)]

    def update(fr):
        i, k = seq[fr]
        f, info, g, D, C = items[i]
        fade = n_fade if i else 0
        if k == 0:
            # 新しい隊形へ切り替え開始
            im0.set_data(im1.get_array() if i else g["umag"])
            im1.set_data(g["umag"])
            for p in state["old"]:
                p.remove()
            state["old"] = state["patches"]
            state["patches"] = body_patches(ax, info["bodies"], alpha=0.0 if i else 1.0)
            title.set_text(cfg["formations"][f]["label"])
        t = ease(k / fade) if fade else 1.0
        im1.set_alpha(t if i else 1.0)
        for p in state["patches"]:
            p.set_alpha(t if i else 1.0)
        for p in state["old"]:
            p.set_alpha(1 - t)
        tc = ease((k - fade) / (1.5 * fps))
        val.set_text(f"{D * tc:,.0f} N")
        cda.set_text(f"CdA = {C * tc:.3f} m²")
        r = D / d_ref - 1
        rel.set_text(jp(f"従来型比  {r:+.1%}", f"vs traditional {r:+.1%}") if tc >= 1 and f != "A_traditional" else "")
        pw.set_text(jp(f"必要な仕事率 ≈ {D * U / 1000 * tc:,.0f} kW", f"Power ≈ {D * U / 1000 * tc:,.0f} kW"))
        return []

    writer, out = get_writer(cfg, outdir / f"formation_tour_{mesh}_U{int(U):03d}.mp4")
    ani = animation.FuncAnimation(fig, update, frames=len(seq), blit=False)
    ani.save(out, writer=writer, savefig_kwargs={"facecolor": BG})
    plt.close(fig)
    return out


# --------------------------------------------------------------------------
# 2. 後流断面スイープ
# --------------------------------------------------------------------------
def make_sweep(cfg, formation, mesh, U, outdir):
    cid = case_id(formation, mesh, U)
    cdir = CASES_DIR / cid
    info = read_json(cdir / "case_info.json")
    if info is None or not (cdir / ".cfd_done").exists():
        print(f"[WARN] sweep: {cid} が未計算")
        return None
    fn = (cdir / "system" / "functions").read_text()
    xs = [float(v) for v in re.findall(r"point\s+\(([-\d.eE+]+) 0 0\);", fn)]
    if not xs:
        print(f"[WARN] sweep: {cid} に wakeSweep 断面の設定がありません（config sampling.wake_sweep）")
        return None
    slices = []
    for i, x in enumerate(xs):
        g = FF.grid_plane(cdir, "wakeSweep", f"x{i:03d}", "x", x, info["bodies"], U)
        if g is not None:
            slices.append((x, g))
    if not slices:
        print(f"[WARN] sweep: {cid} の断面データがありません")
        return None
    top = FF.grid_plane(cdir, "planes", "z0p00", "z", 0.0, info["bodies"], U)

    fig = new_fig(cfg)
    fig.text(0.04, 0.92, cfg["formations"][formation]["label"] + jp("  後流の断面を下流へたどる", "  wake sweep"),
             fontsize=34, color=FG, weight="bold")
    fig.text(0.04, 0.875, jp(f"飛行速度 {U:g} m/s。色＝流速の遅さ（後流）、矢印＝断面内の流れ（渦）",
                             f"U = {U:g} m/s. colour = speed, arrows = in-plane flow"), fontsize=17, color="#BBB")
    axt = fig.add_axes([0.04, 0.10, 0.40, 0.70])
    style_ax(axt)
    cmap = plt.get_cmap("turbo").copy()
    cmap.set_bad("#222")
    if top is not None:
        axt.imshow(top["umag"], origin="lower", cmap=cmap, vmin=0, vmax=1.3, aspect="equal",
                   extent=[top["X"][0], top["X"][-1], top["Y"][0], top["Y"][-1]], interpolation="bilinear")
    body_patches(axt, info["bodies"])
    axt.set_xlim(xs[0] - 1, xs[-1] + 1)
    axt.set_ylim(-8, 8)
    axt.set_xlabel("X [m]")
    axt.set_ylabel("Y [m]")
    axt.set_title(jp("上から見た位置", "Top view (slice position)"), color=FG, fontsize=15)
    line = axt.axvline(xs[0], color="white", lw=3)

    axs = fig.add_axes([0.50, 0.10, 0.46, 0.70])
    style_ax(axs)
    g0 = slices[0][1]
    ext = [g0["X"][0], g0["X"][-1], g0["Y"][0], g0["Y"][-1]]
    im = axs.imshow(g0["umag"], origin="lower", extent=ext, cmap=cmap, vmin=0, vmax=1.3,
                    interpolation="bilinear", aspect="equal")
    st = 8
    YY, ZZ = np.meshgrid(g0["X"][::st], g0["Y"][::st])
    q = axs.quiver(YY, ZZ, np.nan_to_num(g0["u1"][::st, ::st]), np.nan_to_num(g0["u2"][::st, ::st]),
                   color="white", scale=2.5, width=0.0018, alpha=0.85)
    axs.set_xlabel(jp("Y [m]（左右）", "Y [m]"))
    axs.set_ylabel(jp("Z [m]（上下）", "Z [m]"))
    xt = axs.set_title("", color=ACCENT, fontsize=20)
    cax = fig.add_axes([0.50, 0.05, 0.46, 0.015])
    cb = fig.colorbar(im, cax=cax, orientation="horizontal")
    cb.set_label("|U|/U∞", color=FG)
    cb.ax.tick_params(colors="#BBB")
    dummy_note(fig, [cid])
    hold = 5
    n = len(slices) * hold

    def update(fr):
        x, g = slices[min(fr // hold, len(slices) - 1)]
        if fr % hold == 0:
            im.set_data(g["umag"])
            q.set_UVC(np.nan_to_num(g["u1"][::st, ::st]), np.nan_to_num(g["u2"][::st, ::st]))
            line.set_xdata([x, x])
            xt.set_text(jp(f"断面位置 X = {x:5.1f} m", f"X = {x:5.1f} m"))
        return []

    writer, out = get_writer(cfg, outdir / f"wake_sweep_{formation}_{mesh}_U{int(U):03d}.mp4")
    ani = animation.FuncAnimation(fig, update, frames=n + cfg["animation"]["fps"], blit=False)
    ani.save(out, writer=writer, savefig_kwargs={"facecolor": BG})
    plt.close(fig)
    return out


# --------------------------------------------------------------------------
# 3. ランキング
# --------------------------------------------------------------------------
def make_ranking(cfg, mesh, U, outdir):
    summ = load_summary()
    s = summ[(summ["mesh_level"] == mesh) & (abs(summ["velocity_ms"] - U) < 1e-6)
             & summ["formation"].isin(TOUR)].sort_values("drag_total_N", ascending=False)
    if s.empty:
        print("[WARN] ranking: 対象データがありません")
        return None
    fps = cfg["animation"]["fps"]
    fig = new_fig(cfg)
    ax = fig.add_axes([0.22, 0.10, 0.70, 0.72])
    style_ax(ax)
    fig.text(0.04, 0.90, jp("空気抵抗が小さい隊形ランキング", "Lowest-drag formation ranking"), fontsize=40,
             color=FG, weight="bold")
    fig.text(0.04, 0.855, jp(f"飛行速度 {U:g} m/s（{U * 3.6:.0f} km/h）、トナカイ8頭＋ソリの全体抗力",
                             f"U = {U:g} m/s, total drag of 8 reindeer + sleigh"), fontsize=18, color="#BBB")
    labels = [cfg["formations"][f]["short"] for f in s.formation]
    D = s["drag_total_N"].to_numpy()
    y = np.arange(len(D))
    cols = [P.formation_color(cfg, f) for f in s.formation]   # 隊形の色は全グラフ共通
    bars = ax.barh(y, np.zeros_like(D), color=cols, height=0.65)
    ax.set_yticks(y, labels, fontsize=22, color=FG)
    ax.set_xlim(0, D.max() * 1.25)
    ax.set_xlabel(jp("全体抗力 [N]", "Total drag [N]"), fontsize=16)
    txts = [ax.text(0, yy, "", va="center", fontsize=18, color=FG) for yy in y]
    crown = ax.text(0, y[-1], "", va="center", fontsize=26, color=ACCENT, weight="bold")
    dummy_note(fig, list(s.case_id))
    # 仕様書20章: 1位と2位の差がメッシュ依存性（medium と fine の差）と同程度なら優劣を断定しない
    crown_text = jp("★ 1位", "★ 1st")
    mf = CSV_DIR / "mesh_dependency.csv"
    if len(D) >= 2:
        gap = (D[-2] - D[-1]) / D[-1]
        if mf.exists():
            md = pd.read_csv(mf)
            unc = md[md.mesh_level == "medium"]["rel_diff_vs_fine"].abs().max()
            if np.isfinite(unc) and gap <= unc:
                crown_text = jp(f"★ 1位（2位との差 {gap:.1%} はメッシュ誤差 {unc:.1%} 程度）", "★ 1st (within mesh error)")
        else:
            crown_text = jp("★ 1位（メッシュ依存性は未確認）", "★ 1st (mesh dependency unchecked)")
    n_each = int(0.8 * fps)
    n = n_each * len(D) + 3 * fps

    def update(fr):
        for i in range(len(D)):
            t = ease((fr - i * n_each) / n_each)
            bars[i].set_width(D[i] * t)
            if t > 0:
                txts[i].set_position((D[i] * t + D.max() * 0.01, y[i]))
                txts[i].set_text(f"{D[i] * t:,.0f} N")
        if fr >= n_each * len(D):
            crown.set_position((D[-1] + D.max() * 0.11, y[-1]))
            crown.set_text(crown_text)
        return []

    writer, out = get_writer(cfg, outdir / f"drag_ranking_{mesh}_U{int(U):03d}.mp4")
    ani = animation.FuncAnimation(fig, update, frames=n, blit=False)
    ani.save(out, writer=writer, savefig_kwargs={"facecolor": BG})
    plt.close(fig)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mesh", default="medium", choices=["coarse", "medium", "fine"])
    ap.add_argument("--velocity", type=float)
    ap.add_argument("--formations", nargs="*", help="後流スイープの対象隊形（既定: config の sampling.wake_sweep）")
    ap.add_argument("--only", nargs="*", choices=["tour", "sweep", "ranking"])
    args = ap.parse_args()
    cfg = load_config()
    P.setup_japanese_font()
    U = args.velocity or cfg["animation"]["velocity_ms"]
    outdir = ANIM_DIR
    outdir.mkdir(parents=True, exist_ok=True)
    todo = args.only or ["tour", "sweep", "ranking"]
    made = []
    if "ranking" in todo:
        made.append(make_ranking(cfg, args.mesh, U, outdir))
    if "tour" in todo:
        made.append(make_tour(cfg, args.mesh, U, outdir))
    if "sweep" in todo:
        for f in args.formations or cfg["sampling"]["wake_sweep"]["formations"]:
            made.append(make_sweep(cfg, f, args.mesh, U, outdir))
    for m in made:
        if m:
            print(f"[DONE] {m}")


if __name__ == "__main__":
    main()
