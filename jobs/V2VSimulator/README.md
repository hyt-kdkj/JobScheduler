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

NR の LDPC/Polar 校正データが未配置のため、実行用バッチは既存の MCS 9 PHY を使う。旧 TR 36.885 と TR 37.885/MCS 7 単独のベースライン定義を整理し、手法間で PHY を揃えた。NR 用のテーブル条件と起動方法は V2VSimulator の `docs/nr_v2x_specification.md` を参照。

| ディレクトリ | 条件 | バッチ |
|---|---|---|
| `baseline/` | SPS・IPMI・FHIR（trigger なし）。H120/U200 と H300/U500 で提案法と同一の TR 37.885 v2・1,100 ms 窓・20% 候補抽出・暫定 MCS 9 PHY を使用 | `evaluate_low_density.json`、`evaluate_high_density.json`（各 6 ジョブ）、`evaluate_10seeds_{low,high}_density.json`（各 60 ジョブ） |
| `iuc_mix/` | **新提案モデル（単一モデル H120+U200 50:50 混合学習）**（TR 37.885 v2・**MCS 9 (QPSK, 20 PRB, TBS 389 B)**・1,100 ms 窓・選択窓 `[1, RRI]`・LTE 型 20% 候補・CAM 2 bit×200 CSR 協調復号マップ 50 B・8 方角 One-hot 軽量 MLP・`local_coop` 2 本柱 Masked Residual Gated Fusion［LSTM/環境要約なし］；H120/U200 と H300/U500、slot 299999・`expected_q_boltzmann`（基準 `p=1.0, T=0.01, top=50%`。完了済みの低密度スイープは下記の 4 条件）） | `train.json`（1 ジョブ）、`evaluate_{low,high}_density.json`（各 2 ジョブ）、`plot_{low,high}_density.json`（各 2 ジョブ）、`evaluate_fixed_hold08_{low,high}_density.json`・`plot_fixed_hold08_{low,high}_density.json`（各 2 ジョブ）、`evaluate_fixed_hold08_top50_{low,high}_density.json`・`plot_fixed_hold08_top50_{low,high}_density.json`（各 2 ジョブ）、`evaluate_fixed_hold08_argmax_{low,high}_density.json`・`plot_fixed_hold08_argmax_{low,high}_density.json`（各 2 ジョブ） |
| `iuc_mix2/` | 独立した `--method iuc_mix2`。MCS 9・H120+U200 混合学習、協調履歴 100 ms。slot 299999・`expected_q_boltzmann`（`p=1.0, T=0.01, top=50%`）で SPS/IPMI と比較（高密度バッチはユーザー指示により先行定義、低密度確認後に実行） | `train.json`（1 件）、`evaluate_{low,high}_density.json`・`plot_{low,high}_density.json`（各 2 件、Urban → Highway） |
| `iuc_mix3/` | 独立した `--method iuc_mix3`。MCS 9・H120+U200 混合学習、協調履歴 500 ms。slot 299999・`expected_q_boltzmann`（`p=1.0, T=0.01, top=50%`）で SPS/IPMI と比較（高密度バッチはユーザー指示により先行定義、低密度確認後に実行） | `train.json`（1 件）、`evaluate_{low,high}_density.json`・`plot_{low,high}_density.json`（各 2 件、Urban → Highway） |
| `iuc_mix4/` | MCS 9・協調履歴 1,000 ms・50 B。`iuc_mix` から自車使用中サブチャネルを `11 = SUCCESS` 符号化する点のみ追加（旧残差干渉 RSSI 判定・有界集約は削除）。H120+U200 混合学習後、slot 299999・`expected_q_boltzmann`（`p=1.0, T=0.01, top=50%`）で比較 | `train.json`（1 件）、`evaluate_{low,high}_density.json`・`plot_{low,high}_density.json`（各 2 件、Urban → Highway。高密度は先行定義） |
| `iuc_mix5/` | 独立した `--method iuc_mix5`。MCS 9・協調履歴 1,000 ms・50 B。`iuc_mix` にアイデア 3（候補集合内の最新 S-RSSI 線形 `[0, 1]` 密度不変スケール化、入力 37 次元）を追加。H120+U200 混合学習後、slot 299999・`expected_q_boltzmann`（`p=1.0, T=0.01, top=50%`）で比較 | `train.json`（1 件）、`evaluate_{low,high}_density.json`・`plot_{low,high}_density.json`（各 2 件、Urban → Highway） |
| `analysis/` | 3 台配置での同一資源干渉 PRR、および SPS 下での Tx–Rx センシング観測ズレ（50 m 刻み / 25 m 刻み） | `plot_cochannel_distance_prr.json`、`analyze_tx_rx_observation_gap_{low,high}_density.json`、`analyze_tx_rx_observation_gap_bin25_{low,high}_density.json`（各 2 件、Urban → Highway） |

- `plot_cochannel_distance_prr.json` の PNG・CSV は、既定で `Simulator/save_results/analysis_results/cochannel_distance_prr/` に保存する。

共通ベースラインバッチの `agent` 行列は SPS・IPMI・FHIR を同じ TR 37.885 v2・MCS 9 条件で評価する。FHIR は通常再選択時の受信ヒントによる SPS 候補除外を追加し、即時の RC リセットは使用しない。低密度の結果を確認してから高密度を実行する。

### SPS 下の Tx–Rx センシング観測ズレ

- 低密度バッチは Urban 200 → Highway 120、高密度バッチは Urban 500 → Highway 300。各シナリオで SUMO 軌跡を使い、1,200 スロットの通信ウォームアップ後に 30,000 スロット（30 秒）を計測する。100 スロット（0.1 秒）ごとに計 300 回、評価領域内の 300 m 以内の有向ペアを最大 512 組抽出する。`--mobility-trace-cache` で Urban の既存軌跡キャッシュと、解析専用の Highway SUMO 軌跡キャッシュを利用できる。
- センシング履歴の平均信号電力にサブチャネル雑音を加えて dBm に変換する。両車が観測できた CSR 上で S-RSSI の差、順位相関、低干渉集合の一致率を測る。主指標は低干渉上位 10% の一致率と、Tx の低干渉上位 10% が Rx の高干渉側 10% に入る割合。集合は予約除外・フロー別選択窓を適用する前の S-RSSI 順位で定義する。
- 既定の出力先は `Simulator/save_results/analysis/tx_rx_observation_gap/top10/<scenario><台数>/`。個別結果は `summary.json`、`summary.csv` と指標ごとの `summary_<指標>.png` 4 枚を生成する。`V2V_SAVE_RESULTS_DIR` で保存ルートを変更できる。4 シナリオの JSON を集め、`Simulator/` から次のコマンドで指標ごとの横断比較図 `scenario_comparison_<指標>.png` と JSON・CSV・Markdown を生成できる。

```bash
python3 analysis/analyze_tx_rx_observation_gap.py --summarize \
  save_results/analysis/tx_rx_observation_gap/top10/{highway120,urban200,highway300,urban500}/summary.json
```

### `iuc_mix` 低密度推論スイープ（完了）

- 評価・描画はそれぞれ `(p, T) = (0.95, 0.01), (0.90, 0.01), (1.00, 0.02), (0.95, 0.02)` を U200 / H120 で実行した。描画バッチ ID は `52c5f8c91d274ae2b4d10846d7bba6ba`。
- `evaluate_low_density.json`・`plot_low_density.json` の基準 `p=1.00, T=0.01` が両シナリオで PRR 首位。スイープバッチは実行用ディレクトリから整理済み。元の評価・描画定義はコミット `4471c10` の `iuc_mix/{evaluate,plot}_policy_sweep_low_density.json` にある。

### `iuc_mix` と `iuc_mix4` の評価 10 シード比較

- 各ディレクトリに `evaluate_10seeds_{low,high}_density.json` と `plot_10seeds_{low,high}_density.json` を配置。測定は 2 シナリオ × 10 シードで各 20 ジョブ。描画は各 2 ジョブ。低密度は Urban 200 → Highway 120、高密度は Urban 500 → Highway 300 の順。
- 両手法で評価シード `10000`〜`10009` を揃える。各ジョブは `--analysis-only` を使用し、通信ウォームアップは Highway 10,000 ステップ、Urban 20,000 ステップ、測定は両方 100,000 ステップ（1 ms/step）。学習済み slot 299999 と既存の推論設定を使用する。
- SPS・IPMI・FHIR は同一シナリオ・同一シードのキャッシュを共有する（`iuc_mix/plot*.json` は `--agents SPS FHIR IPMI Propose` で 4 手法を一括描画）。シード 10000 は既存の単一シード測定とチェックポイント・設定が一致すればキャッシュを再利用する。
- 測定が完了したら対応する描画バッチを実行する。`plot_evaluation.py --analysis-only --analysis-seeds ...` は単一シードの保存済み測定を読み込み、シナリオ・手法ごとに `_10seeds_<ハッシュ>` を付けたディレクトリへ図表とシード別・平均・標本標準偏差を保存する。欠けている測定はシードを明示したエラーになる。

### SPS・IPMI・FHIR の評価 10 シード比較

- `baseline/evaluate_10seeds_{low,high}_density.json` は SPS/IPMI/FHIR × 2 シナリオ × 10 シードを独立測定する（各 60 ジョブ）。評価シードと通信ウォームアップ・測定時間は提案法の 10 シードバッチと同じ。保存済みの共通ベースラインを再利用できる。
- 測定完了後、`plot_evaluation.py --agents SPS IPMI FHIR --analysis-only --analysis-seeds 10000 10001 10002 10003 10004 10005 10006 10007 10008 10009` に対象シナリオと台数を指定すると、3 手法を同じ図に描画し、シード別 PRR・平均・標本標準偏差を `baseline/<無線プロファイル>/analysis_10seeds_<ハッシュ>/` に保存する。

### `iuc_mix` 動的保持の密度別比較

- `{evaluate,plot}_dyn_hold_{low,high}_density.json` は各 2 ジョブ（Urban → Highway）。最良条件の **SCI-only 動的保持（`--dynamic-hold-base 0.85 --dynamic-hold-rsrp-dbm -100`）** のみを残置し、劣位の `sci080` および `sci085_tx050` は整理・削除済み。
- 上位候補絞り込み版（`top25`、動的保持なし）：`{evaluate,plot}_top25_{low,high}_density.json`（各 2 ジョブ、Urban → Highway）。素体 `iuc_mix@299999`（`p=1.0, T=0.01`）の `--simple-top-fraction` を `0.5 → 0.25` へ絞り、`top50` との純粋比較を行う。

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
python3 scheduler.py submit-batch jobs/V2VSimulator/baseline/evaluate_low_density.json --dry-run
```
