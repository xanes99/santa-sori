"""収束判定（仕様書15章）。

判定項目:
  1. 主要変数（p, U, k, omega）の最終初期残差が config の residual_limits 以下
  2. 連続の式の誤差（foamRun ログの "time step continuity errors : sum local"）の最終値が許容値以下
  3. 最後の 500 反復における全体抗力の相対標準偏差が max_rel_std 以下
  4. 最後の 500 反復を前半・後半に分けた平均抗力の差が max_half_mean_diff（1%）以下

状態:
  converged               すべて満たす（正常な計算結果として集計する）
  oscillating             抗力が周期的に変動（振幅が大きいが平均は安定）→ 定常解として扱わず非定常RANSを推奨
  not_converged           上記以外で条件を満たさない
  insufficient_iterations 反復数が判定窓（500反復）に満たない
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

CONT_RE = re.compile(r"time step continuity errors : sum local = ([0-9.eE+-]+), global = ([0-9.eE+-]+)")


def continuity_error(case: Path) -> float | None:
    """foamRun ログ（再開分を含む）から最後の連続の式の誤差（sum local）を読む。"""
    logs = sorted((case / "logs").glob("log.foamRun*"), key=lambda p: (len(p.name), p.name))
    last = None
    for lg in logs:
        with open(lg, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 200000))
            hits = CONT_RE.findall(f.read().decode(errors="replace"))
        if hits:
            last = float(hits[-1][0])
    return last


def normalize_residual_columns(res: pd.DataFrame) -> pd.DataFrame:
    """residuals.dat の列名の揺れ（U_x / Ux など）を Ux 形式にそろえる。"""
    return res.rename(columns={c: c.replace("_", "") for c in res.columns})


def judge(drag_total: pd.Series, res: pd.DataFrame | None, cont: float | None, cfg: dict) -> dict:
    c = cfg["convergence"]
    w = c["window_iterations"]
    out = {"window_iterations": w, "n_iterations": int(len(drag_total))}
    reasons = []
    if len(drag_total) < w:
        out.update(status="insufficient_iterations", reasons=f"反復数 {len(drag_total)} < 判定窓 {w}")
        return out
    x = drag_total.to_numpy()[-w:]
    mean = float(np.mean(x))
    scale = max(abs(mean), 1e-12)
    h = w // 2
    out["drag_window_mean_N"] = mean
    out["drag_rel_std"] = float(np.std(x) / scale)
    out["drag_half_mean_diff"] = float(abs(np.mean(x[h:]) - np.mean(x[:h])) / scale)
    out["drag_rel_amplitude"] = float((np.max(x) - np.min(x)) / scale)
    ok_std = out["drag_rel_std"] <= c["max_rel_std"]
    ok_half = out["drag_half_mean_diff"] <= c["max_half_mean_diff"]
    if not ok_std:
        reasons.append(f"抗力の相対標準偏差 {out['drag_rel_std']:.2%} > {c['max_rel_std']:.0%}")
    if not ok_half:
        reasons.append(f"前後半の平均差 {out['drag_half_mean_diff']:.2%} > {c['max_half_mean_diff']:.0%}")

    # 残差
    ok_res = True
    if res is not None:
        res = normalize_residual_columns(res)
        for name, lim in c["residual_limits"].items():
            if name in res.columns and res[name].notna().any():
                v = float(res[name].dropna().iloc[-1])
                out[f"residual_{name}"] = v
                if v > lim:
                    ok_res = False
                    reasons.append(f"残差 {name}={v:.2e} > {lim:.0e}")
    else:
        ok_res = False
        reasons.append("残差データなし")
    # 連続の式
    out["continuity_sum_local"] = cont
    ok_cont = cont is not None and cont <= c["max_continuity_sum_local"]
    if not ok_cont:
        reasons.append("連続の式の誤差を確認できない" if cont is None else
                       f"連続の式の誤差 {cont:.2e} > {c['max_continuity_sum_local']:.0e}")

    if ok_std and ok_half and ok_res and ok_cont:
        status = "converged"
    elif ok_half and out["drag_rel_amplitude"] > c["oscillation_rel_amplitude"]:
        status = "oscillating"
        reasons.append("抗力が周期的に変動 → 定常解として扱わず、非定常RANSでの時間平均を推奨")
    else:
        status = "not_converged"
    out["status"] = status
    out["reasons"] = "; ".join(reasons)
    return out
