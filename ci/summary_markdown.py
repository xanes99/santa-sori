#!/usr/bin/env python3
"""GitHub Actions 用: 集計結果を Markdown の表にして標準出力に出す（実行ページの Summary に表示される）。"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
from common import CSV_DIR  # noqa: E402


def table(df: pd.DataFrame, cols: list[str], fmt: dict) -> str:
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            cells.append(fmt[c].format(v) if c in fmt and pd.notna(v) else ("" if pd.isna(v) else str(v)))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main():
    f = CSV_DIR / "summary_results.csv"
    if not f.exists():
        print("### 集計結果なし\n計算が完了したケースがありません。各ジョブのログを確認してください。")
        return
    s = pd.read_csv(f).sort_values(["mesh_level", "velocity_ms", "formation"])
    print("### 集計結果（最後の500反復の平均）\n")
    print(table(s, ["case_id", "cell_count", "drag_total_N", "CdA_m2", "drag_reduction_pct", "convergence_status",
                    "calculation_time_sec"],
                {"cell_count": "{:,.0f}", "drag_total_N": "{:.2f}", "CdA_m2": "{:.4f}", "drag_reduction_pct": "{:.1f}",
                 "calculation_time_sec": "{:.0f}"}))
    c = CSV_DIR / "convergence_report.csv"
    if c.exists():
        r = pd.read_csv(c)
        bad = r[r.convergence_status != "converged"]
        if len(bad):
            print("\n### 収束判定を満たさないケース（比較から除外）\n")
            print(table(bad, ["case_id", "convergence_status", "reasons"], {}))
    print("\nグラフ・画像・CSV は、このページ下部の Artifacts（results-…）からダウンロードできます。")


if __name__ == "__main__":
    main()
