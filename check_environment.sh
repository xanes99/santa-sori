#!/bin/bash
# 実行環境の確認（システムは変更しません）。WSL2 Ubuntu で実行してください。
echo "== OS"; grep PRETTY_NAME /etc/os-release; uname -r
echo "== CPU / メモリ"; echo "論理CPU: $(nproc)"; free -h | head -2
echo "== 作業場所"; pwd
case "$(pwd)" in /mnt/*) echo "[WARN] Windows側ファイルシステム上です。~/ 以下（Linux側）での実行を推奨します。";; esac
echo "== OpenFOAM"
if [ -z "$WM_PROJECT_VERSION" ] && [ -f /opt/openfoam13/etc/bashrc ]; then source /opt/openfoam13/etc/bashrc; fi
echo "WM_PROJECT=$WM_PROJECT  WM_PROJECT_VERSION=$WM_PROJECT_VERSION"
for c in foamRun blockMesh snappyHexMesh surfaceFeatures checkMesh decomposePar reconstructPar potentialFoam mpirun; do
  printf "  %-16s %s\n" "$c" "$(command -v $c || echo '見つかりません')"
done
case "$WM_PROJECT_VERSION" in 13*) echo "[OK] OpenFOAM Foundation v13";; *) echo "[NG] v13 ではありません（Foundation版 v13 が必要）";; esac
echo "== Python"; python3 --version
python3 - <<'PY'
import importlib
miss = []
for m in ["numpy", "pandas", "scipy", "matplotlib", "trimesh", "tqdm"]:
    try:
        mod = importlib.import_module(m); print(f"  {m:10s} {getattr(mod, '__version__', '')}")
    except ImportError:
        miss.append(m); print(f"  {m:10s} 見つかりません")
if miss:
    print("\n[INFO] 不足ライブラリのインストール例（どちらか一方）:")
    print("  python3 -m venv ~/venv-santa && source ~/venv-santa/bin/activate && pip install -r requirements.txt")
    print("  sudo apt install python3-numpy python3-pandas python3-scipy python3-matplotlib python3-tqdm  （trimeshはpip）")
PY
echo "== 動画・フォント（任意）"
command -v ffmpeg >/dev/null && echo "  ffmpeg: OK" || echo "  ffmpeg: なし → mp4にするには sudo apt install ffmpeg（無ければGIF）"
fc-list :lang=ja 2>/dev/null | head -1 | grep -q . && echo "  日本語フォント: OK" || \
  { ls /mnt/c/Windows/Fonts/meiryo.ttc >/dev/null 2>&1 && echo "  日本語フォント: Windowsのメイリオを使用" || echo "  日本語フォント: なし → sudo apt install fonts-noto-cjk（無ければ英語ラベル）"; }
