# V2VSimulator のジョブ定義

このディレクトリの実行プロジェクトは `V2VSimulator` です。各 SSH 先で `~/workspace/V2VSimulator` のソースと必要なモデルを参照します。

---

## 運用ルール・命名規則（厳守）

### 1. 低密度・高密度バッチの同時作成ポリシー
- 新規手法や新規推論条件の評価・描画バッチを作成する際は、**低密度（Highway 120 / Urban 200：`*_low_density.json`）と同時に、高密度（Highway 300 / Urban 500：`*_high_density.json`）のバッチもセットで作成する**。
- 実際の投入タイミングは、計算リソース状況や低密度結果の確認状況に応じて選択する。

### 2. ディレクトリ構成とファイル命名規則
- **ディレクトリ = 実験系統（トラック）**：1 実験系統ごとに 1 フォルダを切る（ファイル名にフォルダ名の重複接頭辞は付けない）。
- **密度分離**：`evaluate` と `plot` は必ず **低密度（`low_density`）と高密度（`high_density`）** で別ファイルに分ける（Highway と Urban は同一ファイルにまとめる）。
- **投入順**：同一バッチ内では Urban を Highway より先に定義する。GPU の空き状況に応じて両シナリオが並行実行される。
- 各フォルダ内のファイル名は次の統一形式とする：
  - 学習：`train.json`
  - 評価：`evaluate[_<variant>]_{low,high}_density.json`
  - 描画：`plot[_<variant>]_{low,high}_density.json`（対応する `evaluate_*.json` と 1 対 1 で同名対応）

---

## ディレクトリ一覧

| ディレクトリ | 条件 | バッチ |
|---|---|---|
| `baseline/` | SPS・IPMI、H120/U200 と H300/U500（既定 TR 36.885、5G NR 伝搬 `tr37885`、および新標準 **MCS 9 (QPSK, TBS 389 B) + TR 37.885 v2 + 1,100 ms + `[1, RRI]`** ベースライン） | `evaluate_low_density.json`、`evaluate_high_density.json`、`evaluate_tr37885_low_density.json`、`evaluate_tr37885_high_density.json`、`evaluate_mcs9_low_density.json`（4 ジョブ）、`evaluate_mcs9_high_density.json`（4 ジョブ） |
| `iuc_mix/` | **新提案モデル（単一モデル H120+U200 50:50 混合学習）**（TR 37.885 v2・**MCS 9 (QPSK, 20 PRB, TBS 389 B)**・1,100 ms 窓・選択窓 `[1, RRI]`・LTE 型 20% 候補・CAM 2 bit×200 CSR 協調復号マップ 50 B・8 方角 One-hot 軽量 MLP・`local_coop` 2 本柱 Masked Residual Gated Fusion［LSTM/環境要約なし］；H120/U200 と H300/U500、slot 299999・`expected_q_boltzmann`（基準 `p=1.0, T=0.01, top=50%`。完了済みの低密度スイープは下記の 4 条件）） | `train.json`（1 ジョブ）、`evaluate_{low,high}_density.json`（各 2 ジョブ）、`plot_{low,high}_density.json`（各 2 ジョブ）、`evaluate_fixed_hold08_{low,high}_density.json`・`plot_fixed_hold08_{low,high}_density.json`（各 2 ジョブ）、`evaluate_fixed_hold08_top50_{low,high}_density.json`・`plot_fixed_hold08_top50_{low,high}_density.json`（各 2 ジョブ）、`evaluate_fixed_hold08_argmax_{low,high}_density.json`・`plot_fixed_hold08_argmax_{low,high}_density.json`（各 2 ジョブ） |
| `iuc_mix2/` | 独立した `--method iuc_mix2`。MCS 9・H120+U200 混合学習、協調履歴 100 ms。slot 299999・`expected_q_boltzmann`（`p=1.0, T=0.01, top=50%`）で SPS/IPMI と比較（高密度バッチはユーザー指示により先行定義、低密度確認後に実行） | `train.json`（1 件）、`evaluate_{low,high}_density.json`・`plot_{low,high}_density.json`（各 2 件、Urban → Highway） |
| `iuc_mix3/` | 独立した `--method iuc_mix3`。MCS 9・H120+U200 混合学習、協調履歴 500 ms。slot 299999・`expected_q_boltzmann`（`p=1.0, T=0.01, top=50%`）で SPS/IPMI と比較（高密度バッチはユーザー指示により先行定義、低密度確認後に実行） | `train.json`（1 件）、`evaluate_{low,high}_density.json`・`plot_{low,high}_density.json`（各 2 件、Urban → Highway） |
| `iuc_mix4/` | MCS 9・協調履歴 1,000 ms・50 B。`iuc_mix` から自車使用中サブチャネルを `11 = SUCCESS` 符号化する点のみ追加（旧残差干渉 RSSI 判定・有界集約は削除）。H120+U200 混合学習後、slot 299999・`expected_q_boltzmann`（`p=1.0, T=0.01, top=50%`）で比較 | `train.json`（1 件）、`evaluate_{low,high}_density.json`・`plot_{low,high}_density.json`（各 2 件、Urban → Highway。高密度は先行定義） |
| `iuc_mix5/` | 独立した `--method iuc_mix5`。MCS 9・協調履歴 1,000 ms・50 B。`iuc_mix` にアイデア 3（候補集合内の最新 S-RSSI 線形 `[0, 1]` 密度不変スケール化、入力 37 次元）を追加。H120+U200 混合学習後、slot 299999・`expected_q_boltzmann`（`p=1.0, T=0.01, top=50%`）で比較 | `train.json`（1 件）、`evaluate_{low,high}_density.json`・`plot_{low,high}_density.json`（各 2 件、Urban → Highway） |
| `ego_rsrp/` | 旧 TR 36.885 参照系統（自車基準 6 セクタ・復号 RSRP 時系列、H120/U200 ＋ 選抜 H300/U500；`expected_q` 選抜 `p0.9_top{1.0,0.5}`） | `train.json`、`evaluate_{low,high}_density.json`、`plot_{low,high}_density.json`、`evaluate_expected_q_{low,high}_density.json`、`plot_expected_q_{low,high}_density.json` |
| `uni_mix/` | 単一統合モデル（TR 37.885・固定メートル `ego6_m4`・81 次元ピュア無線観測・物理アンカー撤廃・H120+U200 50:50 混合学習；0-byte 低密度全 3 スロット＋選抜高密度 `239999`/`269999`） | `train.json`（2 ジョブ）、`evaluate_{low,high}_density.json`（6 / 4 ジョブ）、`plot_{low,high}_density.json`（6 / 4 ジョブ） |
| `uni_mix3/` | 旧プロファイル参照モデル（TR 37.885 v1、1 秒標準窓・固定メートル `ego6_c3`、H120+U200 50:50）。既定 `T=0.03, p=0.9`、`T=0.01, p=1.0`、**旧チャネル 0-byte 首位 `expected_q_boltzmann [p=1.0, T=0.01, top=50]`**（4 条件平均 `+1.84 pp`）、Gate 0 低密度診断（※新本命 `iuc_mix` + MCS 14 へ移行予定、参照保全） | `train.json`（2 ジョブ）、`evaluate_{low,high}_density.json`（12 / 4 ジョブ）、`plot_{low,high}_density.json`（12 / 4 ジョブ）、`evaluate_t001_{low,high}_density.json`（4 / 4 ジョブ）、`plot_t001_{low,high}_density.json`（4 / 4 ジョブ）、`evaluate_expq_boltz_top50_{low,high}_density.json`（2 / 2 ジョブ）、`plot_expq_boltz_top50_{low,high}_density.json`（2 / 2 ジョブ）、`evaluate_ceiling_t001_low_density.json`（2 ジョブ） |

### `iuc_mix` 低密度推論スイープ（完了）

- 評価・描画はそれぞれ `(p, T) = (0.95, 0.01), (0.90, 0.01), (1.00, 0.02), (0.95, 0.02)` を U200 / H120 で実行した。描画バッチ ID は `52c5f8c91d274ae2b4d10846d7bba6ba`。
- `evaluate_low_density.json`・`plot_low_density.json` の基準 `p=1.00, T=0.01` が両シナリオで PRR 首位。スイープバッチは実行用ディレクトリから整理済み。元の評価・描画定義はコミット `4471c10` の `iuc_mix/{evaluate,plot}_policy_sweep_low_density.json` にある。

### `iuc_mix` 動的保持の密度別比較

- `evaluate_dyn_hold_low_density.json` と `plot_dyn_hold_low_density.json` は各 6 ジョブ。既存の slot 299999 を使い、SCI のみの基準確率 0.85／0.80 と、0.85 に協調 `ego_tx` を併用する条件を比較する。SCI 閾値は −100 dBm、併用条件は β=0.5、失敗率オフセット 0.25、最小重み総和 1.0。
- ユーザー指示により、動的保持の `{evaluate,plot}_dyn_hold_high_density.json`（各 6 ジョブ）と `iuc_mix4/{evaluate,plot}_high_density.json`（各 2 ジョブ）を先行定義した。いずれも低密度と同じ条件で Urban 500 → Highway 300 の順。投入条件の選抜は低密度結果の確認後に行う。

### `iuc_mix` 固定保持 0.8 の密度別比較

- softmax 版（top100）：`{evaluate,plot}_fixed_hold08_low_density.json` と `{evaluate,plot}_fixed_hold08_high_density.json`（各 2 ジョブ）。移動時は全 SPS 代替候補から温度 0.01 で選ぶ。
- softmax 版（top50）：`{evaluate,plot}_fixed_hold08_top50_low_density.json` と `{evaluate,plot}_fixed_hold08_top50_high_density.json`（各 2 ジョブ）。移動時は上位 50% の SPS 代替候補から温度 0.01 で選ぶ。
- argmax 版：`{evaluate,plot}_fixed_hold08_argmax_low_density.json` と `{evaluate,plot}_fixed_hold08_argmax_high_density.json`（各 2 ジョブ）。移動時は全 SPS 代替候補のうち最も Q 値の高い資源を選ぶ。
- いずれも低密度は Urban 200 → Highway 120、高密度は Urban 500 → Highway 300 の順で、slot 299999 を用い SPS／IPMI と保持確率 0.8 を揃える。

### 整理履歴（2026-11-28〜29）
- 不採用確定・廃止済みバッチを削除・剪定済み：`uni_mix/{evaluate,plot}_top50_low_density.json`、`uni_mix3/{evaluate,plot}_iuc_low_density.json`、`uni_mix3/t001` の `p=0.9`、`uni_mix3/expq_boltz` の劣位条件（`top=100` 全 4 ファイル・`p=0.9` 全件・`top=50:p=0.95`）、および機能削除済みの `uni_mix3/evaluate_info_limits_low_density.json`。
- 連続指数保持 `expected_q_boltzmann` の高密度 6 ジョブが完走し、旧 TR 37.885 プロファイルにおける 0-byte 首位 **`p=1.0, T=0.01, top=50`**（4 条件平均 `+1.84 pp`）を確定。その後、TR 37.885 v2＋NR 下位層修正を完了し、新提案モデル **`iuc_mix`（MCS 9・20 PRB・TBS 389 B、2 bit×200 CSR 協調復号マップ、8 方角 One-hot 軽量 MLP、`local_coop` 2 本柱 Masked Residual Gated Fusion）** のバッチ（`iuc_mix/train.json`・`evaluate_low_density.json`・`plot_low_density.json`）および `baseline/evaluate_mcs9_{low,high}_density.json` を整備済み。
- ユーザー承認により `iuc_mix` の H300/U500 の評価・描画定義を先行作成。低密度バッチと同じ 1 条件を使用し、実行は学習済み slot 299999 と低密度結果の確認後。

```bash
python3 scheduler.py submit-batch jobs/V2VSimulator/uni_mix3/evaluate_t001_high_density.json --dry-run
```
