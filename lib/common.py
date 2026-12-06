"""共通ユーティリティ（設定読み込み・隊形座標・ケース名・OpenFOAMコマンド実行・出力先）。

ディレクトリ構成（仕様書21章）:
    config.json                設定
    geometry/<隊形>/           STL
    cases/phase1/<case_id>/    計算ケース（流速別）
    cases/phase1/_meshes/      メッシュ作成用ケース（隊形×メッシュ水準ごと、流速間で共有）
    results/csv, graphs, flow_images, geometry_images, mesh_validation
    logs/                      run_all.py などの実行ログ
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.json"
TEMPLATES_DIR = PROJECT_ROOT / "templates"

GEOMETRY_DIR = PROJECT_ROOT / "geometry"
CASES_DIR = PROJECT_ROOT / "cases" / "phase1"
PHASE2_DIR = PROJECT_ROOT / "cases" / "phase2"
MESHES_DIR = CASES_DIR / "_meshes"
RESULTS_DIR = PROJECT_ROOT / "results"
CSV_DIR = RESULTS_DIR / "csv"
GRAPHS_DIR = RESULTS_DIR / "graphs"
FLOW_DIR = RESULTS_DIR / "flow_images"
GEOM_IMG_DIR = RESULTS_DIR / "geometry_images"
MESH_VAL_DIR = RESULTS_DIR / "mesh_validation"
ANIM_DIR = RESULTS_DIR / "animations"
LOGS_DIR = PROJECT_ROOT / "logs"

REINDEER_NAMES = [f"reindeer_{i:02d}" for i in range(1, 9)]
SLEIGH_NAME = "sleigh"


def load_config(path: Path | None = None) -> dict:
    with open(path or CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------
# 形状配置
# --------------------------------------------------------------------------
@dataclass
class Body:
    name: str           # reindeer_01 ... / sleigh
    kind: str           # "reindeer" | "sleigh"
    xc: float
    yc: float
    zc: float
    lx: float           # 全長（X）
    ly: float           # 全幅（Y）
    lz: float           # 全高（Z）
    mass: float

    @property
    def bbox(self):
        return ((self.xc - self.lx / 2, self.yc - self.ly / 2, self.zc - self.lz / 2),
                (self.xc + self.lx / 2, self.yc + self.ly / 2, self.zc + self.lz / 2))

    def as_dict(self):
        d = asdict(self)
        (x0, y0, z0), (x1, y1, z1) = self.bbox
        d.update(xmin=x0, xmax=x1, ymin=y0, ymax=y1, zmin=z0, zmax=z1)
        return d


def formation_bodies(cfg: dict, formation: str) -> list[Body]:
    """隊形名から物体リスト（トナカイ＋ソリ）を返す。"""
    fdef = cfg["formations"][formation]
    r, s, lay = cfg["reindeer"], cfg["sleigh"], cfg["layout"]
    bodies: list[Body] = []
    pos = fdef["positions"]
    # 先頭（Xが小さい）→後方、左（Yが小さい）→右 の順に番号を振る
    order = sorted(range(len(pos)), key=lambda i: (pos[i][0], pos[i][1]))
    for n, i in enumerate(order):
        x, y = pos[i]
        bodies.append(Body(REINDEER_NAMES[n], "reindeer", float(x), float(y), 0.0,
                           2 * r["a"], 2 * r["b"], 2 * r["c"], r["mass_kg"]))
    if fdef.get("include_sleigh", True):
        if pos:
            xmax = max(p[0] for p in pos)
            xs = xmax + r["a"] + lay["gap_reindeer_tail_to_sleigh_front"] + s["length"] / 2
        else:
            xs = float(fdef.get("sleigh_x", 0.0))
        bodies.append(Body(SLEIGH_NAME, "sleigh", xs, s["y_center"], s["z_center"],
                           s["length"], s["width"], s["height"], s["mass_kg"]))
    return bodies


def formation_extent(bodies: list[Body]):
    lo = [min(b.bbox[0][k] for b in bodies) for k in range(3)]
    hi = [max(b.bbox[1][k] for b in bodies) for k in range(3)]
    return lo, hi


def formation_label(cfg: dict, formation: str) -> str:
    return cfg["formations"][formation]["label"]


def total_mass(cfg: dict) -> float:
    return cfg["reindeer"]["count"] * cfg["reindeer"]["mass_kg"] + cfg["sleigh"]["mass_kg"]


# --------------------------------------------------------------------------
# ケース名
# --------------------------------------------------------------------------
def vel_tag(u: float) -> str:
    return f"U{int(round(u)):03d}"


def mesh_id(formation: str, mesh: str, domain_scale: float = 1.0) -> str:
    tag = f"{formation}_{mesh}"
    if abs(domain_scale - 1.0) > 1e-9:
        tag += f"_dom{domain_scale:g}".replace(".", "p")
    return tag


def case_id(formation: str, mesh: str, u: float, domain_scale: float = 1.0) -> str:
    return f"{mesh_id(formation, mesh, domain_scale)}_{vel_tag(u)}"


def scaled_domain(cfg: dict, bodies: list[Body], scale: float = 1.0):
    """計算領域。scale>1 では物体の中心を基準に各方向の余白を拡大する。"""
    d = cfg["domain"]
    box = [list(d["x"]), list(d["y"]), list(d["z"])]
    if abs(scale - 1.0) < 1e-9:
        return box
    lo, hi = formation_extent(bodies)
    out = []
    for k in range(3):
        a, b = box[k]
        out.append([lo[k] - (lo[k] - a) * scale, hi[k] + (b - hi[k]) * scale])
    # blockMeshのセルが整数個になるよう基本セルの倍数に丸める
    h = cfg["mesh"]["base_cell"]
    return [[math.floor(a / h) * h, math.ceil(b / h) * h] for a, b in out]


def turbulence_inlet(cfg: dict, u: float):
    """流入乱流: k = 1.5 (U I)^2, omega = sqrt(k) / (Cmu^0.25 L)"""
    f = cfg["flow"]
    k = 1.5 * (u * f["turbulence_intensity"]) ** 2
    omega = math.sqrt(k) / (f["C_mu"] ** 0.25 * f["turbulence_length_scale_m"])
    return k, omega


def speed_of_sound(cfg: dict) -> float:
    a = cfg["air"]
    return math.sqrt(a["gamma"] * a["R_specific"] * a["temperature_K"])


# --------------------------------------------------------------------------
# OpenFOAM 実行
# --------------------------------------------------------------------------
def foam_env_ok(cfg: dict) -> tuple[bool, str]:
    ver = os.environ.get("WM_PROJECT_VERSION")
    if ver:
        return ver.split(".")[0] == cfg["openfoam"]["expected_version"], ver
    return False, ""


def foam_prefix(cfg: dict) -> str:
    """OpenFOAM環境が読み込まれていない場合に bashrc を source する前置き。"""
    if os.environ.get("WM_PROJECT_VERSION"):
        return ""
    bashrc = cfg["openfoam"]["bashrc"]
    if not Path(bashrc).exists():
        sys.exit(f"[ERROR] OpenFOAM環境が見つかりません。'source {bashrc}' を実行するか、"
                 "config の openfoam.bashrc を修正してください。")
    return f"source {bashrc} >/dev/null 2>&1 && "


def check_foam_version(cfg: dict):
    ok, ver = foam_env_ok(cfg)
    if not ver:
        out = subprocess.run(["bash", "-c", foam_prefix(cfg) + "echo $WM_PROJECT_VERSION"],
                             capture_output=True, text=True).stdout.strip()
        ver = out
        ok = ver.split(".")[0] == cfg["openfoam"]["expected_version"]
    if not ok:
        sys.exit(f"[ERROR] OpenFOAM バージョン '{ver}' を検出。v{cfg['openfoam']['expected_version']}"
                 "（Foundation版）が必要です。OpenCFD版（v2xxx）とは辞書形式が異なります。")
    print(f"[INFO] OpenFOAM version: {ver}")
    return ver


def run_foam(cfg: dict, cmd: str, cwd: Path, log: Path, n_proc: int = 1) -> tuple[int, float]:
    """OpenFOAMコマンドを実行してログに保存する。(終了コード, 経過秒) を返す。"""
    if n_proc > 1:
        cmd = f"mpirun --oversubscribe -np {n_proc} {cmd} -parallel"
    full = foam_prefix(cfg) + cmd
    log.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    with open(log, "w", encoding="utf-8") as fh:
        fh.write(f"# command: {cmd}\n# cwd: {cwd}\n# started: {time.ctime()}\n")
        fh.flush()
        proc = subprocess.run(["bash", "-c", full], cwd=cwd, stdout=fh, stderr=subprocess.STDOUT)
    dt = time.time() - t0
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n# exit code: {proc.returncode}\n# elapsed [s]: {dt:.1f}\n")
    return proc.returncode, dt


def tail(path: Path, n: int = 25) -> str:
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-n:])
    except FileNotFoundError:
        return "(log not found)"


def foam_log_has_fatal(path: Path) -> bool:
    txt = Path(path).read_text(encoding="utf-8", errors="replace") if Path(path).exists() else ""
    return "FOAM FATAL" in txt or "FOAM aborting" in txt


def warn_if_windows_fs(path: Path = PROJECT_ROOT):
    if str(path).startswith("/mnt/"):
        print("[WARN] プロジェクトが Windows 側ファイルシステム (/mnt/...) 上にあります。"
              "CFDの実行は WSL の Linux ファイルシステム（例: ~/santa_reindeer_cfd_v1）を推奨します。")


def system_resources():
    ncpu = os.cpu_count() or 1
    mem_gb = None
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemTotal"):
                mem_gb = int(line.split()[1]) / 1024 ** 2
    except OSError:
        pass
    return ncpu, mem_gb


def safe_n_cores(cfg: dict, requested: int | None = None) -> int:
    """過剰な並列計算を避けるため、論理CPU数とメモリ量からコア数を制限する。"""
    n = int(requested or cfg["run"]["n_cores"])
    ncpu, mem = system_resources()
    if n > ncpu:
        print(f"[WARN] 指定コア数 {n} > 論理CPU数 {ncpu}。{ncpu} に制限します。")
        n = ncpu
    if ncpu >= 4 and n >= ncpu:
        print(f"[WARN] 全論理CPU({ncpu})を使用します。PC操作が重くなる場合は config.json の run.n_cores を減らしてください。")
    if mem and mem < 2.0 * n:
        print(f"[WARN] メモリ {mem:.1f} GB に対して並列数 {n} は多めです（目安: 1プロセスあたり2 GB）。")
    if mem:
        print(f"[INFO] CPU {ncpu} 論理コア / メモリ {mem:.1f} GB / 使用コア {n}")
    return max(1, n)


def copytree_fresh(src: Path, dst: Path):
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default
