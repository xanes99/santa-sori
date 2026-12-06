# templates/compressible（Phase 2 用・未作成）

Phase 2（圧縮性解析）は Phase 1 の結果報告後、ユーザーの承認を得てから着手します。
着手時は実行環境の `$FOAM_TUTORIALS/shockFluid` と `$FOAM_TUTORIALS/fluid` のチュートリアルを確認し、
ここに 0/（p, T, U, k, omega, nut, alphat）、constant/（physicalProperties, momentumTransport, thermophysicalTransport）、
system/（controlDict: solver shockFluid; fvSchemes, fvSolution）のテンプレートを追加します。
方針は docs/phase2_plan.md を参照。
