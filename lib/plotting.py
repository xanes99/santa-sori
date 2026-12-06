"""形状確認画像・グラフ共通の描画ユーティリティ（日本語フォント、1920×1080出力、隊形色）。"""
from __future__ import annotations

import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import Ellipse, Rectangle, FancyArrowPatch  # noqa: E402
from mpl_toolkits.mplot3d.art3d import Poly3DCollection  # noqa: E402
import numpy as np  # noqa: E402

REINDEER_COLOR = "#8B5A2B"   # 茶色
SLEIGH_COLOR = "#C62828"     # 赤色

_FONT_CANDIDATES = [
    # Linux（WSL Ubuntu: sudo apt install fonts-noto-cjk）
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    "/usr/share/fonts/opentype/ipaexfont-gothic/ipaexg.ttf",
    "/usr/share/fonts/truetype/takao-gothic/TakaoPGothic.ttf",
    # WSLからWindowsのフォントを直接使う
    "/mnt/c/Windows/Fonts/meiryo.ttc",
    "/mnt/c/Windows/Fonts/YuGothM.ttc",
    "/mnt/c/Windows/Fonts/msgothic.ttc",
]
_JP_OK = None


def setup_japanese_font() -> bool:
    """日本語フォントを探して設定する。見つからなければ英語ラベルにフォールバック。"""
    global _JP_OK
    if _JP_OK is not None:
        return _JP_OK
    for p in _FONT_CANDIDATES:
        if Path(p).exists():
            try:
                font_manager.fontManager.addfont(p)
                name = font_manager.FontProperties(fname=p).get_name()
                plt.rcParams["font.family"] = [name, "DejaVu Sans"]
                _JP_OK = True
                break
            except Exception:
                continue
    else:
        _JP_OK = False
        print("[WARN] 日本語フォントが見つからないため、図のラベルを英語にします。"
              "（sudo apt install fonts-noto-cjk で日本語化できます）")
    plt.rcParams["axes.unicode_minus"] = False
    return _JP_OK


def jp(ja: str, en: str) -> str:
    return ja if setup_japanese_font() else en


def hd_figure(cfg, nrows=1, ncols=1, **kw):
    """YouTube 用 1920×1080 ピクセルの図（config.json の graphs.width_px/height_px/dpi）。"""
    setup_japanese_font()
    g = cfg["graphs"]
    return plt.subplots(nrows, ncols, figsize=(g["width_px"] / g["dpi"], g["height_px"] / g["dpi"]),
                        dpi=g["dpi"], **kw)


def save_figure(fig, path_no_ext: Path, cfg, tight=True):
    """PNG（1920×1080）と、設定により SVG を保存する。"""
    g = cfg["graphs"]
    path_no_ext = Path(path_no_ext)
    path_no_ext.parent.mkdir(parents=True, exist_ok=True)
    if tight:
        fig.tight_layout(rect=(0, 0.035, 1, 1))     # 下端の計算条件の注記用に余白を確保
    fig.savefig(path_no_ext.with_suffix(".png"), dpi=g["dpi"])
    if g.get("save_svg", True):
        fig.savefig(path_no_ext.with_suffix(".svg"))
    plt.close(fig)


def formation_color(cfg, formation: str) -> str:
    return cfg["graphs"]["colors"].get(formation, "#333333")


def body_color(kind: str) -> str:
    return REINDEER_COLOR if kind == "reindeer" else SLEIGH_COLOR


def draw_bodies_2d(ax, bodies, view="top", **kw):
    """view='top' は X-Y、'side' は X-Z 平面に物体の輪郭を描く。"""
    ec = kw.pop("edgecolor", "black")
    alpha = kw.pop("alpha", 1.0)
    lw = kw.pop("lw", 0.6)
    for b in bodies:
        w = b.ly if view == "top" else b.lz
        yc = b.yc if view == "top" else b.zc
        fc = kw.get("facecolor", body_color(b.kind))
        if b.kind == "reindeer":
            p = Ellipse((b.xc, yc), b.lx, w, facecolor=fc, edgecolor=ec, lw=lw, alpha=alpha, zorder=5)
        else:
            p = Rectangle((b.xc - b.lx / 2, yc - w / 2), b.lx, w, facecolor=fc, edgecolor=ec,
                          lw=lw, alpha=alpha, zorder=5)
        ax.add_patch(p)


def flow_arrow(ax, x0, y0, length, text=None):
    ax.add_patch(FancyArrowPatch((x0, y0), (x0 + length, y0), arrowstyle="-|>", mutation_scale=18,
                                 lw=2, color="#1565C0", zorder=6))
    ax.text(x0 + length / 2, y0, text or jp("空気の流れ (+X)", "Air flow (+X)"), color="#1565C0",
            ha="center", va="bottom", fontsize=9)


def _ellipsoid_wire(b, n=24):
    u = np.linspace(0, 2 * np.pi, n)
    v = np.linspace(0, np.pi, n // 2)
    x = b.xc + b.lx / 2 * np.outer(np.cos(v), np.ones_like(u))
    y = b.yc + b.ly / 2 * np.outer(np.sin(v), np.cos(u))
    z = b.zc + b.lz / 2 * np.outer(np.sin(v), np.sin(u))
    return x, y, z


def _box_faces(b):
    (x0, y0, z0), (x1, y1, z1) = b.bbox
    c = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                  [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]])
    idx = [[0, 1, 2, 3], [4, 5, 6, 7], [0, 1, 5, 4], [2, 3, 7, 6], [1, 2, 6, 5], [0, 3, 7, 4]]
    return [c[i] for i in idx]


def plot_formation_views(cfg, formation, bodies, outdir: Path):
    setup_japanese_font()
    label = cfg["formations"][formation]["label"]
    lo = [min(b.bbox[0][k] for b in bodies) for k in range(3)]
    hi = [max(b.bbox[1][k] for b in bodies) for k in range(3)]
    pad = 2.0

    # 上面図・側面図
    for view, (k, axname) in {"top": (1, "Y"), "side": (2, "Z")}.items():
        fig, ax = plt.subplots(figsize=(12, 4.5))
        draw_bodies_2d(ax, bodies, view=view)
        for b in bodies:
            yv = b.yc if view == "top" else b.zc
            if b.kind == "reindeer":
                ax.text(b.xc, yv, b.name[-2:], ha="center", va="center", fontsize=7, color="white", zorder=7)
        ax.set_xlim(lo[0] - pad - 3, hi[0] + pad)
        ax.set_ylim(min(lo[k], -1.5) - pad, max(hi[k], 1.5) + pad)
        ax.set_aspect("equal")
        ax.grid(alpha=0.3)
        ax.set_xlabel("X [m]")
        ax.set_ylabel(f"{axname} [m]")
        flow_arrow(ax, lo[0] - pad - 2.8, (min(lo[k], -1.5) - pad) * 0.6, 2.5)
        # 寸法線（全長・全幅または全高）
        ybot = min(lo[k], -1.5) - pad * 0.45
        ax.annotate("", xy=(hi[0], ybot), xytext=(lo[0], ybot),
                    arrowprops=dict(arrowstyle="<->", color="0.3", lw=1))
        ax.text((lo[0] + hi[0]) / 2, ybot, f"{hi[0]-lo[0]:.2f} m", ha="center", va="bottom", fontsize=9, color="0.2")
        xl = lo[0] - 0.5
        ax.annotate("", xy=(xl, hi[k]), xytext=(xl, lo[k]), arrowprops=dict(arrowstyle="<->", color="0.3", lw=1))
        ax.text(xl - 0.2, (lo[k] + hi[k]) / 2, f"{hi[k]-lo[k]:.2f} m", ha="right", va="center",
                fontsize=9, color="0.2", rotation=90)
        ttl = jp("上面図", "Top view") if view == "top" else jp("側面図", "Side view")
        ax.set_title(f"{label} — {ttl}   " + jp(f"全長 {hi[0]-lo[0]:.1f} m / 全幅 {hi[1]-lo[1]:.1f} m",
                                               f"length {hi[0]-lo[0]:.1f} m / width {hi[1]-lo[1]:.1f} m"))
        fig.tight_layout()
        fig.savefig(outdir / f"{formation}_{view}.png", dpi=cfg["graphs"]["dpi"])
        plt.close(fig)

    # 斜視図
    fig = plt.figure(figsize=(10, 7))
    ax = fig.add_subplot(111, projection="3d")
    for b in bodies:
        if b.kind == "reindeer":
            x, y, z = _ellipsoid_wire(b)
            ax.plot_surface(x, y, z, color=REINDEER_COLOR, linewidth=0, shade=True)
        else:
            ax.add_collection3d(Poly3DCollection(_box_faces(b), facecolor=SLEIGH_COLOR,
                                                 edgecolor="k", lw=0.4))
    span = max(hi[0] - lo[0], hi[1] - lo[1], 4) / 2 + 1
    cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    ax.set_xlim(cx - span, cx + span)
    ax.set_ylim(cy - span, cy + span)
    ax.set_zlim(-span, span)
    ax.set_box_aspect((1, 1, 1))
    ax.quiver(cx - span, cy - span, span * 0.6, 3, 0, 0, color="#1565C0", lw=2)
    ax.text(cx - span, cy - span, span * 0.7, jp("流れ +X", "flow +X"), color="#1565C0")
    ax.set_xlabel("X [m]")
    ax.set_ylabel("Y [m]")
    ax.set_zlabel("Z [m]")
    ax.view_init(elev=25, azim=-130)
    ax.set_title(f"{label} — " + jp("斜視図", "Isometric view"))
    fig.tight_layout()
    fig.savefig(outdir / f"{formation}_iso.png", dpi=cfg["graphs"]["dpi"])
    plt.close(fig)


def plot_all_formations(cfg, formations, outpath: Path):
    """全隊形の上面図を同一縮尺で並べる。"""
    from common import formation_bodies
    setup_japanese_font()
    allb = {fm: formation_bodies(cfg, fm) for fm in formations}
    xs = [v for bl in allb.values() for b in bl for v in (b.bbox[0][0], b.bbox[1][0])]
    ys = [v for bl in allb.values() for b in bl for v in (b.bbox[0][1], b.bbox[1][1])]
    xlim = (min(xs) - 4, max(xs) + 1)
    ylim = (min(ys) - 1, max(ys) + 1)
    n = len(formations)
    ncol = 2
    nrow = math.ceil(n / ncol)
    fig, axes = plt.subplots(nrow, ncol, figsize=(16, 2.6 * nrow), squeeze=False)
    for ax, fm in zip(axes.ravel(), formations):
        draw_bodies_2d(ax, allb[fm], view="top")
        ax.set_xlim(*xlim)
        ax.set_ylim(*ylim)
        ax.set_aspect("equal")
        ax.grid(alpha=0.3)
        ax.set_title(cfg["formations"][fm]["label"], fontsize=11)
        flow_arrow(ax, xlim[0] + 0.3, ylim[0] + 1.0, 2.5, text=jp("流れ", "flow"))
    for ax in axes.ravel()[n:]:
        ax.axis("off")
    for ax in axes[-1]:
        ax.set_xlabel("X [m]")
    for ax in axes[:, 0]:
        ax.set_ylabel("Y [m]")
    fig.suptitle(jp("全隊形の比較（上面図・同一縮尺）  茶=トナカイ / 赤=ソリ",
                    "All formations (top view, same scale)  brown=reindeer / red=sleigh"), fontsize=13)
    fig.tight_layout()
    fig.savefig(outpath, dpi=cfg["graphs"]["dpi"])
    plt.close(fig)
