#!/usr/bin/env python3
"""一括実行（仕様書23章）。各段階の前に、対象ケース数・設定・出力先を表示する。

    python3 run_all.py --mode geometry                   # 01 形状生成
    python3 run_all.py --mode test                       # REF01 → REF02 → Case A（30 m/s, coarse）を順に計算し集計
    python3 run_all.py --mode phase1 --mesh medium       # 全24ケース（テスト結果の確認・承認後に --approve を付けて実行）
    python3 run_all.py --mode mesh-study                 # REF01・Case A の 30 m/s を coarse/medium/fine で計算
    python3 run_all.py --mode postprocess                # 05 集計 → 06 グラフ
    python3 run_all.py --mode visualize                  # 07 流れ場画像（＋ --animate で 08 動画）

実行ログは logs/run_all_<日時>.log にも保存する。
"""
from __future__ import annotations

import argparse
import datetime as dt
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "lib"))
from common import (load_config, LOGS_DIR, CASES_DIR, GEOMETRY_DIR, CSV_DIR, GRAPHS_DIR, FLOW_DIR,  # noqa: E402
                    case_id, system_resources)

LOG = None


def say(msg=""):
    print(msg, flush=True)
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")


def run(args: list[str]) -> int:
    """子スクリプトを実行（出力は画面とログの両方へ）。"""
    say(f"\n$ python3 {' '.join(args)}")
    p = subprocess.Popen([sys.executable] + args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, bufsize=1)
    for line in p.stdout:
        print(line, end="", flush=True)
        if LOG:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(line)
    return p.wait()


def banner(title, cfg, cases, outputs, mesh=None):
    ncpu, mem = system_resources()
    say("=" * 78)
    say(f" {title}")
    say(f"   対象ケース数 : {len(cases)}")
    for c in cases[:30]:
        say(f"       - {c}")
    if mesh:
        lv = cfg["mesh"]["levels"][mesh]
        say(f"   メッシュ     : {mesh}（表面レベル {lv['surface_reindeer']}、最大反復 {cfg['run']['max_iterations'][mesh]}）")
    say(f"   並列数       : {cfg['run']['n_cores']}（PC: 論理CPU {ncpu}, メモリ {mem:.1f} GB）" if mem else "")
    say(f"   出力先       : {', '.join(str(o.relative_to(ROOT)) for o in outputs)}")
    say("=" * 78)


def stop_if(rc, what):
    if rc != 0:
        say(f"[STOP] {what} でエラー（終了コード {rc}）。ログを確認してください: {LOG}")
        sys.exit(rc)


def main():
    global LOG
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", required=True, choices=["geometry", "test", "phase1", "mesh-study", "domain-study",
                                                      "postprocess", "visualize"])
    ap.add_argument("--mesh", choices=["coarse", "medium", "fine"], default=None)
    ap.add_argument("--cores", type=int)
    ap.add_argument("--approve", action="store_true", help="phase1 の全ケース計算を承認して実行する")
    ap.add_argument("--animate", action="store_true", help="visualize で 08 のアニメーションも作成")
    a = ap.parse_args()
    cfg = load_config()
    LOGS_DIR.mkdir(exist_ok=True)
    LOG = LOGS_DIR / f"run_all_{a.mode}_{dt.datetime.now():%Y%m%d_%H%M%S}.log"
    cores = ["--cores", str(a.cores)] if a.cores else []

    if a.mode == "geometry":
        banner("形状生成（01）", cfg, cfg["formations_to_run"], [GEOMETRY_DIR, ROOT / "results" / "geometry_images"])
        stop_if(run(["01_generate_geometry.py"]), "01")

    elif a.mode == "test":
        mesh = a.mesh or "coarse"
        tc = [case_id(f, mesh, u) for f, u in cfg["run"]["test_cases"]]
        banner("テスト計算（Step 6〜10）: REF01 → REF02 → Case A を1ケースずつ", cfg, tc, [CASES_DIR, CSV_DIR], mesh)
        if not (GEOMETRY_DIR / "REF01" / "reindeer_01.stl").exists():
            stop_if(run(["01_generate_geometry.py"]), "01")
        stop_if(run(["02_generate_cases.py", "--test", "--mesh", mesh] + cores), "02")
        # 仕様書25章の順序: REF01 のメッシュ→計算→抗力確認 → REF02・Case A
        for f, u in cfg["run"]["test_cases"]:
            cid = case_id(f, mesh, u)
            stop_if(run(["03_run_mesh.py", "--mesh-ids", f"{f}_{mesh}"] + cores), f"03 {f}")
            stop_if(run(["04_run_cfd.py", "--cases", cid] + cores), f"04 {cid}")
            stop_if(run(["05_collect_results.py", "--mesh", mesh]), "05")
        run(["06_plot_results.py", "--mesh", mesh])
        say("\n[次の手順] テスト結果（results/csv/summary_results.csv, convergence_report.csv）を確認し、"
            "問題がなければ --mode mesh-study と --mode phase1 --mesh medium --approve に進んでください。")

    elif a.mode in ("phase1", "mesh-study", "domain-study"):
        if a.mode == "phase1":
            mesh = a.mesh or "medium"
            cases = [case_id(f, mesh, u) for f in cfg["formations_to_run"] for u in cfg["flow"]["velocities_ms"]]
            gen = ["02_generate_cases.py", "--mesh", mesh]
            msh = ["03_run_mesh.py", "--mesh", mesh]
            cfd = ["04_run_cfd.py", "--mesh", mesh, "--all"]
        elif a.mode == "mesh-study":
            ms = cfg["mesh_study"]
            mesh = None
            cases = [case_id(f, lv, ms["velocity_ms"]) for f in ms["formations"] for lv in ms["levels"]]
            gen, msh, cfd = ["02_generate_cases.py", "--mesh-study"], ["03_run_mesh.py", "--mesh-study"], \
                ["04_run_cfd.py", "--mesh-study"]
        else:
            ds = cfg["domain_study"]
            mesh = ds["mesh"]
            cases = [case_id(ds["formation"], mesh, ds["velocity_ms"], s) for s in [1.0] + ds["scales"]]
            gen = ["02_generate_cases.py", "--domain-study"]
            msh = ["03_run_mesh.py", "--mesh-ids"] + [c.rsplit("_U", 1)[0] for c in cases]
            cfd = ["04_run_cfd.py", "--cases"] + cases
        banner(f"{a.mode} 計算", cfg, cases, [CASES_DIR, CSV_DIR], mesh)
        if a.mode == "phase1" and not a.approve:
            say("[INFO] 全ケースの本計算は、テスト計算結果の報告とユーザー承認の後に実行します（仕様書23章）。\n"
                "       承認済みであれば --approve を付けて再実行してください。今回は対象ケースの表示のみ行います。")
            stop_if(run(gen + cores + ["--dry-run"]), "02")
            return
        stop_if(run(gen + cores), "02")
        stop_if(run(msh + cores), "03")
        stop_if(run(cfd + cores + ["--on-error", cfg["run"]["on_error"]]), "04")
        run(["05_collect_results.py"])

    elif a.mode == "postprocess":
        banner("集計（05）とグラフ（06）", cfg, ["計算完了の全ケース"], [CSV_DIR, GRAPHS_DIR])
        stop_if(run(["05_collect_results.py"]), "05")
        stop_if(run(["06_plot_results.py"] + (["--mesh", a.mesh] if a.mesh else [])), "06")

    elif a.mode == "visualize":
        banner("流れ場の可視化（07）", cfg, ["計算完了のケース"], [FLOW_DIR])
        stop_if(run(["07_visualize_cfd.py"]), "07")
        if a.animate:
            stop_if(run(["08_make_animations.py"] + (["--mesh", a.mesh] if a.mesh else [])), "08")
    say(f"\n[DONE] ログ: {LOG}")


if __name__ == "__main__":
    main()
