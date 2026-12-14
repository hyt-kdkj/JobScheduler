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
| `baseline/` | SPS・IPMI・IPMI_NO_SPS（SPS 20% 候補抽出なし＋再選択時現タイミング除外）・FHIR（trigger なし）。H120/U200 と H300/U500 で提案法と同一の TR 37.885 v2・1,100 ms 窓・暫定 MCS 9 PHY を使用 | `evaluate_low_density.json`、`evaluate_high_density.json`（各 6 ジョブ）、`evaluate_ipmi_no_sps_{low,high}_density.json`（各 2 ジョブ）、`evaluate_10seeds_{low,high}_density.json`（各 60 ジョブ） |
| `iuc_mix/` | **最終統一提案モデル（単一モデル H120+U200 50:50 混合学習・300k・$\lambda=2.0$）**（TR 37.885 v2・**MCS 9 (QPSK, 20 PRB, TBS 389 B)**・1,100 ms 窓・選択窓 `[1, RRI]`・LTE 型 20% 候補・CAM 2 bit×200 CSR 協調復号マップ 50 B・8 方角 One-hot 軽量 MLP・`local_coop` 2 本柱 Masked Residual Gated Fusion［LSTM/環境要約なし］；H120/U200 と H300/U500、slot 299999・`expected_q_boltzmann [p=1.0, T=0.01, top=50%]`；20% 絞り込み有無の直接比較用 `--candidate-selection-mode nr_rsrp_only` バッチあり） | `train.json`（1 ジョブ）、`evaluate_{low,high}_density.json`（各 2 ジョブ）、`plot_{low,high}_density.json`（各 2 ジョブ）、`train_nr_rsrp_only.json`（1 ジョブ）、`evaluate_nr_rsrp_only_{low,high}_density.json`（各 2 ジョブ）、`plot_nr_rsrp_only_{low,high}_density.json`（各 2 ジョブ）、`evaluate_10seeds_{low,high}_density.json`（各 20 ジョブ）、`plot_10seeds_{low,high}_density.json`（各 2 ジョブ） |
| `iuc_mix9/` | 入力段 $O(K)$ 候補集合相対正規化（`[x, x - mean_pool(x)]`）、`--harm-weight 1.0`、モデルタグ `_pool_rel`（未評価・学習探索バグ修正済み） | `train.json`、密度別の評価・描画 |
| `iuc_mix10/` | 入力段 $O(K)$ 候補集合相対正規化（`[x, x - mean_pool(x)]`）、`--harm-weight 2.0`、モデルタグ `_pool_rel`（未評価・学習探索バグ修正済み） | `train.json`、密度別の評価・描画 |
| `iuc_mix13/` | 入力段 $O(K)$ 候補集合相対正規化＋近傍 RSRP 重み付き協調 20% 候補（S-RSSI 75% + 近傍 RSRP 協調リスク 25%, `SUCCESS=0.25`）、`--harm-weight 1.0`、モデルタグ `_pool_rel_rcoop` | `train.json`、密度別の評価・描画 |
| `iuc_mix14/` | 入力段 $O(K)$ 候補集合相対正規化＋近傍 RSRP 重み付き協調 20% 候補（S-RSSI 75% + 近傍 RSRP 協調リスク 25%, `SUCCESS=0.25`）、`--harm-weight 2.0`、モデルタグ `_pool_rel_rcoop` | `train.json`、密度別の評価・描画 |
| `iuc_mix15/` | 協調サマリに重み付きビジー観測の対数和を追加（16 → 17 次元）、`--harm-weight 1.0`、モデルタグ `_coop_abs` | `train.json`、密度別の評価・描画 |
| `iuc_mix16/` | 同じ協調サマリ、`--harm-weight 2.0`、モデルタグ `_coop_abs` | `train.json`、密度別の評価・描画 |
| `iuc_mix17/` | 協調サマリにビジー観測ピアの最大受信 CAM RSRP を追加（16 → 17 次元）、`--harm-weight 1.0`、モデルタグ `_max_busy_rsrp` | `train.json`、密度別の評価・描画 |
| `iuc_mix18/` | 同じ協調サマリ、`--harm-weight 2.0`、モデルタグ `_max_busy_rsrp` | `train.json`、密度別の評価・描画 |
| `iuc_mix19/` | `is_current` を局所射影と候補間の現リソース差分から除外、`--harm-weight 1.0`、モデルタグ `_no_cur_flag` | `train.json`、密度別の評価・描画 |
| `iuc_mix20/` | 同じ `is_current` 除外、`--harm-weight 2.0`、モデルタグ `_no_cur_flag` | `train.json`、密度別の評価・描画 |
| `analysis/` | Tx–Rx 観測差解析・同一チャネル距離別 PRR 解析 | `analyze_tx_rx_observation_gap_bin25_low_density.json`、`plot_cochannel_distance_prr.json` |

共通ベースラインバッチは SPS・IPMI・FHIR を同じ TR 37.885 v2・MCS 9 条件で評価する。FHIR は通常再選択時の受信ヒントによる SPS 候補除外を追加する。低密度の結果を確認してから高密度を実行する。

### `iuc_mix15`〜`iuc_mix20` の実験構成

- 標準 LTE 型 `lte_s_rssi` 20% 候補を使い、H120/U200 を 300,000 スロット混合学習する。`train.json` は成功後に slot 299999 で U500、H300、U200、H120 の評価を起動する。
- 密度別の評価・描画は `expected_q_boltzmann [p=1.0, T=0.01, top=50%]` を使用し、Urban → Highway の順に定義する。並列数は `hosts.json` の既定値（最大 4 ジョブ／ノード）を使う。
- `iuc_mix19`／`iuc_mix20` は素体 `iuc_mix` と同じ `local_coop`、単一 Q ヘッド、MSE を使う。パック済み局所入力は 36 次元で、局所射影には先頭 35 次元を使う。描画には各定義の測定結果と対応する FHIR の共通キャッシュが必要。

### 整理履歴（2026-12-14）
- 4 シナリオ評価完了により `iuc_mix`（4 条件平均 `78.68%`）を下回った劣位モデル・比較バッチを整理削除：`iuc_mix/evaluate_policy_compare_{low,high}_density.json`（`normalized_q_boltzmann`・`movet005`）、`iuc_mix3/`（$\lambda=1.0$: `77.55%`）、`iuc_mix7/`（`_coop_cand`, $\lambda=1.0$: s299999 `78.27%` / s269999 `78.53%`）、`iuc_mix8/`（`_coop_cand`, $\lambda=2.0$: `77.89%`）、`iuc_mix11/`・`iuc_mix12/`（`_factored_uh`: `76.44%` / `76.56%`）。

### `iuc_mix` 低密度推論スイープ（完了）

- 評価・描画はそれぞれ `(p, T) = (0.95, 0.01), (0.90, 0.01), (1.00, 0.02), (0.95, 0.02)` を U200 / H120 で実行した。描画バッチ ID は `52c5f8c91d274ae2b4d10846d7bba6ba`。
- `evaluate_low_density.json`・`plot_low_density.json` の基準 `p=1.00, T=0.01` が両シナリオで PRR 首位。スイープバッチは実行用ディレクトリから整理済み。元の評価・描画定義はコミット `4471c10` の `iuc_mix/{evaluate,plot}_policy_sweep_low_density.json` にある。

### `iuc_mix` の現在スロット同位相除外

- `iuc_mix/evaluate_no_same_slot_{low,high}_density.json` と `iuc_mix/plot_no_same_slot_{low,high}_density.json` を密度ごとに対応させる。各バッチは低密度が Urban 200 → Highway 120、高密度が Urban 500 → Highway 300 の 2 ジョブ。
- 評価は学習済み slot 299999（`--harm-weight 2.0`）を使い、`--agents Propose` で `--exclude-current-slot-alternatives` を検証する。候補は SPS の 20% 枠から絞り込み、Hold は評価対象に残す。提案法の測定・描画先には `_nosameslot` が付く。
- 描画は対応する提案法の測定と既存の SPS・IPMI・FHIR キャッシュを参照する。並列数は `hosts.json` の既定値（最大 4 ジョブ／ノード）を使う。

### `iuc_mix` の上位 3 候補期待値比較（`--simple-top-k 3`）

- `iuc_mix/evaluate_topk3_{low,high}_density.json` と `iuc_mix/plot_topk3_{low,high}_density.json` を密度ごとに対応させる（各 2 ジョブ、並列数は `hosts.json` 既定 `4`）。
- 学習済み slot 299999（`--harm-weight 2.0`）に対し、`expected_q_boltzmann (p=1.0, T=0.01)` の移動候補比較対象を `--simple-top-k 3` に絞って評価する。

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
