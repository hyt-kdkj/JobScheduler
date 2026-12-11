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
| `iuc_mix/` | **新提案モデル（単一モデル H120+U200 50:50 混合学習）**（TR 37.885 v2・**MCS 9 (QPSK, 20 PRB, TBS 389 B)**・1,100 ms 窓・選択窓 `[1, RRI]`・LTE 型 20% 候補・CAM 2 bit×200 CSR 協調復号マップ 50 B・8 方角 One-hot 軽量 MLP・`local_coop` 2 本柱 Masked Residual Gated Fusion［LSTM/環境要約なし］；H120/U200 と H300/U500、slot 299999・`expected_q_boltzmann`（基準 `p=1.0, T=0.01, top=50%`。完了済みの低密度スイープは下記の 4 条件）） | `train.json`（1 ジョブ）、`evaluate_{low,high}_density.json`（各 2 ジョブ）、`plot_{low,high}_density.json`（各 2 ジョブ）、`evaluate_10seeds_{low,high}_density.json`（各 20 ジョブ）、`plot_10seeds_{low,high}_density.json`（各 2 ジョブ） |
| `iuc_mix2/` | `st_unobs` と `tx_no_sci` を削除（局所 36・協調 14 次元） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix3/` | `iuc_mix2` から `mass_scale` と `count_scale` を削除し、`unique_scale` を保持（局所 36・協調 12 次元） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix4/` | 集約カウントの有界化と候補間の相対 SCI 特徴（局所 36・協調 18 次元） | `train.json`（1 ジョブ）、`evaluate_{low,high}_density.json`、`plot_{low,high}_density.json`（各 2 ジョブ） |
| `iuc_mix5/` | 復号済み SCI の強衝突フロー数・候補間の差・最大残存 TTL（局所 39・協調 16 次元） | `train.json`（1 ジョブ）、`evaluate_{low,high}_density.json`、`plot_{low,high}_density.json`（各 2 ジョブ） |
| `iuc_mix6/` | 協調マップ別の最大重み付き比率と二乗重み付き SCI-only 比率（局所 36・協調 19 次元） | `train.json`（1 ジョブ）、`evaluate_{low,high}_density.json`、`plot_{low,high}_density.json`（各 2 ジョブ） |
| `iuc_mix7/` | 強衝突・相対 S-RSSI と有界集約・相対 SCI-only・二乗重み付き比率（局所 39・協調 18 次元） | `train.json`（1 ジョブ）、`evaluate_{low,high}_density.json`、`plot_{low,high}_density.json`（各 2 ジョブ） |
| `iuc_mix8/` | 候補ごとのマスク付き Attention 集約（温度 0.5、局所 36・協調 16 次元） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix9/` | 自車 RRI・速度による局所・協調 FiLM 変調（局所 36・協調 16 次元） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix10/` | 同一環境・同一 RRI のランキング損失を MSE に加算（重み 0.25） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix11/` | 予約内の平均報酬と下位 30% の平均を混合（テール重み 0.25） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix12/` | 強衝突・残存 TTL と局所・協調の交互作用ゲート（局所 39・協調 16 次元） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix13/` | 保持と変更の分離温度、および強衝突に応じた保持減衰 | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix14/` | 300 ms と 1,000 ms の CAM 集約（局所 36・協調 22 次元） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix15/` | 独立 Sigmoid 2 ヘッドの CAM 重み付け（局所 36・協調 22 次元） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix16/` | RRI ごとの Hold / Move 層別経験再生（局所 36・協調 16 次元） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix17/` | 保持・変更分離 Advantage ヘッドと通常の経験再生（局所 36・協調 16 次元） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix18/` | 保持・変更分離 Advantage ヘッドと RRI ごとの Hold 70% / Move 30% 層別経験再生（局所 36・協調 16 次元） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix19/` | `iuc_mix` と同じ協調 16 次元で 400,000 ステップ混合学習（slot 399999） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `iuc_mix20/` | `iuc_mix2` と同じ協調 14 次元で 400,000 ステップ混合学習（slot 399999） | `train.json`（学習＋4 評価連結、`jobs_per_node: 2`）、密度別の評価・描画 |
| `analysis/` | 3 台配置での同一資源干渉 PRR、および SPS 下での Tx–Rx センシング観測ズレ（25 m 刻み） | `plot_cochannel_distance_prr.json`、`analyze_tx_rx_observation_gap_bin25_low_density.json`（2 ジョブ、Urban → Highway） |

- `plot_cochannel_distance_prr.json` の PNG・CSV は、既定で `Simulator/save_results/analysis_results/cochannel_distance_prr/` に保存する。

共通ベースラインバッチの `agent` 行列は SPS・IPMI・FHIR を同じ TR 37.885 v2・MCS 9 条件で評価する。FHIR は通常再選択時の受信ヒントによる SPS 候補除外を追加し、即時の RC リセットは使用しない。低密度の結果を確認してから高密度を実行する。

### SPS 下の Tx–Rx センシング観測ズレ

- 低密度バッチは Urban 200 → Highway 120。各シナリオで SUMO 軌跡を使い、1,200 スロットの通信ウォームアップ後に 30,000 スロット（30 秒）を計測する。100 スロット（0.1 秒）ごとに計 300 回、評価領域内の 300 m 以内の有向ペアを最大 512 組抽出する。`--mobility-trace-cache` で Urban の既存軌跡キャッシュと、解析専用の Highway SUMO 軌跡キャッシュを利用できる。
- センシング履歴の平均信号電力にサブチャネル雑音を加えて dBm に変換する。両車が観測できた CSR 上で S-RSSI の差、順位相関、低干渉集合の一致率を測る。主指標は低干渉上位 10% の一致率と、Tx の低干渉上位 10% が Rx の高干渉側 10% に入る割合。集合は予約除外・フロー別選択窓を適用する前の S-RSSI 順位で定義する。
- バッチの出力先は `Simulator/save_results/analysis/tx_rx_observation_gap/top10_bin25/<scenario><台数>/`。個別結果は `summary.json`、`summary.csv` と指標ごとの `summary_<指標>.png` 4 枚を生成する。`V2V_SAVE_RESULTS_DIR` で保存ルートを変更できる。低密度 2 シナリオの JSON を集め、`Simulator/` から次のコマンドで指標ごとの横断比較図 `scenario_comparison_<指標>.png` と JSON・CSV・Markdown を生成できる。

```bash
python3 analysis/analyze_tx_rx_observation_gap.py --summarize \
  save_results/analysis/tx_rx_observation_gap/top10_bin25/{highway120,urban200}/summary.json
```

### `iuc_mix4`・`iuc_mix5`・`iuc_mix6`・`iuc_mix7` の学習・評価

- 各手法は `iuc_mix` と同じ PHY・報酬・50 B 協調マップ・13 次元のマップ重み MLP を使う。
- 学習は H120/U200 の混合学習。評価・描画は各手法の slot 299999 と、`iuc_mix` と同じ推論設定（`p=1.0, T=0.01, top=50%`）を使う。
- 低密度は Urban 200 → Highway 120、高密度は Urban 500 → Highway 300。描画は保存済みの評価を読み込む。FHIR の測定には対応する `baseline/evaluate_{low,high}_density.json` を使う。

### `iuc_mix2`・`iuc_mix3`・`iuc_mix8`〜`iuc_mix18` の学習・評価

- 各手法に `train.json`、`evaluate_{low,high}_density.json`、`plot_{low,high}_density.json` を用意する。この節の `train.json` は `depends_on` を使わず、1 ジョブ内で「H120/U200 混合学習 `&&` 4 シナリオ（Urban 500 / Highway 300 / Urban 200 / Highway 120）の一括 4 並列自動評価（全プロセス `wait`・終了コード集約）」を実行し、`slurm.jobs_per_node: 2` を指定する。複数手法を `--queue-only` で積んで `dispatch` すると、1 ノード（`glockenspiel` 含む）あたり 2 学習ジョブが同時にバンドル並列実行される。
- 評価・描画は各手法の slot 299999 を使う。PHY・物理報酬・50 B 協調マップは `iuc_mix` と共通。FHIR の測定にはベースラインの密度別バッチを使う。
- この節の `train.json` は混合学習後に高密度評価も起動する。投入時は高密度実行についてユーザーの判断を確認する。
- `iuc_mix2`・`iuc_mix3`、`iuc_mix8`〜`iuc_mix12`、`iuc_mix14`〜`iuc_mix18` の評価・描画は `expected_q_boltzmann` の `p=1.0, T=0.01, top=50%` を指定する。`iuc_mix13` は学習ロールアウト・評価・描画で `p=1.0, top=50%, T_hold=0.01, T_move=0.025` と、強衝突保持減衰の底 `0.85`・RSRP 閾値 `-100 dBm` を手法の既定値として解決する。上書きには `--simple-temperature`、`--move-temperature`、`--dynamic-hold-base`、`--dynamic-hold-rsrp-dbm` を使える。

### `iuc_mix19`・`iuc_mix20` の学習・評価

- バッチ構成・推論設定は `iuc_mix2` と共通。混合学習は 400,000 ステップで、学習後の 4 並列評価と密度別の評価・描画は slot 399999 を使う。
- `train.json` は学習完了後に高密度評価も起動するため、高密度実行についてユーザーの判断を確認してから投入する。

### `iuc_mix` 低密度推論スイープ（完了）

- 評価・描画はそれぞれ `(p, T) = (0.95, 0.01), (0.90, 0.01), (1.00, 0.02), (0.95, 0.02)` を U200 / H120 で実行した。描画バッチ ID は `52c5f8c91d274ae2b4d10846d7bba6ba`。
- `evaluate_low_density.json`・`plot_low_density.json` の基準 `p=1.00, T=0.01` が両シナリオで PRR 首位。スイープバッチは実行用ディレクトリから整理済み。元の評価・描画定義はコミット `4471c10` の `iuc_mix/{evaluate,plot}_policy_sweep_low_density.json` にある。

### `iuc_mix` の評価 10 シード

- `iuc_mix/` に `evaluate_10seeds_{low,high}_density.json` と `plot_10seeds_{low,high}_density.json` を配置。測定は 2 シナリオ × 10 シードで各 20 ジョブ。描画は各 2 ジョブ。低密度は Urban 200 → Highway 120、高密度は Urban 500 → Highway 300 の順。
- 評価シードは `10000`〜`10009`。各ジョブは `--analysis-only` を使用し、通信ウォームアップは Highway 10,000 ステップ、Urban 20,000 ステップ、測定は両方 100,000 ステップ（1 ms/step）。学習済み slot 299999 と既存の推論設定を使用する。
- SPS・IPMI・FHIR は同一シナリオ・同一シードのキャッシュを共有する（`iuc_mix/plot*.json` は `--agents SPS FHIR IPMI Propose` で 4 手法を一括描画）。シード 10000 は既存の単一シード測定とチェックポイント・設定が一致すればキャッシュを再利用する。
- 測定が完了したら対応する描画バッチを実行する。`plot_evaluation.py --analysis-only --analysis-seeds ...` は単一シードの保存済み測定を読み込み、シナリオ・手法ごとに `_10seeds_<ハッシュ>` を付けたディレクトリへ図表とシード別・平均・標本標準偏差を保存する。欠けている測定はシードを明示したエラーになる。

### SPS・IPMI・FHIR の評価 10 シード比較

- `baseline/evaluate_10seeds_{low,high}_density.json` は SPS/IPMI/FHIR × 2 シナリオ × 10 シードを独立測定する（各 60 ジョブ）。評価シードと通信ウォームアップ・測定時間は提案法の 10 シードバッチと同じ。保存済みの共通ベースラインを再利用できる。
- 測定完了後、`plot_evaluation.py --agents SPS IPMI FHIR --analysis-only --analysis-seeds 10000 10001 10002 10003 10004 10005 10006 10007 10008 10009` に対象シナリオと台数を指定すると、3 手法を同じ図に描画し、シード別 PRR・平均・標本標準偏差を `baseline/<無線プロファイル>/analysis_10seeds_<ハッシュ>/` に保存する。

### 整理履歴（2026-11-28〜29）
- 不採用確定・廃止済みバッチを削除・剪定済み：`uni_mix/{evaluate,plot}_top50_low_density.json`、`uni_mix3/{evaluate,plot}_iuc_low_density.json`、`uni_mix3/t001` の `p=0.9`、`uni_mix3/expq_boltz` の劣位条件（`top=100` 全 4 ファイル・`p=0.9` 全件・`top=50:p=0.95`）、および機能削除済みの `uni_mix3/evaluate_info_limits_low_density.json`。
- 連続指数保持 `expected_q_boltzmann` の高密度 6 ジョブが完走し、旧 TR 37.885 プロファイルにおける 0-byte 首位 **`p=1.0, T=0.01, top=50`**（4 条件平均 `+1.84 pp`）を確定。その後、TR 37.885 v2＋NR 下位層修正を完了し、新提案モデル **`iuc_mix`（MCS 9・20 PRB・TBS 389 B、2 bit×200 CSR 協調復号マップ、8 方角 One-hot 軽量 MLP、`local_coop` 2 本柱 Masked Residual Gated Fusion）** のバッチ（`iuc_mix/train.json`・`evaluate_low_density.json`・`plot_low_density.json`）および `baseline/evaluate_mcs9_{low,high}_density.json` を整備済み。
- ユーザー承認により `iuc_mix` の H300/U500 の評価・描画定義を先行作成。低密度バッチと同じ 1 条件を使用し、実行は学習済み slot 299999 と低密度結果の確認後。

```bash
python3 scheduler.py submit-batch jobs/V2VSimulator/baseline/evaluate_low_density.json --dry-run
```
