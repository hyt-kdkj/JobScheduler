# V2VSimulator のジョブ定義

各ジョブは実行先の `~/workspace/V2VSimulator` を参照する。

| ディレクトリ | 協調特徴・重み | 自車の最新特徴 | CF 係数 |
|---|---|---|---:|
| `iuc_mix0/` | Compact 9d + 9d、phys(6,1) + bandpass(0.75, 0.20) | full 3d | 0.15 |
| `iuc_mix1/` | Compact 9d、phys(4,1) | full 3d | 0.20 |
| `iuc_mix2/` | MaxPool 18d、phys(4,1) | speed_only 1d | 0.15 |
| `iuc_mix3/` | MaxPool 18d、phys(4,1) | full 3d | 0.15 |
| `iuc_mix4/` | MaxPool 18d、phys(4,1)、純粋 TD | full 3d | 0 |
| `iuc_mix5/` | MaxPool 18d、13d MLP 重み、純粋 TD | full 3d | 0 |

6モデルとも λ=1.0、センシング特徴窓 300 ms、局所15次元、幅64/64。H120/U200 の混合学習は seed 42・300,000スロット。測定と描画は slot 299999・seed 10000、TR 37.885 v2・MCS 9、`expected_q_boltzmann`（p=1.0、top=0.5、T=0.01）。全バッチは `--path-layout v2` とスレッド制限を使用し、`glockenspiel` を指定する。

- `train.json` は学習 → U200 → H120 → U500 → H300 を `&&` で連結する。連続ジョブ内の高密度評価は `Propose` のみ。
- `evaluate_{low,high}_density.json` と `plot_{low,high}_density.json` は密度ごとに Urban → Highway の2ジョブ。描画は SPS、FHIR、IPMI_NO_SPS、Propose の保存済み測定を参照する。
- 低密度で比較し、高密度単独バッチや高密度を含む `train.json` の投入はユーザー判断で行う。必要に応じて `train.json` の先頭コマンドで学習し、低密度バッチで評価する。
- `baseline/` は現行 PHY の比較と10シード評価、`oracle/` は Oracle 評価、`analysis/` は補助分析。旧193/205を参照する分析バッチは履歴用で、実行には旧版ソースと対応チェックポイントが必要。
- 変更した定義は `python3 scheduler.py submit-batch <json> --dry-run` で確認する。複数バッチを投入する場合は `--queue-only` で登録してから `dispatch` を使う。
