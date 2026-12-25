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

`iuc_mix149/`、`iuc_mix151/`、`iuc_mix153/`、`iuc_mix155/` は `iuc_mix129` を基準とした自車特徴とモデル幅の比較。いずれも 300 ms（局所15次元・協調18次元 MaxPool）、phys(4,1)、Full CTDE の CF 係数 0.15、λ=1.0。H120/U200 混合学習は seed 42 で 300,000 スロット。

| ディレクトリ | 自車特徴 `latest` | slotbusy | 埋め込み幅 / 行動ヘッド幅 |
|---|---|---|---|
| `iuc_mix149/` | なし | なし | 64 / 64 |
| `iuc_mix151/` | 速度のみ | なし | 64 / 64 |
| `iuc_mix153/` | なし | あり（139 と同じ） | 64 / 64 |
| `iuc_mix155/` | なし | なし | 32 / 32 |

`train.json` は学習後に slot 299999 で U200、H120 を順次評価する。H300/U500 の実行は低密度比較後に高密度バッチから行う。評価・描画とも評価 seed 10000 を使う。描画対象は `SPS FHIR IPMI_NO_SPS Propose` で、FHIR は同一条件のベースライン計測キャッシュを参照する。

第2波の `iuc_mix157/159/161/163` は `iuc_mix151` の自車速度のみの入力に `iuc_mix153` と同じ slotbusy を加える。窓長・特徴次元・phys(4,1)・λ=1.0・学習と評価の条件は第1波と共通。各5バッチの `defaults.host` は `glockenspiel`。

| ディレクトリ | CF 係数 | 埋め込み幅 / 行動ヘッド幅 |
|---|---:|---|
| `iuc_mix157/` | 0.15 | 64 / 64 |
| `iuc_mix159/` | 0.20 | 64 / 64 |
| `iuc_mix161/` | 0.10 | 64 / 64 |
| `iuc_mix163/` | 0.15 | 48 / 48 |

### 第8波 `iuc_mix212/213/214/215`

`iuc_mix193` を基準に、バンドパス幅 σ、近距離重みの α、自車最新特徴を個別に比較する。局所15次元（300 ms）、協調 Compact 9d + 9d、幅64/64、Full CTDE の CF 係数0.15、λ=1.0、H120/U200 混合300kスロットは共通。

| ディレクトリ | 自車最新特徴 | 近距離 phys(α, β) | セルエッジ bandpass(μ, σ, β) | パラメータ数 |
|---|---|---|---|---:|
| `iuc_mix212/` | `full` 3d | (6, 1) | (0.75, 0.14, 1.0) | 40,450 |
| `iuc_mix213/` | `full` 3d | (6, 1) | (0.75, 0.25, 1.0) | 40,450 |
| `iuc_mix214/` | `speed_only` 1d | (6, 1) | (0.75, 0.20, 1.0) | 40,066 |
| `iuc_mix215/` | `full` 3d | (8, 1) | (0.75, 0.20, 1.0) | 40,450 |

各モデルに学習・密度別評価・密度別描画の5ファイルを用意し、全20ファイルで `defaults.host=glockenspiel` を指定する。`train.json` は学習（seed 42）→ U200 → H120 → U500 → H300 を `&&` で連結する。評価・描画は slot 299999・seed 10000。連続ジョブ内の高密度評価は `--agents Propose` を使い、連続ジョブの投入はユーザーが判断する。

### 第7波 `iuc_mix205/207/209/211`

`iuc_mix193` を基準に、既存の2スケール構成で物理重みと Full CTDE の CF 係数を比較する。自車最新3次元（`full`）、局所15次元（300 ms）、幅64/64、Compact 9d + 9d、40,450パラメータ、λ=1.0、H120/U200 混合300kスロットは共通。

| ディレクトリ | 近距離 phys(α, β) | セルエッジ bandpass(μ, σ, β) | CF 係数 |
|---|---|---|---:|
| `iuc_mix205/` | (6, 1) | (0.80, 0.18, 1.0) | 0.15 |
| `iuc_mix207/` | (4, 1) | (0.75, 0.20, 1.0) | 0.15 |
| `iuc_mix209/` | (6, 1) | (0.75, 0.20, 1.0) | 0.12 |
| `iuc_mix211/` | (6, 2) | (0.75, 0.20, 2.0) | 0.15 |

各モデルの学習・密度別評価・密度別描画の5ファイルすべてで `defaults.host=glockenspiel` を指定する。`train.json` は学習（seed 42）→ U200 → H120 → U500 → H300 を `&&` で連結する。評価・描画は slot 299999・seed 10000。連続ジョブ内の高密度評価は `--agents Propose` を使い、連続ジョブの投入はユーザーが判断する。

### 第6波 `iuc_mix197/199/201/203`

`iuc_mix193` と同じ2スケール構成で、近距離の重み・セルエッジ中心・Full CTDE の CF 係数を比較する。共通条件は自車最新3次元（`full`）、局所15次元（300 ms）、幅64/64、Compact 9d + 9d、40,450パラメータ、λ=1.0、H120/U200混合300kスロット。

| ディレクトリ | 近距離重み | セルエッジ重み（β=1.0） | CF 係数 |
|---|---|---|---:|
| `iuc_mix197/` | phys(6,1) | bandpass(0.75, 0.20) | 0.20 |
| `iuc_mix199/` | phys(4,1) | bandpass(0.75, 0.20) | 0.20 |
| `iuc_mix201/` | phys(6,1) | bandpass(0.65, 0.20) | 0.15 |
| `iuc_mix203/` | phys(6,1) | bandpass(0.65, 0.20) | 0.20 |

各モデルに第5波と同じ5ファイルを配置し、全件で `defaults.host=glockenspiel` を指定する。`train.json` は学習（seed 42）→ U200 → H120 → U500 → H300 を `&&` で連結する。評価・描画は slot 299999・seed 10000。連続ジョブ内の高密度評価は `--agents Propose` を使い、連続ジョブの投入はユーザーが判断する。

### 第5波 `iuc_mix189/191/193/195`

`iuc_mix179` を基準に、セルエッジ・バンドパス、近距離とセルエッジの併用、Poisson 衝突確率特徴を比較する。共通条件は自車最新3次元（`full`）、局所15次元（300 ms）、幅64/64、Full CTDE（CF 係数 0.15）、λ=1.0、H120/U200 混合300kスロット。

| ディレクトリ | 協調特徴 | 物理重み（β=1.0） |
|---|---|---|
| `iuc_mix189/` | Compact 9d | bandpass(0.80, 0.18) |
| `iuc_mix191/` | Compact 9d | bandpass(0.75, 0.20) |
| `iuc_mix193/` | Compact 9d + 9d | phys(6,1) + bandpass(0.75, 0.20) |
| `iuc_mix195/` | Compact 11d（Poisson 2特徴） | phys(6,1) |

各モデルの5ファイルはすべて `defaults.host=glockenspiel`。 `train.json` は seed 42 の学習 → U200 → H120 → U500 → H300 を `&&` で連結する。評価・描画は slot 299999・seed 10000 を使う。連続評価の高密度は `--agents Propose`。高密度評価を含む連続ジョブの投入はユーザー判断で行う。

### 第4波 `iuc_mix173/175/177/179/181/183/185/187`

共通条件は自車最新3次元（`ego_latest_mode='full'`）、局所15次元（300 ms）、幅64/64、Full CTDE、λ=1.0、H120/U200 混合300kスロット。

| ディレクトリ | 協調特徴 | 物理重み | 追加特徴 | CF 係数 | ホスト |
|---|---|---|---|---:|---|
| `iuc_mix173/` | Compact 9d | phys(4,1) | なし | 0.15 | glockenspiel |
| `iuc_mix175/` | Compact 9d | phys(4,1) | slotbusy | 0.20 | glockenspiel |
| `iuc_mix177/` | MaxPool 18d | phys(6,1) | slotbusy | 0.20 | glockenspiel |
| `iuc_mix179/` | Compact 9d | phys(6,1) | なし | 0.15 | glockenspiel |
| `iuc_mix181/` | Compact 9d | phys(4,1) | なし | 0.20 | 自動配分 |
| `iuc_mix183/` | Compact 9d | phys(6,1) | slotbusy | 0.15 | 自動配分 |
| `iuc_mix185/` | MaxPool 18d | phys(4,1) | rel_margin | 0.15 | 自動配分 |
| `iuc_mix187/` | Compact 9d | phys(4,1) | rel_margin | 0.15 | 自動配分 |

各モデルに第3波と同じ5ファイルを配置する。`train.json` は学習（seed 42）→ U200 → H120 → U500 → H300 を `&&` で連結する。評価は slot 299999・seed 10000で、連続評価の高密度は `--agents Propose` を使う。自動配分の4モデルは全5ファイルで `defaults.host` を省略し、3ノードを配分対象とする。連続ジョブには高密度評価が含まれるため、投入はユーザー判断で行う。

### 第3波 `iuc_mix165/167/169/171`

共通条件は `speed_only`、局所15次元（300 ms）、幅64/64、Full CTDE、λ=1.0、H120/U200 混合300kスロット。各モデルの5ファイルは `defaults.host` に `glockenspiel` を指定する。

| ディレクトリ | 協調特徴 | 物理重み | CF 係数 |
|---|---|---|---:|
| `iuc_mix165/` | MaxPool 18d | phys(4,1) | 0.08 |
| `iuc_mix167/` | MaxPool 18d | phys(6,1) | 0.15 |
| `iuc_mix169/` | MaxPool 18d | phys(6,1) | 0.08 |
| `iuc_mix171/` | Compact 9d | phys(4,1) | 0.15 |

第3波から `train.json` は学習（seed 42）→ U200 → H120 → U500 → H300 を1ジョブで連結する。評価は slot 299999・seed 10000。高密度の連続評価は `--agents Propose` で行う。全体の想定所要時間は約5〜5.5時間。密度別評価・描画は各2ジョブで、従来の比較手法と FHIR 描画用キャッシュを使う。

### `iuc_mix141/143/145/147`

`iuc_mix141/`、`iuc_mix143/`、`iuc_mix145/`、`iuc_mix147/` は物理指数重み付きの 18 次元 MaxPool と current を含む Full CTDE を使う。各 5 バッチの CLI オプションは `iuc_mix129` と共通で、H120/U200 混合学習は seed 42、λ=1.0、300,000 スロット。`train.json` は学習成功後に slot 299999 で Urban 200 → Highway 120 → Urban 500 → Highway 300 を順次評価する。個別の評価・描画バッチは密度別で、各 2 ジョブ。

| ディレクトリ | 窓長 / 局所次元 | 物理重み (α, β) | CF 係数 |
|---|---|---|---|
| `iuc_mix141/` | 300 ms / 15 | (6.0, 1.0) | 0.15 |
| `iuc_mix143/` | 300 ms / 15 | (4.0, 2.0) | 0.15 |
| `iuc_mix145/` | 300 ms / 15 | (4.0, 1.0) | 0.10 |
| `iuc_mix147/` | 500 ms / 21 | (4.0, 1.0) | 0.15 |

`iuc_mix117/`、`iuc_mix119/`、`iuc_mix121/`、`iuc_mix123/`、`iuc_mix125/`、`iuc_mix127/`、`iuc_mix129/`、`iuc_mix131/`、`iuc_mix133/`、`iuc_mix135/`、`iuc_mix137/`、`iuc_mix139/` は最終学習波の 12 手法。各 5 バッチで、H120/U200 混合学習は seed 42、λ=1.0、300,000 スロット。

- `train.json` は学習後に slot 299999 を使い、Urban 200 → Highway 120 → Urban 500 → Highway 300 を順次評価する。
- `evaluate_{low,high}_density.json` と `plot_{low,high}_density.json` は各 2 ジョブ。評価と描画は SPS・IPMI_NO_SPS・Propose、MCS 9、`expected_q_boltzmann`（p=1.0、top=0.5、T=0.01）を使用する。
- 全手法で協調窓 300 ms、18 次元 MaxPool と current を含む Full CTDE を使用する。137/139 は同一スロットの局所 RSSI と協調ビジーの最大値を局所入力に追加する。

**`iuc_mix108`〜`iuc_mix115`** は各5バッチ。H120/U200混合、seed 42・300k、学習後は最終slot 299999で U200 → H120 → U500 → H300 を評価する。評価・描画の密度別バッチは同じ4条件、seed 10000・100k。

NR の LDPC/Polar 校正データが未配置のため、実行用バッチは既存の MCS 9 PHY を使う。旧 TR 36.885 と TR 37.885/MCS 7 単独のベースライン定義を整理し、手法間で PHY を揃えた。NR 用のテーブル条件と起動方法は V2VSimulator の `docs/nr_v2x_specification.md` を参照。

| ディレクトリ | 条件 | バッチ |
|---|---|---|
| `baseline/` | SB-SPS・IPMI_NO_SPS（SB-SPS 20% 候補抽出なし＋再選択時現タイミング除外）・FHIR（trigger なし）。H120/U200 と H300/U500 で提案法と同一の TR 37.885 v2・1,100 ms 窓・暫定 MCS 9 PHY を使用（全 `iuc_mix*` 評価・描画バッチの IPMI 比較対象も `IPMI_NO_SPS` に統一） | `evaluate_low_density.json`、`evaluate_high_density.json`（各 6 ジョブ）、`evaluate_ipmi_no_sps_{low,high}_density.json`（各 2 ジョブ）、`evaluate_10seeds_{low,high}_density.json`（各 60 ジョブ） |
| `iuc_mix/` | **最終統一提案モデル（単一モデル H120+U200 50:50 混合学習・300k・$\lambda=2.0$）**（TR 37.885 v2・**MCS 9 (QPSK, 20 PRB, TBS 389 B)**・1,100 ms 窓・選択窓 `[1, RRI]`・SB-SPS 20% 候補・CAM 2 bit×200 CSR 協調復号マップ 50 B・8 方角 One-hot 軽量 MLP・`local_coop` 2 本柱 Masked Residual Gated Fusion［LSTM/環境要約なし］；H120/U200 と H300/U500、slot 299999・`expected_q_boltzmann [p=1.0, T=0.01, top=50%]`；20% 絞り込み有無の直接比較用 `--candidate-selection-mode nr_rsrp_only` バッチあり） | `train.json`（1 ジョブ）、`evaluate_{low,high}_density.json`（各 2 ジョブ）、`plot_{low,high}_density.json`（各 2 ジョブ）、`train_nr_rsrp_only.json`（1 ジョブ）、`evaluate_nr_rsrp_only_{low,high}_density.json`（各 2 ジョブ）、`plot_nr_rsrp_only_{low,high}_density.json`（各 2 ジョブ）、`evaluate_10seeds_{low,high}_density.json`（各 20 ジョブ）、`plot_10seeds_{low,high}_density.json`（各 2 ジョブ） |
| `iuc_mix14/` | 候補集合相対正規化＋近傍 RSRP 重み付き協調 20% 候補。λ=2.0、`_pool_rel_rcoop` | `train.json`、密度別の評価・描画、密度別の `ckpt_compare` の評価・描画 |
| `iuc_mix22/` | 協調 500 ms・局所 5 点（21/16 次元）、標準 SB-SPS 20% 候補、Dueling。λ=2.0、`_win500` | `train.json`、密度別の評価・描画、密度別の `slot269999` の評価・描画 |
| `iuc_mix26/` | 協調 500 ms・局所 5 点（21/16 次元）、近傍 RSRP 重み付き協調 20% 候補、Dueling。λ=2.0、`_win500_rcoop` | `train.json`、密度別の評価・描画、密度別の `slot269999` の評価・描画 |
| `iuc_mix27/`・`iuc_mix28/` | 協調 300 ms・局所 3 点（15/16 次元）、`_win300`。λ=1.0/2.0 | `train.json`、密度別の評価・描画 |
| `iuc_mix29/`・`iuc_mix30/` | 協調 1,000 ms（36/16 次元）、協調サマリの絶対カウント 4 列を有効候補内平均で正規化、`_coop_dinv`。λ=1.0/2.0 | `train.json`、密度別の評価・描画 |
| `iuc_mix31/`・`iuc_mix32/` | 協調 1,000 ms（36/16 次元）、局所電力を有効候補内の最小値・最大値で正規化、`_rssi_norm`。λ=1.0/2.0 | `train.json`、密度別の評価・描画 |
| `iuc_mix33/`・`iuc_mix34/` | クリップ付き exp 協調重み・MSE。λ=1.0/2.0、`_win500_expw` | `train.json`、密度別の評価・描画 |
| `iuc_mix35/`・`iuc_mix36/` | sigmoid 協調重み・Huber（δ=1.0）。λ=1.0/2.0、`_win500_huber` | `train.json`、密度別の評価・描画 |
| `iuc_mix37/`・`iuc_mix38/` | クリップ付き exp 協調重み・Huber（δ=1.0）。λ=1.0/2.0、`_win500_expw_huber` | `train.json`、密度別の評価・描画 |
| `iuc_mix39/`・`iuc_mix40/` | 他車自身の要求リンク数で正規化した RF・HD 合算害を確率和で集約。λ=1.0/2.0、`_win500_peer_union` | `train.json`、密度別の評価・描画 |
| `iuc_mix41/`・`iuc_mix42/` | 他車自身の要求リンク数で正規化した RF・HD 合算害を総和で集約。λ=1.0/2.0、`_win500_peer_sum` | `train.json`、密度別の評価・描画 |
| `iuc_mix43/`・`iuc_mix44/` | ビジー他車の SCI_ONLY・SUCCESS 別最大重みを追加。現行報酬、λ=1.0/2.0、`_win500_maxpool` | `train.json`、密度別の評価・描画 |
| `iuc_mix45/`・`iuc_mix46/` | 同じ最大重み特徴に、他車の要求リンク数で正規化した害の確率和を使用。λ=1.0/2.0、`_win500_peer_union_maxpool` | `train.json`、密度別の評価・描画 |
| `iuc_mix47/`・`iuc_mix48/` | パケットリンク報酬の分母を 10 以上に制限。λ=1.0/2.0、`_win500_nfloor10` | `train.json`、密度別の評価・描画 |
| `iuc_mix49/`・`iuc_mix50/` | 有効候補プールの最小値を基準とする局所 S-RSSI と協調ビジーのマージンを追加。λ=1.0/2.0、`_win500_relmargin` | `train.json`、密度別の評価・描画 |
| `iuc_mix51/`・`iuc_mix52/` | 同一スロットの有効候補内で局所 S-RSSI と協調ビジーの最大値を追加。λ=1.0/2.0、`_win500_slotbusy` | `train.json`、密度別の評価・描画 |
| `iuc_mix53/`・`iuc_mix54/` | 最大重み集約＋報酬分母の下限 10。局所／協調 21/18 次元、`_win500_nfloor10_maxpool` | `train.json`、密度別の評価・描画 |
| `iuc_mix55/`・`iuc_mix56/` | 最大重み集約＋他車自身の要求リンク数で正規化した害の総和。21/18 次元、`_win500_peer_sum_maxpool` | `train.json`、密度別の評価・描画 |
| `iuc_mix57/`・`iuc_mix58/` | 最大重み集約＋協調窓 300 ms。15/18 次元、`_win300_maxpool` | `train.json`、密度別の評価・描画 |
| `iuc_mix59/`・`iuc_mix60/` | 最大重み集約＋自車送信の復号に失敗した他車の最大協調重み。21/19 次元、`_win500_maxpool_txfail` | `train.json`、密度別の評価・描画 |
| `iuc_mix61/`・`iuc_mix62/` | 9 次元協調サマリ＋最大重み集約。局所／協調 21/9 次元、`_win500_compact_maxpool` | `train.json`、密度別の評価・描画 |
| `iuc_mix63/`・`iuc_mix64/` | コンパクト協調サマリ＋同一スロット内のビジー最大値。22/10 次元、`_win500_compact_slotbusy` | `train.json`、密度別の評価・描画 |
| `iuc_mix65/`・`iuc_mix66/` | コンパクト協調サマリ＋候補プール最小値からのマージン。22/10 次元、`_win500_compact_relmargin` | `train.json`、密度別の評価・描画 |
| `iuc_mix67/`・`iuc_mix68/` | コンパクト協調サマリ。重要度推定ネットは距離列を除く 12 次元で、局所／協調 21/9 次元。保存タグは `_win500_compact_nodist` | `train.json`、密度別の評価・描画 |
| `iuc_mix69/`・`iuc_mix70/` | コンパクト協調サマリ。重要度推定ネットは RSRP・age の 2 次元で、局所／協調 21/9 次元。保存タグは `_win500_compact_rsrp_age` | `train.json`、密度別の評価・描画 |
| `iuc_mix71/`・`iuc_mix72/` | コンパクト協調サマリ＋CTDE 反実仮想候補損失。重要度推定入力は 13 次元。λ=1.0/2.0、`_win500_compact_ctde` | `train.json`、密度別の評価・描画 |
| `iuc_mix73/`・`iuc_mix74/` | 同じ CTDE 損失。重要度推定入力は RSRP・age の 2 次元。λ=1.0/2.0、`_win500_compact_rsrp_age_ctde` | `train.json`、密度別の評価・描画 |
| `iuc_mix75/` | 6 次元対称協調＋役割分離 CTDE。重要度推定入力 13 次元。λ=1.0、`_win500_sym6_altctde` | `train.json`、密度別の評価・描画 |
| `iuc_mix77/` | 6 次元対称協調＋役割分離 CTDE。重要度推定入力 2 次元。λ=1.0、`_win500_sym6_rsrp_age_altctde` | `train.json`、密度別の評価・描画 |
| `iuc_mix79/` | 6 次元対称協調＋役割分離 CTDE。重要度推定入力 13 次元。λ=1.0、`_win300_sym6_altctde` | `train.json`、密度別の評価・描画 |
| `iuc_mix81/` | 6 次元対称協調＋役割分離 CTDE。重要度推定入力 2 次元。λ=1.0、`_win300_sym6_rsrp_age_altctde` | `train.json`、密度別の評価・描画 |
| `iuc_mix83/` | 局所／協調 21/9 次元、重要度推定入力 13 次元。λ=1.0、`_win500_compact_altctde` | `train.json`、密度別の評価・描画 |
| `iuc_mix85/` | 局所／協調 21/9 次元、重要度推定入力 2 次元。λ=1.0、`_win500_compact_rsrp_age_altctde` | `train.json`、密度別の評価・描画 |
| `iuc_mix87/` | 局所／協調 15/18 次元、重要度推定入力 13 次元。λ=1.0、`_win300_maxpool_altctde` | `train.json`、密度別の評価・描画 |
| `iuc_mix89/` | 局所／協調 15/18 次元、重要度推定入力 2 次元。λ=1.0、`_win300_maxpool_rsrp_age_altctde` | `train.json`、密度別の評価・描画 |
| `iuc_mix91/` | 局所／協調 15/18 次元、重要度推定入力 13 次元、CF 係数 1.0。λ=1.0、`_win300_maxpool_ctde300k_w1` | `train.json`、密度別の評価・描画 |
| `iuc_mix93/` | 局所／協調 15/18 次元、重要度推定入力 2 次元、CF 係数 1.0。λ=1.0、`_win300_maxpool_rsrp_age_ctde300k_w1` | `train.json`、密度別の評価・描画 |
| `iuc_mix95/` | 局所／協調 15/18 次元、重要度推定入力 13 次元、CF 係数 0.5。λ=1.0、`_win300_maxpool_ctde300k_w05` | `train.json`、密度別の評価・描画 |
| `iuc_mix97/` | 局所／協調 15/18 次元、重要度推定入力 2 次元、CF 係数 0.5。λ=1.0、`_win300_maxpool_rsrp_age_ctde300k_w05` | `train.json`、密度別の評価・描画 |
| `analysis/` | Tx–Rx 観測差解析・同一チャネル距離別 PRR 解析 | `analyze_tx_rx_observation_gap_bin25_low_density.json`、`plot_cochannel_distance_prr.json` |

共通ベースラインバッチは SB-SPS・IPMI・FHIR を同じ TR 37.885 v2・MCS 9 条件で評価する。FHIR は通常再選択時の受信ヒントによる SB-SPS 候補除外を追加する。低密度の結果を確認してから高密度を実行する。

### `iuc_mix101` 固定重みの推論比較

`iuc_mix101/evaluate_inference_{low,high}_density.json` は slot 299999、seed 10000、100kステップでINF0〜INF5を比較する。INF4・INF5はT=0.02と0.05、Oracleは決定の2%を抽出する。各密度に2環境×8設定。対応する描画バッチは `plot_inference_{low,high}_density.json`。比較条件・集計方法は `V2VSimulator/docs/ai/iuc_mix101_inference_study.md` を参照。

### `iuc_mix100`〜`iuc_mix107`

Oracle 補助型 Neural Contextual Bandit の8案。各 `train.json` は H120/U200 を混合して300kスロット学習し、成功後に同じ最終チェックポイント（学習 seed 42、`slot 299999`）で U200 → H120 → U500 → H300 を順次評価する。各評価は seed 10000・100kステップ、暫定 MCS 9、greedy 推論で、SPS・FHIR・IPMI_NO_SPS と比較する。評価・描画の密度別バッチは個別の再実行にも使える。全案の干渉害係数は `U−H` の1.0で、Oracle 補助損失の係数0.5とは独立する。

### `iuc_mix91`・`iuc_mix93`・`iuc_mix95`・`iuc_mix97`

協調窓 300 ms、MaxPool 18 次元。各再選択で候補の予測 Q 値上位 50%（最低 2 件を選択対象とする）と、保持資源・実選択資源の和集合を CF 採点する。有効な資源が 2 件以上のとき採点する。H120+U200 を 300,000 スロット学習し、`train.json` 内で `slot299999` の U200・H120 を評価する。評価・描画は `SPS IPMI_NO_SPS Propose` と `expqboltz_top50_t001_p1.0` を使用する。高密度の投入は低密度結果を比較してからユーザーが判断する。

### `iuc_mix83`・`iuc_mix85`・`iuc_mix87`・`iuc_mix89`

`tx_fail` を含む Compact 9d（500 ms）または `iuc_mix58` と同じ MaxPool 18d（300 ms）を役割分離 CTDE と組み合わせる。各再選択イベントで保持資源を除き、予測 Q 値上位 50% の代替候補を採点する。中心化 MSE の係数は 1.0。

`train.json` は λ=1.0 の H120+U200 混合学習を 180,000 スロット行い、`slot179999` の U200・H120 評価を続けて実行する。評価・描画は同じスロットと `SPS IPMI_NO_SPS Propose`、`expqboltz_top50_t001_p1.0` を使用する。高密度（U500・H300）の投入は低密度の結果を確認してユーザーが判断する。

### `iuc_mix75`・`iuc_mix77`・`iuc_mix79`・`iuc_mix81`

TR 37.885 v2・MCS 9 で H120+U200 の 180,000 スロット混合学習を行う。λ=1.0。各再選択イベントで保持資源を除き、予測 Q 値上位 50% の代替候補（最低 2 件）を凍結 PHY で採点する。代替候補が 2 件未満なら採点を省く。TD 損失に候補内中心化 MSE を係数 1.0 で加える。学習バッチ内の低密度評価、密度別評価、描画はすべて `--agents SPS IPMI_NO_SPS Propose`、`--load-slot 179999`、`expqboltz_top50_t001_p1.0`。高密度の投入は低密度の結果を確認してユーザーが判断する。

### Wave 5（`iuc_mix71`〜`iuc_mix74`）

H120+U200 を 50:50 で 300k スロット混合学習する。4 ステップごとに各再選択の最大 8 候補を凍結 PHY で採点し、候補内で中心化した比較 MSE を係数 2.0 で既存の損失に加える。推論は対応するコンパクト構成を使用する。学習バッチ内の U200・H120 評価と密度別評価は `--agents SPS IPMI_NO_SPS Propose`、描画は `--agents SPS FHIR IPMI_NO_SPS Propose`。低密度の結果を確認してから、ユーザー判断で高密度に投入する。

### Wave 4（`iuc_mix61`〜`iuc_mix70`）

協調窓 500 ms、標準 SB-SPS 20% 候補、sigmoid 協調重み、共有 Dueling Q、MSE。現行報酬は `U - λH` で、奇数は λ=1.0、偶数は λ=2.0。学習と推論は Wave 3 と同じ条件を用い、評価は `--agents SPS IPMI_NO_SPS Propose`、描画は `--agents SPS FHIR IPMI_NO_SPS Propose`。高密度の投入は低密度結果で条件を選抜した後にユーザーが判断する。

### Wave 3（`iuc_mix53`〜`iuc_mix60`）

奇数は λ=1.0、偶数は λ=2.0。標準 SB-SPS 20% 候補、sigmoid 協調重み、共有 Dueling Q、MSE を使用する。TR 37.885 v2・MCS 9 で H120+U200 を 50:50 で 300k スロット学習し、`train.json` 内で slot 299999 の U200・H120 を評価する。評価は `--agents SPS IPMI_NO_SPS Propose`、描画は `--agents SPS FHIR IPMI_NO_SPS Propose`。描画は対応する評価キャッシュと共通ベースラインの FHIR キャッシュを参照する。高密度の投入は低密度結果で条件を選抜した後にユーザーが判断する。

### `iuc_mix47`〜`iuc_mix52` の共通条件

協調窓 500 ms、標準 SB-SPS 20% 候補、sigmoid 協調重み、共有 Dueling Q、MSE。TR 37.885 v2・MCS 9 で H120+U200 を 50:50 で 300k スロット学習し、`train.json` 内で slot 299999 の U200・H120 を評価する。密度別の評価・描画は `SPS IPMI Propose` を指定し、各 2 ジョブ。高密度の投入は低密度結果で条件を選抜した後にユーザーが判断する。

### `iuc_mix43`〜`iuc_mix46` の共通条件

局所 21／協調 18 次元、協調窓 500 ms、標準 SB-SPS 20% 候補、sigmoid 協調重み、Dueling 単一 Q、MSE。H120+U200 を 50:50 で 300k スロット学習し、`train.json` 内で slot 299999 の U200・H120 を評価する。評価・描画は `SPS IPMI Propose` を指定し、各密度 2 ジョブ。高密度の投入は低密度結果から条件を選抜した後にユーザーが判断する。

### `iuc_mix39`〜`iuc_mix42` の共通条件

局所 21／協調 16 次元、協調窓 500 ms、標準 SB-SPS 20% 候補、Dueling 単一 Q、MSE。H120+U200 を 50:50 で 300k スロット学習し、`train.json` 内で slot 299999 の U200・H120 を評価する。密度別の評価・描画は各 2 ジョブ。高密度の投入は低密度結果で条件を選抜した後にユーザーが判断する。コマンド上の SB-SPS の手法 ID は `SPS`。

### `iuc_mix33`〜`iuc_mix38` の共通条件

局所 21／協調 16 次元、協調窓 500 ms、標準 SB-SPS 20% 候補、Dueling 単一 Q。6 モデルとも H120+U200 を 50:50 で 300k スロット学習する。`train.json` は slot 299999 の U200・H120 評価までを実行する。評価・描画は各密度 2 ジョブで、高密度は低密度結果で上位条件を選抜した後に実行する。

### `iuc_mix27`〜`iuc_mix32` の共通条件

標準 SB-SPS 20% 候補、`local_coop`、単一 Q ヘッド、Dueling、MSE。H120+U200 を 50:50 で 300k スロット学習する。各 `train.json` は学習後に低密度評価を実行し、高密度評価は密度別バッチで個別に実行する。

### `iuc_mix22`・`iuc_mix26` の保存済み `slot 269999` 検証

- 学習曲線解析により、全モデル共通で 272k〜296k に U200 の急落・高 Loss 期が直撃していることが判明。`slot 299999` 時点で高密度平均が基準超えだった `iuc_mix22` (`_win500`, 4-Avg `78.59%`, High `66.40%`) および `iuc_mix26` (`_win500_rcoop`, 4-Avg `78.49%`, High `66.46%`) について、ピーク直後の `{evaluate,plot}_slot269999_{low,high}_density.json`（各 2 ジョブ、`--agents Propose`）を追加した。
- 4 シナリオ評価で劣位が確定した `iuc_mix21/` (`77.92%`)、`iuc_mix23/` (`78.42%`, U200 Hold `51.7%` 低下)、`iuc_mix24/` (`77.50%`)、`iuc_mix25/` (`77.97%`) のバッチは整理削除済み。

### `iuc_mix14` の保存済みチェックポイント検証

- `{evaluate,plot}_ckpt_compare_{low,high}_density.json` は slot 269999 と 239999 を比較する。各バッチは 2 シナリオ × 2 slot の 4 ジョブ（`slot 269999` は 4 条件平均 `78.74%` で暫定首位）。
- `dynhold` バッチは 4 条件平均 `77.97%`（強制解除過多による高密度悪化）で不採用確定のため整理済み。
- 評価・描画ともに `--agents Propose` を指定し、描画は対応するキャッシュを読む。

### 整理履歴（2026-12-15）

- 4 シナリオの評価が完了した `iuc_mix9/`、`iuc_mix10/`、`iuc_mix13/`、`iuc_mix15/`〜`iuc_mix20/` のバッチを整理した。全 10 モデルの PRR は V2VSimulator の `docs/ai/handoff.md` に記録した。保存済み重みを追加検証する `iuc_mix14/` は継続する。

### 整理履歴（2026-12-14）
- 4 シナリオ評価完了により `iuc_mix`（4 条件平均 `78.68%`）を下回った劣位モデル・比較バッチを整理削除：`iuc_mix/evaluate_policy_compare_{low,high}_density.json`（`normalized_q_boltzmann`・`movet005`）、`iuc_mix3/`（$\lambda=1.0$: `77.55%`）、`iuc_mix7/`（`_coop_cand`, $\lambda=1.0$: s299999 `78.27%` / s269999 `78.53%`）、`iuc_mix8/`（`_coop_cand`, $\lambda=2.0$: `77.89%`）、`iuc_mix11/`・`iuc_mix12/`（`_factored_uh`: `76.44%` / `76.56%`）。

### `iuc_mix` 低密度推論スイープ（完了）

- 評価・描画はそれぞれ `(p, T) = (0.95, 0.01), (0.90, 0.01), (1.00, 0.02), (0.95, 0.02)` を U200 / H120 で実行した。描画バッチ ID は `52c5f8c91d274ae2b4d10846d7bba6ba`。
- `evaluate_low_density.json`・`plot_low_density.json` の基準 `p=1.00, T=0.01` が両シナリオで PRR 首位。スイープバッチおよび劣位確定の推論変種（`no_same_slot`・`topk3`）は実行用ディレクトリから整理済み。元の評価・描画定義はコミット `4471c10` / `6f34d3f` にある。

### `iuc_mix` の評価 10 シード

- `iuc_mix/` に `evaluate_10seeds_{low,high}_density.json` と `plot_10seeds_{low,high}_density.json` を配置。測定は 2 シナリオ × 10 シードで各 20 ジョブ。描画は各 2 ジョブ。低密度は Urban 200 → Highway 120、高密度は Urban 500 → Highway 300 の順。
- 評価シードは `10000`〜`10009`。各ジョブは `--analysis-only` を使用し、通信ウォームアップは Highway 10,000 ステップ、Urban 20,000 ステップ、測定は両方 100,000 ステップ（1 ms/step）。学習済み slot 299999 と既存の推論設定を使用する。
- SB-SPS・IPMI・FHIR は同一シナリオ・同一シードのキャッシュを共有する（`iuc_mix/plot*.json` は `--agents SPS FHIR IPMI Propose` で 4 手法を一括描画）。シード 10000 は既存の単一シード測定とチェックポイント・設定が一致すればキャッシュを再利用する。
- 測定が完了したら対応する描画バッチを実行する。`plot_evaluation.py --analysis-only --analysis-seeds ...` は単一シードの保存済み測定を読み込み、シナリオ・手法ごとに `_10seeds_<ハッシュ>` を付けたディレクトリへ図表とシード別・平均・標本標準偏差を保存する。欠けている測定はシードを明示したエラーになる。

### SB-SPS・IPMI・FHIR の評価 10 シード比較

- `baseline/evaluate_10seeds_{low,high}_density.json` は SB-SPS/IPMI/FHIR × 2 シナリオ × 10 シードを独立測定する（各 60 ジョブ）。評価シードと通信ウォームアップ・測定時間は提案法の 10 シードバッチと同じ。保存済みの共通ベースラインを再利用できる。
- 測定完了後、`plot_evaluation.py --agents SPS IPMI FHIR --analysis-only --analysis-seeds 10000 10001 10002 10003 10004 10005 10006 10007 10008 10009` に対象シナリオと台数を指定すると、3 手法を同じ図に描画し、シード別 PRR・平均・標本標準偏差を `baseline/<無線プロファイル>/analysis_10seeds_<ハッシュ>/` に保存する。

### 整理履歴（2026-11-28〜29）
- 不採用確定・廃止済みバッチを削除・剪定済み：`uni_mix/{evaluate,plot}_top50_low_density.json`、`uni_mix3/{evaluate,plot}_iuc_low_density.json`、`uni_mix3/t001` の `p=0.9`、`uni_mix3/expq_boltz` の劣位条件（`top=100` 全 4 ファイル・`p=0.9` 全件・`top=50:p=0.95`）、および機能削除済みの `uni_mix3/evaluate_info_limits_low_density.json`。
- 連続指数保持 `expected_q_boltzmann` の高密度 6 ジョブが完走し、旧 TR 37.885 プロファイルにおける 0-byte 首位 **`p=1.0, T=0.01, top=50`**（4 条件平均 `+1.84 pp`）を確定。その後、TR 37.885 v2＋NR 下位層修正を完了し、新提案モデル **`iuc_mix`（MCS 9・20 PRB・TBS 389 B、2 bit×200 CSR 協調復号マップ、8 方角 One-hot 軽量 MLP、`local_coop` 2 本柱 Masked Residual Gated Fusion）** のバッチ（`iuc_mix/train.json`・`evaluate_low_density.json`・`plot_low_density.json`）および `baseline/evaluate_mcs9_{low,high}_density.json` を整備済み。
- ユーザー承認により `iuc_mix` の H300/U500 の評価・描画定義を先行作成。低密度バッチと同じ 1 条件を使用し、実行は学習済み slot 299999 と低密度結果の確認後。

```bash
python3 scheduler.py submit-batch jobs/V2VSimulator/baseline/evaluate_low_density.json --dry-run
```
