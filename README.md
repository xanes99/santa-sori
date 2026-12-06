# santa_reindeer_cfd_v1 — サンタクロースのトナカイ隊形最適化 CFD プロジェクト

## 1. プロジェクトの目的

サンタクロースのソリを牽引する8頭のトナカイについて、どの隊形が最も空気抵抗が小さいかを CFD（OpenFOAM）で比較します。最終目的は「静止から所定速度まで加速するのに必要なエネルギーが最小の隊形」を求めることで、今回（Phase 1）はその入力となる**隊形別・速度別の準定常抗力**を求めます。

- 対象：6隊形（A 従来型・B 縦一列・C 横一列・D 4×2・E V字・F 千鳥）＋基準2ケース（REF01 トナカイ1頭、REF02 ソリのみ）
- 速度：10・30・60 m/s（計24ケース）
- 解析：非圧縮性・定常RANS（k-ω SST）、OpenFOAM Foundation v13
- 本解析は回転楕円体8個と直方体1個による**簡略空力モデル**で、実在のトナカイの飛行性能を予測するものではありません。仮定・方程式・制約は [docs/technical_notes.md](docs/technical_notes.md)。
- **テスト計算（Step 1〜10）の報告**：[docs/test_report.md](docs/test_report.md)。Claude の作業環境（OpenFOAM 13）で実行した REF01・REF02・Case A（30 m/s, coarse）の結果は `docs/cloud_test_results/` にあります。

## 0. GitHub Actions で計算する（推奨）

このリポジトリは、GitHub の無料実行環境（公開リポジトリ：4 vCPU・16 GB）で全ケースを並列計算できます。

1. **Actions** タブ → **CFD Phase 1** → **Run workflow**
2. mode を選ぶ：まず `test`（3ケース）、確認後に `phase1`（24ケース）
3. 終わったら実行ページ下部の **Artifacts** から `results-…` をダウンロード

詳しい手順は [docs/github_guide.md](docs/github_guide.md)。お手元の WSL で計算する場合は、以下の 2〜15 章の手順のとおりです。

## 2. 必要な環境

| 項目 | 内容 |
|---|---|
| OS | Windows 11 + WSL2 Ubuntu（22.04 / 24.04） |
| CFD | OpenFOAM Foundation **v13**（OpenCFD版 v2xxx とは辞書形式が異なるため不可） |
| Python | 3.10 以上。numpy, pandas, scipy, matplotlib, trimesh, tqdm |
| 任意 | ParaView（pvpython があれば 07 で自動画像出力）、ffmpeg（08 の mp4 出力）、日本語フォント |

PC の目安：4コア以上・メモリ 16 GB。medium 24ケースは数十時間かかる可能性があります（10章）。

## 3. インストール手順

システム環境は変更しません。不足しているものだけを、ご自身の判断で導入してください。

```bash
# 環境確認（OpenFOAM バージョン・CPU/メモリ・Python ライブラリ・ffmpeg・フォント）
bash check_environment.sh

# Python ライブラリ（仮想環境に入れる例）
python3 -m venv ~/venv-santa
source ~/venv-santa/bin/activate
pip install -r requirements.txt

# 任意
sudo apt install ffmpeg            # 動画を mp4 で出力
sudo apt install fonts-noto-cjk    # 図の日本語（無ければ Windows のメイリオを自動使用、それも無ければ英語表記）
```

OpenFOAM v13 が未導入の場合（公式手順）：
```bash
sudo sh -c "wget -O - https://dl.openfoam.org/gpg.key > /etc/apt/trusted.gpg.d/openfoam.asc"
sudo add-apt-repository http://dl.openfoam.org/ubuntu
sudo apt update && sudo apt install openfoam13
```

## 4. OpenFOAM 環境の読み込み

```bash
source /opt/openfoam13/etc/bashrc
foamVersion                 # → OpenFOAM-13 と表示されることを確認
```
毎回読み込む場合は `~/.bashrc` の末尾に上の `source` 行を追記します。bashrc の場所が異なる場合は `config.json` の `openfoam.bashrc` を変更してください（スクリプトは環境未読込のときだけこれを使います）。

## 5. WSL での実行方法

計算は **WSL の Linux 側（例：`~/santa_reindeer_cfd_v1`）** に置いて実行してください。`/mnt/c/...` 上は I/O が遅く、スクリプトも警告を出します。

```bash
# GitHub から取得（または Windows でダウンロードした zip を Linux 側へ展開）
cd ~ && git clone https://github.com/<ユーザー名>/santa-reindeer-cfd.git santa_reindeer_cfd_v1
cd ~/santa_reindeer_cfd_v1
source /opt/openfoam13/etc/bashrc
```
結果を Windows で見るときは、エクスプローラーのアドレス欄に `\\wsl$\Ubuntu\home\<ユーザー名>\santa_reindeer_cfd_v1` と入力します。

## 6. 各プログラムの役割

| ファイル | 役割 |
|---|---|
| `config.json` | すべての設定（寸法・質量・隊形座標・大気・速度・Mach・領域・STL分割数・メッシュ水準・乱流条件・反復数・収束判定・コア数・グラフ設定） |
| `01_generate_geometry.py` | 楕円体・直方体の STL 生成、隊形座標計算、健全性チェック、座標 CSV、上面図/側面図/斜視図 |
| `02_generate_cases.py` | `templates/` から OpenFOAM ケース（0/, constant/, system/、blockMesh・snappyHexMesh・surfaceFeatures・forces・並列設定）を生成 |
| `03_run_mesh.py` | surfaceFeatures → blockMesh → snappyHexMesh → checkMesh。終了コード・メッシュ品質を確認し、重大な問題があれば停止 |
| `04_run_cfd.py` | foamRun（incompressibleFluid）を実行。指定ケース/速度/全ケース、並列、再開、完了済みスキップ、時間記録、進捗表示 |
| `05_collect_results.py` | postProcessing から抗力・揚力を集計し、収束判定と CSV を出力 |
| `06_plot_results.py` | 9種類のグラフ（PNG 1920×1080 と SVG） |
| `07_visualize_cfd.py` | 流れ場画像（Matplotlib 常時、pvpython があれば ParaView でも） |
| `08_make_animations.py` | （任意・追加機能）YouTube 用アニメーション |
| `run_all.py` | 一括実行（geometry / test / phase1 / mesh-study / domain-study / postprocess / visualize） |
| `.github/workflows/cfd.yml` | GitHub Actions の実行設定（ケース一覧 → 1ケース1ジョブで計算 → 集計） |
| `ci/` | GitHub Actions 用の補助スクリプト（ケース一覧作成・1ケース実行・結果の軽量化・要約表示） |
| `Allrun` / `Allclean` | テスト計算の一括実行 / 生成物の削除（対象を表示して確認後に削除） |
| `templates/incompressible/` | OpenFOAM v13 辞書のテンプレート（`@@名前@@` を 02 が置換） |
| `lib/` | 共通処理（設定・座標・OpenFOAM 実行・出力読込・収束判定・描画） |
| `tests/make_dummy_results.py` | 05〜08 の動作確認用ダミー出力（物理的に無意味。図に DUMMY DATA の透かし。実プロジェクトとは別のコピーで使用） |
| `docs/` | 技術資料・テスト報告・Phase 2 方針 |

## 7. 実行順序

```bash
python3 run_all.py --mode geometry                  # Step 3：形状生成 → results/geometry_images を確認（Step 4）
python3 run_all.py --mode test                      # Step 5〜10：REF01 → REF02 → Case A（30 m/s, coarse）
#   ここでテスト結果（results/csv/summary_results.csv, convergence_report.csv, graphs/08_convergence）を確認
python3 run_all.py --mode mesh-study                # Step 11：REF01・Case A の 30 m/s を coarse/medium/fine
python3 run_all.py --mode phase1 --mesh medium --approve    # Step 12：承認後に全24ケース
python3 run_all.py --mode postprocess               # Step 13：集計・グラフ
python3 run_all.py --mode visualize [--animate]     # Step 13：流れ場画像（＋動画）
python3 run_all.py --mode domain-study              # 任意：領域依存性
```
個別に実行する場合は各スクリプトの `--help` を参照してください。中断した計算は**同じコマンドを再実行すると最新の反復から再開**し、完了済みのメッシュ・ケースはスキップします。

## 8. パラメータの変更方法

すべて `config.json` で変更します（プログラム内に直接書いていません）。主な項目：

- 隊形の追加・変更：`formations` に座標 `[[x, y], ...]` を追加し、`formations_to_run` に名前を加える
- 速度：`flow.velocities_ms`、テスト対象：`run.test_cases`
- 並列数：`run.n_cores`（論理CPU数を超える指定は自動で制限。メモリ不足の警告あり）
- 反復回数：`run.max_iterations`（収束判定の 500 反復窓より十分大きく）
- 収束判定：`convergence`、グラフの色・サイズ：`graphs`

設定を変えたら `02_generate_cases.py --update-dicts`（既存ケースの辞書を再生成。計算結果は保持）。メッシュ設定を変えた場合は、該当メッシュを `Allclean` などで退避・削除してから 03 を再実行します。

## 9. 隊形の座標定義

座標系：+X＝空気の流れ（抗力の正方向）、+Y＝左右、+Z＝上（揚力の正方向）。トナカイの先頭側が X の小さい側。全物体の中心高さ Z=0。ソリ中心 X = xmax + 5.5 m（xmax＝トナカイの最大中心X）。

| 隊形 | トナカイ中心 (X, Y) [m] |
|---|---|
| A 従来型 | X=0,3,6,9 × Y=±0.75 |
| B 縦一列 | X=0,3,…,21、Y=0 |
| C 横一列 | X=0、Y=±0.75, ±2.25, ±3.75, ±5.25 |
| D 4×2 | X=0,3 × Y=±0.75, ±2.25 |
| E V字 | (0,±0.75) (3,±2.25) (6,±3.75) (9,±5.25) |
| F 千鳥 | 左 X=0,3,6,9・Y=−0.75 ／ 右 X=1.5,4.5,7.5,10.5・Y=+0.75 |
| REF01 | (0, 0) の1頭のみ |
| REF02 | ソリのみ（中心 X=0） |

トナカイの番号 reindeer_01〜08 は「先頭（X小）→後方、同じXでは左（Y小）→右」の順です。座標一覧は `geometry/coordinates_all.csv`。

## 10. メッシュ設定方法

`config.json` の `mesh.levels` に coarse（動作確認）/ medium（本計算）/ fine（依存性確認）を定義しています。レベル n のセル寸法は 1.0/2ⁿ m です。

- `surface_reindeer` / `surface_sleigh`：表面の最小・最大レベル
- `near_body_distance`・`near_body_level`：物体から一定距離内（トナカイ間の隙間を含む）の細分化
- `formation_box_level` / `wake_box_level`：隊形内部・後流の細分化（範囲は隊形ごとに自動生成）
- `feature_level`：ソリの稜線
- `n_layers`・`mesh.layers`：境界層（壁関数用）

checkMesh の結果は `cases/phase1/_meshes/<名前>/logs/log.checkMesh` と `results/mesh_validation/` に保存されます。負体積・トポロジー異常・物体パッチの欠落・非直交性 > 80°・skewness > 8 の場合は CFD を開始しません。

**セル数について**：背景メッシュだけで約14.4万セル（120×40×30）あるため、coarse でも仕様の目安（10〜30万）を超えることがあります。実測値はテスト報告（docs/test_report.md）を参照し、必要に応じてレベルを調整してください。

## 11. CFD 計算条件

非圧縮性・定常RANS、k-ω SST、ρ=1.225 kg/m³、ν=1.48×10⁻⁵ m²/s、T=288.15 K、重力なし、物体表面 no-slip（壁関数）、迎角0°、+X方向に流入。流入乱流強度1%、長さスケール0.1 m から k・ω を算出。側面・上下面は遠方境界（freestream 系）。詳細は [docs/technical_notes.md](docs/technical_notes.md)。

## 12. 結果の確認方法

| 出力 | 内容 |
|---|---|
| `results/csv/summary_results.csv` | ケースごとの総抗力・内訳・揚力・CdA・動力・低減率・収束状態・計算時間 |
| `results/csv/individual_forces.csv` | 物体ごとの抗力・揚力・圧力/粘性成分 |
| `results/csv/convergence_report.csv` | 収束判定の詳細と理由（残差・連続の式・抗力の変動） |
| `results/csv/drag_reduction.csv` | 低減率 R（干渉なし基準）と R_traditional（Case A 基準） |
| `results/csv/acceleration_input.csv` | 次フェーズ用 |
| `results/csv/mesh_dependency.csv`、`domain_study.csv`、`yplus_summary.csv`、`run_times.csv` | 検証用 |
| `results/graphs/` | 01〜09 のグラフ（PNG・SVG） |
| `results/flow_images/` | 断面の U/U∞・Cp・速度欠損・渦度 |

**未収束ケース（convergence_status が converged 以外）は正常な結果として扱わず**、比較グラフと低減率から除外されます。

## 13. ParaView での可視化方法

pvpython が使える場合は `07_visualize_cfd.py` が自動で画像を出力します（`results/flow_images/paraview/`）。手動で見る場合：

1. ParaView（Windows 版で可）で `cases/phase1/<ケース名>/case.foam` を開く（WSL 内のファイルは `\\wsl$\Ubuntu\home\...` から）
2. Properties の **Mesh Regions** で `internalMesh` と物体パッチ（`patch/reindeer_*`、`patch/sleigh`）を選び、Apply
3. ツールバーの時刻を最終時刻にする
4. 流速：Filters → **Slice**（Normal = 0,0,1、Origin = 0,0,0）→ Coloring を `U` の Magnitude に。無次元表示は **Calculator** で `mag(U)/30`（30 は流入速度）
5. 圧力：`p` は動圧形式（p/ρ）。Cp は Calculator で `p/(0.5*30*30)`
6. 流線：Filters → **Stream Tracer**（Seed Type = Line、隊形の前方 X=−3 に Y 方向の線）
7. 全隊形で同じ見え方にするには、カメラ位置を **Camera → Save/Load** で保存・再利用し、カラーバー範囲を固定（例：U/U∞ は 0〜1.3）

## 14. エラー発生時の対処方法

| 症状 | 対処 |
|---|---|
| `OpenFOAM バージョン ... v13 が必要` | `source /opt/openfoam13/etc/bashrc`。OpenCFD版（v2xxx）は不可 |
| 03 で snappyHexMesh が NG | `cases/phase1/_meshes/<名前>/logs/log.snappyHexMesh` の末尾を確認。並列で失敗する場合は `03_run_mesh.py --serial` |
| checkMesh で重大エラー | `mesh.levels` の `n_layers` を減らす／`add_layers: false` で切り分け。非直交性が高い場合は層の `first_layer_thickness_rel` を大きく |
| foamRun が発散（FOAM FATAL、Floating point exception） | `templates/incompressible/system/fvSolution` の relaxationFactors を下げる（U 0.7、k/ω 0.3）→ `02 --update-dicts` → 該当ケースを削除して再計算 |
| 計算が途中で止まった | 同じ 04 のコマンドを再実行すると最新反復から再開 |
| 収束判定 not_converged | `convergence_report.csv` の理由を確認。反復不足なら `run.max_iterations` を増やして `02 --update-dicts` → 04 再実行（続きから計算） |
| oscillating | 定常解として扱わない。非定常RANS（`ddtSchemes Euler`, `PIMPLE`）への変更を検討 |
| メモリ不足 | `run.n_cores` を減らす、メッシュ水準を下げる |
| 図の日本語が□になる | `sudo apt install fonts-noto-cjk` |

## 15. 次フェーズへのデータ受け渡し方法

`results/csv/acceleration_input.csv`（列：formation, velocity_ms, drag_total_N, CdA_m2, air_density, total_mass_kg, convergence_status, data_type, mesh_level）を読み込みます。

- `data_type = CFD` の行が CFD 計算値（10・30・60 m/s）。`physical_boundary_condition` の行（0 m/s・0 N）は物理的境界条件で CFD 値ではありません。
- `convergence_status = converged` の行のみ使用してください。
- 次フェーズの運動方程式 M·dv/dt = F_thrust(v) − D_total(v)。D_total(v) は CdA(v) を補間して ½ρ·CdA·v² で与える方法を推奨（docs/technical_notes.md 7章）。

## 16. Phase 2（圧縮性）

未実装・自動実行しません。Phase 1 の結果報告後、承認を得て着手します。方針は [docs/phase2_plan.md](docs/phase2_plan.md)。
