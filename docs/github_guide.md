# GitHub（公開リポジトリ）で計算する手順

GitHub Actions の無料の実行環境（公開リポジトリでは 4 vCPU・16 GB）で、1ケース1台ずつ、最大20台を同時に使って計算します。お手元の PC は使いません。

## 全体の流れ

1. 公開リポジトリを作る
2. このフォルダの中身をアップロード
3. Actions タブで **test**（3ケース）を実行 → 結果を確認
4. 問題なければ **phase1**（24ケース）を実行
5. 実行ページの Artifacts から結果（CSV・グラフ・画像）をダウンロード

---

## 1. リポジトリを作る

1. GitHub にログインし、右上の **＋ → New repository**
2. Repository name：例 `santa-reindeer-cfd`
3. **Public** を選ぶ（Private だと実行環境が 2 vCPU になり、無料枠も足りません）
4. 「Add a README file」などのチェックは**付けない**
5. **Create repository**

公開リポジトリは、コード・計算ログ・結果を誰でも閲覧できます。個人情報や他人の素材を含めないでください（このフォルダには含まれていません）。

## 2. ファイルをアップロードする

### 方法A：ブラウザでアップロード（簡単）

1. zip を Windows で展開し、`santa_reindeer_cfd_v1` フォルダを開く
2. 作ったリポジトリのページで **uploading an existing file** のリンク（または Add file → Upload files）をクリック
3. フォルダの**中身をすべて選択（Ctrl+A）**してブラウザにドラッグ＆ドロップ
   - `.github` フォルダと `.gitignore` も含めてください（計算の設定が入っています）
4. 下の **Commit changes** をクリック
5. リポジトリのトップに `.github/workflows/cfd.yml` があることを確認
   - 無い場合：**Add file → Create new file** で、ファイル名に `.github/workflows/cfd.yml` と入力し、zip 内の同名ファイルの中身を貼り付けて Commit

### 方法B：WSL から git で送る

```bash
cd ~/santa_reindeer_cfd_v1
git init -b main
git add .
git commit -m "santa_reindeer_cfd_v1"
git remote add origin https://github.com/<ユーザー名>/santa-reindeer-cfd.git
git push -u origin main
```
パスワードの代わりに GitHub の Personal access token（Settings → Developer settings → Tokens）を入力します。`gh auth login`（GitHub CLI）でも構いません。

## 3. テスト計算（3ケース）を実行する

1. リポジトリの **Actions** タブを開く
2. 左の一覧から **CFD Phase 1** を選ぶ
3. 右の **Run workflow** ▼ をクリックし、次を選んで **Run workflow**
   - mode：`test`
   - mesh：`auto`（test では coarse）
4. 少し待つと実行が一覧に出ます。クリックすると進行状況が見られます
   - `ケース一覧の作成` → 3つのケース（REF01 / REF02 / Case A）が**同時に**計算 → `集計・グラフ・流れ場画像`
   - 所要時間の目安：OpenFOAM のインストールに数分、計算は各 10〜30 分程度

### 結果の見方

- 実行ページの **Summary** に、総抗力・CdA・収束状態の表が表示されます
- ページ下部の **Artifacts**
  - `results-test-run◯`：CSV・グラフ・流れ場画像（zip）← これが本体
  - `case-◯◯`：各ケースのログ・抗力データ（失敗時の原因調査用）
- Artifacts の保存期間は、results が 90 日、case が 30 日です。早めにダウンロードしてください

### クラウドでのテスト結果との比較

Claude の作業環境で計算した値（docs/test_report.md）と比べてください。CPU の違いによるごく小さな差を除き、ほぼ一致するはずです。

| ケース | 総抗力（クラウド） |
|---|---|
| REF01_coarse_U030 | 15.60 N |
| REF02_coarse_U030 | 688.6 N |
| A_traditional_coarse_U030 | 765.4 N |

## 4. 本計算（24ケース）を実行する

テスト結果を確認したら、同じ手順で mode を選んで実行します。

| mode | 内容 | ジョブ数 | 目安 |
|---|---|---|---|
| `phase1` | 全8ケース × 10・30・60 m/s（mesh は auto=medium） | 24 | 20 台ずつ並列。全体で数時間程度の見込み |
| `mesh-study` | REF01・Case A の 30 m/s を coarse / medium / fine | 6 | fine は 6 時間の上限を超える可能性あり（下記） |
| `domain-study` | Case A の計算領域を 1.5 倍に広げて比較 | 2 | coarse |
| `custom` | 隊形・速度・メッシュを指定 | 指定次第 | formations / velocities 欄に空白区切りで入力 |

- **animate** にチェックを入れると、medium・30 m/s の6隊形が揃っている場合に YouTube 用の動画（08）も作ります
- 時間はすべて推定です。test の実測時間を見て判断してください

### 6時間の上限について

GitHub のジョブは1つあたり最長6時間です。この設定では 5.3 時間で計算を止め、途中までのデータを保存します。止まったケースは「未完了」として集計から除外されます（正常な結果としては扱いません）。fine メッシュがこれに当たる場合は、そのケースだけお手元の PC（WSL）で計算してください。

## 5. 設定を変えて再計算する

`config.json`（速度・反復回数・メッシュ水準・収束判定など）を GitHub 上で直接編集できます。

1. リポジトリで `config.json` を開き、鉛筆アイコン（Edit）
2. 変更して **Commit changes**
3. Actions から再度 Run workflow

毎回まっさらな環境で計算し直すので、古い結果が混ざることはありません。

## 6. うまくいかないとき

| 症状 | 対処 |
|---|---|
| Actions タブに CFD Phase 1 が出ない | `.github/workflows/cfd.yml` が正しい場所にあるか確認 |
| 「OpenFOAM 13 のインストール」で失敗 | 配布サーバーの一時的な不調の可能性。実行ページの **Re-run failed jobs** |
| ケースのジョブが赤（失敗） | そのジョブのログで、赤い行の直前を確認。`case-◯◯` Artifact の logs/ にも OpenFOAM のログがあります |
| 収束判定 not_converged | Summary の理由を確認。反復不足なら `config.json` の `run.max_iterations` を増やして再実行 |
| 集計に一部のケースが無い | 失敗・時間切れ・未収束のケースは除外されます。Summary の下の表を確認 |

## 補足

- 計算は手動で開始したときだけ動きます（ファイルを更新しても自動では動きません）。開始操作が「本計算の承認」に当たります
- 公開リポジトリの標準ランナーの利用は無料です（2026年12月時点の GitHub の案内による）
- お手元の WSL でも同じプログラムをそのまま実行できます（README の手順）
