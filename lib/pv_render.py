"""ParaView（pvpython）用の流れ場画像出力スクリプト。07_visualize_cfd.py から呼び出す。

    pvpython lib/pv_render.py <case.foam> <出力フォルダ> <U∞[m/s]> <case_id> <json設定>

全隊形で同一のカメラ位置・縮尺・カラーバー範囲を使う（json 設定で固定値を渡す）。
※ ParaView 5.10〜5.12 の Python API を想定。作成環境に ParaView が無かったため未検証。
  うまく動かない画像は個別にスキップして続行する（標準出力に [SKIP] と表示）。
"""
import json
import sys

from paraview.simple import (OpenFOAMReader, Calculator, Slice, StreamTracer, ExtractBlock, Show, Hide,  # noqa
                             CreateView, ColorBy, GetColorTransferFunction, SaveScreenshot, Delete,
                             GetAnimationScene, MergeBlocks, PointLineSource)

foam, outdir, U, cid, opt = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4], json.loads(sys.argv[5])
W, H = opt.get("width", 1920), opt.get("height", 1080)

reader = OpenFOAMReader(FileName=foam)
avail = list(reader.GetProperty("MeshRegions").Available)
reader.MeshRegions = [r for r in avail if r == "internalMesh" or "reindeer" in r or "sleigh" in r]
reader.CellArrays = [a for a in ("U", "p", "vorticity", "k") if a in reader.CellArrays.Available]
scene = GetAnimationScene()
scene.UpdateAnimationUsingDataTimeSteps()
scene.AnimationTime = reader.TimestepValues[-1] if reader.TimestepValues else 0
reader.UpdatePipeline(scene.AnimationTime)

internal = ExtractBlock(Input=reader)
try:
    internal.Selectors = ["/Root/internalMesh"]
except Exception:
    internal.BlockIndices = [1]
bodies = ExtractBlock(Input=reader)
try:
    bodies.Selectors = ["/Root/boundary"]
except Exception:
    bodies.BlockIndices = [2]

# 無次元量: U/U∞、Cp（p は動圧形式 p/rho）、後流の速度欠損 1 - Ux/U∞
calc = Calculator(Input=internal, ResultArrayName="U_ratio", Function=f"mag(U)/{U}")
calc.AttributeType = "Cell Data"
cp = Calculator(Input=calc, ResultArrayName="Cp", Function=f"p/(0.5*{U}*{U})")
cp.AttributeType = "Cell Data"
defi = Calculator(Input=cp, ResultArrayName="deficit", Function=f"1-U_X/{U}")
defi.AttributeType = "Cell Data"

view = CreateView("RenderView")
view.ViewSize = [W, H]
view.OrientationAxesVisibility = 1
view.Background = [1, 1, 1]
try:
    view.UseColorPaletteForBackground = 0
except Exception:
    pass
view.CameraParallelProjection = 1


def set_camera(kind):
    c = opt["camera"][kind]
    view.CameraPosition = c["position"]
    view.CameraFocalPoint = c["focal"]
    view.CameraViewUp = c["up"]
    view.CameraParallelScale = c["scale"]


def color(disp, array, rng, cmap, title):
    ColorBy(disp, ("CELLS", array))
    lut = GetColorTransferFunction(array)
    lut.ApplyPreset(cmap, True)
    lut.RescaleTransferFunction(rng[0], rng[1])
    lut.AutomaticRescaleRangeMode = "Never"
    disp.SetScalarBarVisibility(view, True)
    bar = lut.GetScalarBar(view) if hasattr(lut, "GetScalarBar") else None
    if bar is not None:
        bar.Title = title
        bar.ComponentTitle = ""


def shot(name):
    SaveScreenshot(f"{outdir}/{cid}_{name}.png", view, ImageResolution=[W, H])
    print(f"[OK] {cid}_{name}.png")


def slice_image(normal, origin, array, rng, cmap, title, cam, name):
    s = Slice(Input=defi)
    s.SliceType = "Plane"
    s.SliceType.Origin = origin
    s.SliceType.Normal = normal
    d = Show(s, view)
    color(d, array, rng, cmap, title)
    b = Show(bodies, view)
    b.DiffuseColor = [0.35, 0.25, 0.15]
    set_camera(cam)
    shot(name)
    Hide(s, view)
    Hide(bodies, view)
    Delete(s)


jobs = [
    ("z", [0, 0, 1], [0, 0, 1e-3], "U_ratio", opt["umag_range"], "Turbo", "U/U_inf", "top", "top_z0_U_ratio"),
    ("y", [0, 1, 0], [0, 1e-3, 0], "U_ratio", opt["umag_range"], "Turbo", "U/U_inf", "side", "side_y0_U_ratio"),
    ("z", [0, 0, 1], [0, 0, 1e-3], "Cp", opt["cp_range"], "Cool to Warm", "Cp", "top", "top_z0_Cp"),
    ("z", [0, 0, 1], [0, 0, 1e-3], "deficit", [0, 0.6], "Inferno (matplotlib)", "1-Ux/U_inf", "top", "top_z0_wake_deficit"),
]
if "vorticity" in reader.CellArrays:
    jobs.append(("z", [0, 0, 1], [0, 0, 1e-3], "vorticity", opt["vorticity_range"], "Cool to Warm",
                 "vorticity", "top", "top_z0_vorticity"))
for j in jobs:
    try:
        slice_image(j[1], j[2], j[3], j[4], j[5], j[6], j[7], j[8])
    except Exception as e:  # 1枚失敗しても続行
        print(f"[SKIP] {j[8]}: {e}")

# 物体表面の圧力分布
try:
    surf = Calculator(Input=bodies, ResultArrayName="Cp", Function=f"p/(0.5*{U}*{U})")
    surf.AttributeType = "Cell Data"
    d = Show(surf, view)
    color(d, "Cp", opt["cp_range"], "Cool to Warm", "Cp (surface)")
    set_camera("iso")
    shot("surface_Cp")
    Hide(surf, view)
except Exception as e:
    print(f"[SKIP] surface_Cp: {e}")

# 流線（隊形前方の線上から放出）
try:
    merged = MergeBlocks(Input=calc)
    st = StreamTracer(Input=merged, SeedType="Line")
    seed = opt["stream_seed"]
    st.SeedType.Point1 = seed["p1"]
    st.SeedType.Point2 = seed["p2"]
    st.SeedType.Resolution = seed["n"]
    st.Vectors = ["CELLS", "U"]
    st.MaximumStreamlineLength = seed["length"]
    d = Show(st, view)
    ColorBy(d, ("POINTS", "U_ratio"))
    lut = GetColorTransferFunction("U_ratio")
    lut.RescaleTransferFunction(*opt["umag_range"])
    b = Show(bodies, view)
    b.DiffuseColor = [0.35, 0.25, 0.15]
    set_camera("iso")
    shot("streamlines")
except Exception as e:
    print(f"[SKIP] streamlines: {e}")
