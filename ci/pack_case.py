#!/usr/bin/env python3
"""GitHub Actions 用: 1ケースの結果のうち、集計・作図に必要な軽いファイルだけを pack/ にまとめる。

含めるもの: case_info.json, .cfd_done, logs/, 0/, constant/（メッシュ以外）, system/,
            postProcessing/（断面は最終時刻のみ）、メッシュの mesh_info.json・mesh_report.json・logs/
含めないもの: メッシュ（polyMesh）、時刻ディレクトリ、processor*（大きく、集計に不要）

    python3 ci/pack_case.py --case-id A_traditional_medium_U030 --out pack
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
from common import CASES_DIR, MESHES_DIR, read_json  # noqa: E402

SNAPSHOT_FOS = {"planes", "wakeSweep"}     # 断面は最終時刻だけ残す


def copy(src: Path, dst: Path):
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)
    elif src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def latest_time_dir(d: Path) -> Path | None:
    ts = []
    for p in d.iterdir():
        try:
            ts.append((float(p.name), p))
        except ValueError:
            pass
    return max(ts)[1] if ts else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case-id", required=True)
    ap.add_argument("--out", default="pack")
    a = ap.parse_args()
    src = CASES_DIR / a.case_id
    out = ROOT / a.out
    dst = out / src.relative_to(ROOT)
    if not src.exists():
        print(f"[WARN] {src} がありません（メッシュ作成前に失敗した可能性）")
    else:
        for name in ("case_info.json", ".cfd_done", "case.foam", "logs", "0", "system"):
            copy(src / name, dst / name)
        for p in (src / "constant").glob("*"):
            if p.name != "polyMesh":
                copy(p, dst / "constant" / p.name)
        pp = src / "postProcessing"
        if pp.exists():
            for fo in pp.iterdir():
                if fo.name.startswith("_"):
                    continue                     # _grid_cache など
                if fo.name in SNAPSHOT_FOS:
                    last = latest_time_dir(fo)
                    if last:
                        copy(last, dst / "postProcessing" / fo.name / last.name)
                else:
                    copy(fo, dst / "postProcessing" / fo.name)
    info = read_json(src / "case_info.json", {}) if src.exists() else {}
    mid = info.get("mesh_id") or a.case_id.rsplit("_U", 1)[0]
    msrc = MESHES_DIR / mid
    for name in ("mesh_info.json", "mesh_report.json", "logs"):
        copy(msrc / name, out / msrc.relative_to(ROOT) / name)
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file()) / 1e6 if out.exists() else 0
    print(f"[DONE] {a.case_id} → {out}（{size:.1f} MB）")


if __name__ == "__main__":
    main()
