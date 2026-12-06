"""OpenFOAM v13 の postProcessing 出力を読むユーティリティ。

forces.dat の行形式（v13 forcesBase.C）:
    Time [CofR(3)] ((Fp_x Fp_y Fp_z) (Fv_x Fv_y Fv_z)) ((Mp...) (Mv...))
  porous 付きの場合は (pressure viscous porous)。
raw 断面（rawSetWriter）: <surface>.xy、先頭行 "# face_x face_y face_z p U_x U_y U_z ..."
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd


def _time_subdirs(fo_dir: Path) -> list[Path]:
    subs = []
    for p in fo_dir.iterdir() if fo_dir.exists() else []:
        try:
            subs.append((float(p.name), p))
        except ValueError:
            pass
    return [p for _, p in sorted(subs)]


def read_forces(case: Path, fo_name: str) -> pd.DataFrame | None:
    """forces 関数オブジェクトの履歴を読む（再開で分かれた時刻ディレクトリも連結）。"""
    frames = []
    for d in _time_subdirs(case / "postProcessing" / fo_name):
        f = d / "forces.dat"
        if not f.exists():
            continue
        rows = []
        for line in f.read_text(errors="replace").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            nums = re.sub(r"[()]", " ", line).split()
            try:
                vals = [float(x) for x in nums]
            except ValueError:
                continue
            n = len(vals)
            if n == 13:      # time + (p v) forces + (p v) moments
                t, fv = vals[0], vals[1:7]
            elif n == 16:    # + CofR
                t, fv = vals[0], vals[4:10]
            elif n == 19:    # porous
                t, fv = vals[0], vals[1:7]
            elif n == 22:
                t, fv = vals[0], vals[4:10]
            else:
                continue
            rows.append([t] + fv)
        if rows:
            frames.append(pd.DataFrame(rows, columns=["iter", "Fpx", "Fpy", "Fpz", "Fvx", "Fvy", "Fvz"]))
    if not frames:
        return None
    df = pd.concat(frames).drop_duplicates("iter", keep="last").sort_values("iter").reset_index(drop=True)
    df = df[df["iter"] > 0]
    for ax in "xyz":
        df[f"F{ax}"] = df[f"Fp{ax}"] + df[f"Fv{ax}"]
    return df


def _fo_dir(case: Path, fo_name: str) -> Path:
    """関数オブジェクトの出力フォルダ。v13 の #includeFunc は引数付きの名前（例: residuals(p,U,k,omega)）になる。"""
    base = case / "postProcessing"
    d = base / fo_name
    if d.exists():
        return d
    cands = sorted(base.glob(f"{fo_name}(*")) if base.exists() else []
    return cands[0] if cands else d


def read_table_dat(case: Path, fo_name: str, filename: str) -> pd.DataFrame | None:
    """residuals.dat など、'# Time col1 col2 ...' 形式のテーブル。"""
    frames = []
    for d in _time_subdirs(_fo_dir(case, fo_name)):
        f = d / filename
        if not f.exists():
            continue
        header, rows = None, []
        for line in f.read_text(errors="replace").splitlines():
            if line.startswith("#"):
                toks = line[1:].split()
                if toks and toks[0] == "Time":
                    header = toks
                continue
            if line.strip():
                rows.append(line.split())
        if header and rows:
            w = len(header)
            df = pd.DataFrame([r[:w] + [None] * (w - len(r)) for r in rows], columns=header)
            frames.append(df)
    if not frames:
        return None
    df = pd.concat(frames, ignore_index=True)
    for c in df.columns:
        if c != "patch":
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def read_residuals(case: Path) -> pd.DataFrame | None:
    return read_table_dat(case, "residuals", "residuals.dat")


def read_yplus(case: Path) -> pd.DataFrame | None:
    return read_table_dat(case, "yPlus", "yPlus.dat")


def latest_surface_dir(case: Path, fo_name: str) -> Path | None:
    subs = _time_subdirs(case / "postProcessing" / fo_name)
    return subs[-1] if subs else None


def read_raw_surface(path: Path) -> pd.DataFrame:
    """raw 形式の断面データ。列名はヘッダから取得（face_x face_y face_z p U_x ...）。"""
    header = None
    with open(path, errors="replace") as f:
        for line in f:
            if line.startswith("#"):
                header = line[1:].split()
                break
    data = np.loadtxt(path, comments="#", ndmin=2)
    if header is None or len(header) != data.shape[1]:
        header = ["x", "y", "z"] + [f"c{i}" for i in range(data.shape[1] - 3)]
    df = pd.DataFrame(data, columns=header)
    ren = {}
    for c in df.columns[:3]:
        ren[c] = c.split("_")[-1] if "_" in c else c
    return df.rename(columns=ren)
