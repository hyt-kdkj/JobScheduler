# JobScheduler

既存のバッチ JSON を展開し、SSH の踏み台 `hpcgate` から **Slurm の `sbatch` 経由**でジョブを投入します。計算ホストへ SSH で直接ジョブを起動する処理と、cron による定期投入は停止しました。Slurm が待機・実行枠・依存関係を管理するため、投入後にこの PC を起動し続ける必要はありません。

## 使い方

```bash
# 内容確認のみ。SSH 接続・ジョブ登録なし
python3 scheduler.py submit-batch jobs/V2VSimulator/iuc_mix/train.json --dry-run

# 既存 JSON を Slurm に投入
python3 scheduler.py submit-batch jobs/V2VSimulator/iuc_mix/train.json

# 状態確認。SLURM 列は Slurm ジョブ ID
python3 scheduler.py status
python3 scheduler.py status --all
python3 scheduler.py info JOB_ID

# ログ保存・キャンセル。JOB_ID は既存の先頭8桁でも可
python3 scheduler.py logs JOB_ID --lines 1000
python3 scheduler.py logs --running --lines 1000
python3 scheduler.py cancel JOB_ID
python3 scheduler.py cancel --batch BATCH_ID
python3 scheduler.py cancel --all

# ローカル登録だけ行ったジョブを、後から Slurm に送る
python3 scheduler.py submit-batch jobs/V2VSimulator/iuc_mix/train.json --queue-only
python3 scheduler.py dispatch

# 計算を起動せず、Slurm のノード状態を確認
python3 scheduler.py gpus
```

`--queue-only` のジョブは `dispatch` までローカルに留まります。`sbatch` 登録後の待機ジョブは Slurm が自動起動します。同じ JSON の再投入は別ジョブを追加します。状態確認やログ取得から新しい計算を起動することはありません。既存の `matrix`、`parameters`、`--project`、`--host`、`depends_on` を使えます。

## 現在の割り当て方式

- 投入先は `hpcgate`、パーティションは `GPU`、実行時間の上限は72時間です。
- 計算対象は **glockenspiel・xylophone0・xylophone1**。それ以外のノードには投入しません（`xylophone3` の RTX 5070 Ti は現行 TensorFlow 2.20 で `CUDA_ERROR_INVALID_PTX` となるため除外済み）。ノード選択は Slurm が行うため、従来の GPU 性能順でホストを選ぶ方式とは異なります。
- 現環境は GPU GRES が未登録なので、**1つの Slurm 割り当てでノードを占有し、その中で最大4ジョブを実行**します。3ノードで最大12並列です。実際の並列数は他ユーザーの割り当て・VRAM・ジョブ条件によって変わります。Slurm 上は割り当てごとに1ジョブと表示されます。
- `--host xylophone0` などで実行ホストを限定できます。GPU は割り当てノード内で確認し、P100・RTX 5070 Ti の除外、VRAM 要件、外部計算の有無を確認して選びます。GPU が使用できない場合はジョブを失敗にし、他ノードへ直接起動することはありません。
- xylophone3 の RTX 5070 Ti は TensorFlow の GPU 認識まで確認済みです。現行 TensorFlow は compute capability 12.0 向けの事前コンパイル済み CUDA カーネルを含まず、初回に PTX からのコンパイルで30分以上かかる可能性があるという警告が出ます。学習全体の動作確認は別途必要です。
- Slurm のメモリ設定は一部ノードで `RealMemory=1` のため、既定ではメモリ要求を付けません。管理者による修正後、必要に応じて `slurm.mem` を設定してください。

`hosts.json` の `slurm` が共通設定です。バッチの `defaults.slurm` または各ジョブの `slurm` で上書きできます。

```json
{
  "defaults": {
    "project": "V2VSimulator",
    "slurm": {"time": "12:00:00", "cpus_per_task": 1}
  },
  "jobs": [
    {"name": "example", "command": "python3 train_propose.py --scenario highway --method 0 --step 20"}
  ]
}
```

設定可能な項目は `partition`、`time`、`exclusive`、`cpus_per_task`、`account`、`qos`、`mem`、`gres`、`jobs_per_node` です。現実装では `exclusive=true` が必須です。`jobs_per_node` は1〜4の整数で、同梱の `hosts.json` では4が既定です。時間は `HH:MM:SS` または `D-HH:MM:SS`、60秒超〜72時間までです。終了時の片付けのため、時間上限の60秒前に停止処理を始めます。現在のクラスタで `gres=gpu:1` を指定すると Slurm に拒否されます。

### 複数ジョブを同じノードで実行する条件

同じ `dispatch`／`submit-batch` 時点で待機しているジョブのうち、プロジェクト・実行環境・許可ホスト群・ホスト指定・Slurm 設定が同じものを `jobs_per_node` 件までまとめます。共通設定と候補ホストの `max_jobs_per_host`（既定4）に、設定した件数分の枠が必要です。別々のバッチでも、その時点で待機していれば対象です。既に起動した割り当てへ後から追加することはしません。既定設定では、該当する5件を4件と1件に分けて投入します。

依存関係があるジョブ・他ジョブの依存先・`mem`／`gres` を明示したジョブは単独で投入します。`jobs_per_node: 1` で明示的に単独実行できます。共有割り当て内のジョブを依存先とする新規ジョブは、その依存先が完了してから投入してください。

共有割り当て内のジョブは Slurm ID を共有し、JobScheduler の ID・ログ・終了状態・コンテナはジョブごとに持ちます。**個別に止める場合は `scheduler.py cancel JOB_ID` を使ってください。** `scancel SLURM_ID` は割り当て全体を止めます。個別のジョブが終了・失敗・タイムアウト・キャンセルされても、他のジョブは継続します。全ジョブの終了処理後にノードを解放します。

GPU が複数ある場合は別々の空き GPU を優先します。同じ GPU を共有するときは `max_jobs_per_gpu`（既定4）を上限とし、空き VRAM から `gpu_memory_headroom_mib`（既定1024 MiB）を引いた範囲に要求 VRAM の合計が収まることを確認します。CPU は実行するジョブ間で分割し、TensorFlow の GPU メモリ増加モードを有効にします。実際の VRAM 使用量が要求値を超えるとメモリ不足になり得ます。大きいモデルは単独実行か、適切な `min_free_gb` を指定してください。

### GPU の実測構成

2026-12-07 の調査結果です。`python3 scheduler.py gpus` でコンテナを起動せずに最新の使用状況を再確認できます。UUID・ドライバ版は [gpu-resources.json](gpu-resources.json) に保存しています。

| ホスト | GPU | 枚数 | VRAM / 枚 |
|---|---|---:|---:|
| glockenspiel | RTX 5000 Ada Generation | 1 | 32760 MiB |
| xylophone0 | GTX 1080 Ti | 3 | 11264 MiB |
| xylophone1 | GTX 1080 Ti | 3 | 11264 MiB |
| xylophone3 | RTX 5070 Ti | 1 | 16303 MiB |

全ホストとも1ソケット・約64GBのホストRAMです。Slurm は `CR_SOCKET`、GPU パーティションは `OverSubscribe=NO`、GPU GRES は未設定です。独立した Slurm ID を1ホストに複数割り当てる運用には、管理者による CPU/GPU 資源設定の変更が必要です。現在の方式は1つの占有割り当て内で最大4件を実行します。

依存関係は Slurm の `afterok` に変換し、親の終了を待たずに子も登録します。依存先の失敗・キャンセル時は子もキャンセル対象になります。`sacct` が無効な環境でも、共有 HOME に結果とログを保存します。Slurm から既に記録が消え、終了結果も保存されていなければ `unknown` と表示します。

## コンテナと終了処理

Slurm の割り当て後に、ノード上でテンプレートから専用コンテナを準備します。従来の Docker 環境・ドライバ互換ライブラリ・SAN マウントを引き継ぎます。tmux は作成しません。テンプレートは準備後に不要なら停止し、ジョブ専用コンテナは正常終了・異常終了・キャンセル時に所有ラベルを確認して削除します。

Docker はデーモン経由のため、`sbatch` で起動するだけでは Slurm の cgroup に自動所属しません。本実装ではノード占有、CPU affinity の反映、終了シグナルでの削除、およびコンテナ内の時間制限を使います。ホスト障害・強制 SIGKILL 直後の削除までは保証できず、コンテナ内の時間制限が残存計算を止める補助になります。厳密な資源管理が必要な場合は、管理者と Docker／Slurm の連携方式を決める必要があります。

ソース・モデル・出力は従来どおり各ホストから見える SAN 上に置いてください。マウント外のコンテナ内だけに保存した出力は削除時に失われます。

## 履歴と通信障害

既存の SQLite 履歴は保持します。旧方式の未完了ジョブが残っている場合も、自動で Slurm に再投入しません。旧ジョブの状態・ログ参照とキャンセルは引き続き可能です。今回の切り替え時点ではローカルキューに旧方式の未完了ジョブはありませんでした。

Slurm のジョブ定義・実行スクリプト・結果・ログは SSH 先の `~/.local/state/job-scheduler/slurm/<JOB_ID>/` に保存します。別 PC からも同じ共有履歴を取得できます。`info` で Slurm ID と保存した実行設定を確認できます。

投入前に一意な ID を共有側に記録し、SSH 応答の喪失時も同じ ID は重複投入しません。`sbatch` の結果が不明な場合は `unknown` とし、自動再投入を止めます。Slurm に残っている名前 `js-<JOB_ID>` から ID を回収します。`unknown` が消えない場合は、コンテナと Slurm の実行有無を調べてから再投入してください。

踏み台の認証済み SSH 接続の再利用と接続失敗時の待機処理は維持しています。通常の投入・状態確認は hpcgate のみを使い、各計算サーバーへの接続集中を避けます。結果の自動 rsync は無効です。

テスト：`python3 -m unittest test_slurm test_scheduler test_ssh_gateway test_stop_containers -q`

<details>
<summary>旧 SSH／tmux 方式の資料（現在の設定には適用しません）</summary>

# JobScheduler

ローカル PC から SSH 先の GPU に学習ジョブを投入します。性能の高い GPU を優先し、**各サーバー合計で最大2ジョブ、1 GPU 最大2ジョブ**まで実行します。計算サーバーへの SSH は投入・確認時だけ接続します。踏み台への認証済み接続は短時間再利用します。

## 普段の使い方

以下はローカルの `JobScheduler/` で実行します。

```bash
cd ~/workspace/JobScheduler

# method 0 の学習を一括投入（highway / urban の2件）
python3 scheduler.py submit-batch jobs/V2VSimulator/method-0/train.json

# 状態を確認（新しいジョブは開始しない）
python3 scheduler.py status

# 空き GPU を確認して、待機中のジョブを投入
python3 scheduler.py dispatch

# 実行中の全ジョブの末尾1000行をファイルに保存
python3 scheduler.py logs --running --lines 1000
```

**待機ジョブを進めるには `dispatch` を使います。同じ JSON を再投入すると、別のジョブが追加されます。** GPU が空いた瞬間に自動起動する仕組みではありません。この PC では cron が15分ごとに `dispatch` を実行します。

サーバー全体の同時実行上限は `hosts.json` の `max_jobs_per_host`（旧設定では2）で設定します。全プロジェクト・全GPUの予約中・実行中・停止処理中・状態不明のジョブを合算し、枠が空くまで追加投入を待たせます。各 `hosts` 要素でホスト別にも設定できます。既に上限を超えて動いているジョブを自動停止することはありません。`gpus` の各ホスト行に `jobs=使用枠/上限` を表示します。同じ設定を使う別PCからの投入も、サーバー側のロック内で上限を確認します。

### 登録だけする・内容を確認する

```bash
# 内容確認だけ。登録・SSH 接続なし
python3 scheduler.py submit-batch jobs/V2VSimulator/method-0/train.json --dry-run

# ローカルのキューに登録だけ。次の dispatch で共有・投入される
python3 scheduler.py submit-batch jobs/V2VSimulator/method-0/train.json --queue-only

# 1件だけ投入
python3 scheduler.py submit --name highway_propose_step20 \
  'python3 train_propose.py --scenario highway --method 0 --step 20'
```

`--queue-only` でも、次の定期実行では投入対象になります。

### V2VSimulator のジョブ定義

現行バッチは [jobs/V2VSimulator/](jobs/V2VSimulator/README.md) にあります。実行プロジェクトは `V2VSimulator` で、SSH先の `~/workspace/V2VSimulator` をコンテナ内の `/workspace/V2VSimulator` にマウントします。ソースやモデルは各SSH先で参照できるように配置してください。

バッチ JSON の `defaults` または各ジョブに実行プロジェクトを指定できます。優先順位はコマンドの `--project` → 各ジョブの `project` → `defaults.project` → `hosts.json` の `default_project` です。ジョブ登録時の環境設定は共有キューにも保存され、別PCや定期実行でも使われます。

### ホストのドライバを変更せず GPU 環境を修復する

`prepare_gpu_environment.py` を計算ホストで実行すると、指定した `docker-shell.sh` をバックアップし、GPU の生成設定をホスト別の `~/.cache/job-scheduler/<hostname>/` に保存するよう変更します。共有 HOME 上で別ホストのデバイス設定が混ざることを防ぎます。

```bash
# 計算ホストで実行（スクリプトは事前に転送）
python3 prepare_gpu_environment.py ~/workspace/V2VSimulator-revision/docker-shell.sh

# カーネルドライバが 580.173.02、システムのライブラリが別版の場合
python3 prepare_gpu_environment.py --install-driver-version 580.173.02

# glockenspiel: カーネル580.178.04、システムのライブラリ580.196.07の場合
python3 prepare_gpu_environment.py --install-driver-version 580.178.04
```

互換ライブラリは NVIDIA 公式パッケージの SHA-256 を検証してから `~/workspace/.job-scheduler/nvidia-driver-<バージョン>/lib/` に展開します。ホストのパッケージやドライバは変更しません。修正済みの起動スクリプトは、稼働中のカーネルドライバと一致するこのディレクトリがあれば、読み取り専用でコンテナにマウントします。対応する配布パッケージを確認済みのバージョンだけを指定できます。現在は `580.173.02` と `580.178.04` に対応しています。システムのライブラリだけが更新されても、稼働中ドライバに一致する専用ライブラリを使い続けられます。

次の `gpus --project V2VSimulator` は停止中のテンプレートにも起動スクリプトを実行し、現在のデバイスとマウント設定を反映します。コンテナが再作成された場合、次のジョブで実行用イメージの初回作成が発生することがあります。

### 状態・ログ・キャンセル

`JOB_ID` は `status` の左端の ID、`BATCH_ID` は投入時の `Batch ...` の値に置き換えます。どちらも一意な先頭部分で指定できます。

| 操作 | コマンド |
|---|---|
| 失敗・キャンセル済みも表示 | `python3 scheduler.py status --all` |
| SSH 接続せず、手元の状態だけ表示 | `python3 scheduler.py status --local` |
| 状態確認と待機ジョブの投入 | `python3 scheduler.py status --dispatch` |
| コマンド・実行先・Batch ID の詳細 | `python3 scheduler.py info JOB_ID` |
| 1件のログを保存（終了後も可） | `python3 scheduler.py logs JOB_ID --lines 1000` |
| 1件をキャンセル | `python3 scheduler.py cancel JOB_ID` |
| 消えた監視を稼働中コンテナに付け直す | `python3 scheduler.py recover JOB_ID [JOB_ID ...]` |
| バッチ全体をキャンセル | `python3 scheduler.py cancel --batch BATCH_ID` |
| 全プロジェクトの未完了ジョブを一括キャンセル | `python3 scheduler.py cancel --all` |
| GPU の使用状況を確認 | `python3 scheduler.py gpus` |

`cancel --all` は共有キューの最新情報を取得し、全プロジェクト・全バッチの待機中ジョブをキャンセルして、実行中ジョブには停止を要求します。完了済みの履歴は変更しません。ジョブ ID や `--batch` とは併用できません。停止の完了は `status` で確認できます。

`status` は **正常終了 → 実行中 → 待機中** の順に表示します。同じグループ内は登録順で、失敗・キャンセル済みと、終了から2日（48時間）以上経ったジョブは通常非表示です。実行中・待機中・状態不明などの未完了ジョブは古くても表示します。`--all`で古い履歴と失敗・キャンセル済みも表示できます。失敗ジョブは正常終了の次、キャンセル済みは末尾に表示します。履歴は保持され、`info JOB_ID`やログ取得も引き続き利用できます。`ELAPSED` は待機時間を含まない実行時間です。

状態確認は同じホストのジョブを1回の SSH 接続にまとめ、ホスト間では並列に実行します。共有履歴は変更分だけをまとめてローカルに保存します。接続先が応答しない場合はタイムアウトまで待つため、すぐ表示したい場合は `status --local` を使ってください。

`hosts.json` の `ssh_gateway` は踏み台への接続をまとめる設定です。現在は `hpcgate` を指定しています。複数の計算サーバーへ接続しても、踏み台では認証済みの SSH 接続1本を再利用し、利用がなくなって60秒後に自動切断します。計算サーバー側の接続共有は無効のままです。ユーザーの `~/.ssh/config` は変更しません。

踏み台への新規接続はローカルユーザー単位のロックで1件ずつ認証し、別チェックアウト・別 `--state-dir` の操作も集中を防ぎます。接続失敗時は60秒・120秒・240秒…最大600秒の待機期間を全コマンドで共有します。待機中は踏み台へ接続せず、同じ踏み台を通る別ホストへの接続先切り替えも行いません。接続が成功すると待機時間をリセットします。共有接続が消えた場合も、転送処理から勝手に新規接続を作らず、次の操作でロック内から再接続します。

制御用ソケット・ロック・待機情報は、そのPCの一時ディレクトリ内にある、ユーザーだけがアクセスできる `job-scheduler-gateway-<UID>/` に置きます。別PCや通常の手動SSHはこの制限に含まれません。別の踏み台を使う場合は `ssh_gateway.host` を変更し、踏み台を使わない環境では `ssh_gateway` を削除してください。

スケジューラの同時 SSH 接続数は、`hosts.json` の `max_ssh_connections` で制限します（既定は各ホスト1接続）。各 `hosts` 要素にも指定でき、そのホストだけ上限を変更できます。同じ `--state-dir` を使う手動コマンド・cron・結果の rsync 間で接続枠を共有し、枠が埋まっている要求は SSH を起動せず待機します。別ホストへの接続は並行できます。別PC・別状態ディレクトリ・手動の SSH・`stop_containers.py` の接続はこの制限に含みません。実行中ジョブの数は `max_jobs_per_host` と `max_jobs_per_gpu` で別途制限します。

`status`・ログ取得・共有キューの読み取りは、SSH接続枠の待機を最大2秒、SSH応答の待機を1要求あたり最大15秒に制限します。取得できないホストは保存済みの状態と短いエラーを表示し、共有キューを取得できない場合もローカル履歴の表示を続けます。表示全体の時間は共有キューの接続先切り替えや複数段階の処理により長くなる場合があります。読み取りはコンテナ準備・停止用のサーバーロックを待たず、原子的に保存された記録を参照します。キャンセルを含む状態確認は更新処理として従来のロックを維持します。

`AGENTS`列には、コマンドから判別した`LSTM`・`Transformer`などの手法名を表示します。比較ジョブは`SPS+IPMI+LSTM`のように表示し、判別できないコマンドは`-`になります。登録済みのジョブにも反映され、同じジョブ名でも手法を区別できます。

| STATE | 意味 |
|---|---|
| `succeeded` / `failed` | 正常終了（EXIT 0）/ 失敗 |
| `running` | 実行中。初回の環境イメージ準備も含む |
| `reserved` / `dispatching` | GPU 確保済み / 投入処理中 |
| `queued` | 実行枠や VRAM の空き待ち |
| `cancelling` / `cancelled` | 停止処理中 / キャンセル済み |
| `unknown` | 状態不明。残った処理やコンテナを確認する |

- ログは `logs/current/ジョブ名_ID.log` に保存し、本文はターミナルに表示しません。`--output-dir logs/checkpoint` で保存先を変更できます。同じファイルは取得のたびに上書きし、取得量は各ジョブ末尾256 KiBまでです。
- キャンセルはそのジョブ専用のコンテナを停止します。停止完了は `status --all` で確認してください。
- 通信失敗だけではジョブを失敗扱いにしません。`connection_error` が出たら、後で `status` を再実行してください。
- tmux が消えても、ジョブ専用コンテナの所有ラベルと稼働を確認できれば `running` と表示し、ログは Docker から取得します。`recover JOB_ID` で終了コードの回収とキャンセル処理を含む監視を付け直せます。学習コマンドの再実行やコンテナの再起動は行いません。コンテナも既に消えている場合は終了結果を断定できないため、`unknown` を維持します。`logs --running` は `unknown` のログも保存します。

## バッチ JSON

`matrix` の組合せごとに `name` と `command` を展開します。

```json
{
  "jobs": [
    {
      "name": "{scenario}_propose_{step}",
      "command": "python3 train_propose.py --scenario {scenario} --method 0 --step {step}",
      "matrix": {
        "scenario": ["highway", "urban"],
        "step": [30, 40, 50, 60, 70, 80]
      }
    }
  ]
}
```

トップレベルの `parameters` は、全ジョブ共通の引数リストを指定します。例えば `"parameters": {"methods": [0, 3, 4]}` とし、コマンドに `--method {methods}` と書くと、`--method 0 3 4` に展開されます。`matrix` と違ってジョブ数は増えません。
各要素は1つのシェル引数として引用されるため、プレースホルダーはコマンド内で引用符で囲まずに使ってください。値は空でないスカラーのリストで指定し、`matrix` と同じ変数名は使えません。

`jobs` に異なるコマンドを複数並べても構いません。各ジョブの `host` で実行先を限定し、`min_free_gb` で必要 VRAM（既定2 GiB）を指定できます。トップレベルの `defaults` は全ジョブ共通の省略値です。

同一バッチ内の依存関係は `depends_on`（依存先ジョブ名のリスト、`matrix`・`parameters` のプレースホルダー展開対応）で指定できます。依存先がすべて `succeeded` になると後続ジョブが空き GPU へ自動で並列投入され、依存先が `failed` または `cancelled` になった場合は後続ジョブも連鎖的に自動キャンセルされます（SAN 共有キューにも保持されます）。単発ジョブは `submit --depends-on JOB_ID ...` で既存ジョブへ依存させられます。保存後は `--dry-run` で確認してください。

ジョブ名は表示用で、モデルの保存先は変更しません。**SAN は全サーバーで共有されるため、同じ保存先への同時書込みに注意してください。**

## 初期設定

- ローカル：Python 3.9 以降と SSH。`hosts.json` の `glockenspiel`、`xylophone0`、`xylophone1` にパスワード入力なしで接続できること。
- 各サーバー：Docker、稼働する NVIDIA ドライバ、tmux、Python 3.9 以降。
- V2VSimulator 本体：サーバー側の SAN 上の `~/workspace/V2VSimulator` に配置。ローカルからの自動転送や Git pull は行いません。

使用する各サーバーでテンプレート用コンテナを準備します。

```bash
ssh glockenspiel
cd ~/workspace/V2VSimulator
./docker-shell.sh start
exit

# ローカルで確認
python3 scheduler.py gpus
```

既定のテンプレートは `v2vsimulator-v2v-dev-1`、作業先は `/workspace/V2VSimulator/Simulator` です。変更する場合は `hosts.json` を編集します。`gpus` やジョブ投入時にテンプレートが存在しなければ、SSH 先の `~/workspace/V2VSimulator/docker-shell.sh start` を自動実行して作成・起動します。既存イメージがあれば再ビルドしません。初回の環境準備は最大30分待機します。停止済みの場合も設定した起動スクリプトで現在のGPU設定を反映します。接続・環境準備・GPU 確認に失敗したサーバーは投入先から外します。

起動スクリプトの場所が異なる場合は、`hosts.json` の共通設定またはホスト設定に `"template_start_script": "~/workspace/V2VSimulator/docker-shell.sh"` を指定してください。

### GPU の割当て

設定済みホストでの優先順は **glockenspiel（RTX 5000 Ada）→ xylophone0・1（GTX 1080 Ti）**。上位のGPUに空き枠や必要なVRAMがない場合は、次のGPUを選びます。P100は投入対象から除外しています。順位は `hosts.json` の設定値で、実測ベンチマークではありません。`marimba` と `xylophone3` は新規投入の対象外です。

1 GPU 最大2ジョブで、起動準備中の予約と外部の GPU 計算プロセスも枠に数えます。投入ごとに使用状況を確認し、必要 VRAM と既定1 GiBの余裕がある場合だけ開始します。`gpus` の `slots` は使用枠、`budget` は追加投入に使える VRAM です。

`max_jobs_per_gpu` と `gpu_memory_headroom_mib` で上限・余裕を変更できます。必要 VRAM は投入判断用で、実行時の使用量を制限しません。割当ては `CUDA_VISIBLE_DEVICES` で行うため、学習コマンドの `--gpu` は省略するか `auto` にしてください。

`excluded_gpu_names` に指定した文字列を名前に含むGPUと、ホスト設定の `excluded_gpu_uuids` に指定したGPUは新規投入から除外し、`gpus` では `EXCLUDED` と表示します。全ホストでP100を除外します。登録済みの待機ジョブにも適用し、実行中のジョブは継続します。

### ドライバ不一致への対応

カーネルドライバと同じ版の `/opt/nvidia-driver-<版>/lib` がコンテナ内にあれば、`LD_LIBRARY_PATH` を自動設定します。各 tmux ウィンドウでの export は不要です。

xylophone0・marimba・xylophone1 には `580.173.02` 用ライブラリを配置済みです。テンプレートを作り直した場合、カーネルも引き続き同じ版なら、対象サーバーで再配置できます。

```bash
docker exec --user 0 v2vsimulator-v2v-dev-1 mkdir -p /opt/nvidia-driver-580.173.02
docker cp ~/.local/share/job-scheduler/driver-libraries/580.173.02/lib \
  v2vsimulator-v2v-dev-1:/opt/nvidia-driver-580.173.02/
```

既存の環境イメージは、全ジョブ終了後に対象キャッシュを削除して更新します。ホストの NVIDIA ドライバ自体が動いていない場合は、この対応では解決しません。現在は `xylophone3` を投入対象から外しています。

## 自動投入（cron）

この PC は `cron-dispatch.sh` を15分ごとに実行し、`dispatch` の後に実行中ジョブの末尾1000行を `logs/current/` に保存します。PC 停止中は動きません。別PCへ clone しても crontab は引き継がれず、定期実行は起動している1台に設定すれば十分です。

```bash
crontab -l
tail -100 ~/workspace/JobScheduler/state/cron-dispatch.log
```

スクリプトは必要に応じて `~/.ssh/agent.env` を読み込みます。再起動後も SSH 認証できる状態にしてください。前回の定期実行が残っている場合は重複実行しません。`dispatch` がエラー終了した場合は、その回のログ取得を省いて追加のSSH接続を避けます。

## 複数 PC・保存先

**PC 同士が SAN に接続されている必要はありません。** 同じ SSH ユーザーと設定を使えば、各PCの `status` が SSH 経由でサーバー側の共有情報を取得します。SAN のロックで同じジョブの二重投入を防ぎます。

`state/` は各PCのローカル情報なので Git 管理不要です。ただし、**`--queue-only` の登録は、そのPCで `dispatch` するまで他PCには公開されません。** 通常の問い合わせ先は glockenspiel で、接続できなければ他の設定済みサーバーを試します。

| 保存物 | 場所 |
|---|---|
| ローカルのキャッシュ・未公開キュー | `state/queue.sqlite3` |
| SAN の共有キュー | `~/.local/state/job-scheduler/shared/` |
| サーバー別のログ・状態 | `~/.local/state/job-scheduler/<hostname>/<全ジョブID>/` |

コード・設定・バッチ定義は Git で管理できます。履歴を JSON に保存する場合は次を使い、commit / push は手動で行います。

```bash
python3 scheduler.py export            # 手元の履歴を jobs/history.json に保存
python3 scheduler.py export --refresh  # サーバーの最新状態を取得して保存
```

## コンテナと tmux

指定した SSH 先のテンプレートコンテナを一括停止するには、以下を実行します。既定の対象は `glockenspiel`・`marimba`・`xylophone1`・`xylophone3` の `v2vsimulator-v2v-dev-1` です。停止後もコンテナを保持して再利用します。既に停止済み・存在しない場合は処理不要として扱い、一部のサーバーで失敗しても残りを処理します。

```bash
# 対象の確認だけ（SSH 接続なし）
python3 stop_containers.py --dry-run

# 既定の4台で停止（削除しない）
python3 stop_containers.py

# サーバーやコンテナ名を指定
python3 stop_containers.py marimba xylophone1 --container v2vsimulator-v2v-dev-1
```

従来の `remove_containers.py` も停止だけを行います。テンプレートの停止ではコンテナ ID と保存済みの環境イメージが維持されるため、毎回のビルドや環境イメージの作り直しは不要です。既に削除したテンプレートは、次の GPU 確認やジョブ投入時に自動再作成します。元の Docker イメージが残っていれば、再ビルドは不要です。

シミュレーションはジョブ専用のコンテナインスタンス（`job-scheduler-<ID>`）で実行し、正常終了・異常終了・キャンセル後に `--rm` と所有ラベルの確認付き削除で片付けます。

「テンプレート」は Python・SUMO などの実行環境とマウント設定の複製元です。計算を動かす常駐コンテナとしては使いません。GPU確認後・実行用イメージの準備後・ジョブ終了後には、不要なテンプレートを自動停止します。確認や準備に失敗した場合も停止を試みます。停止済みコンテナと環境イメージはディスク上に保持し、次のジョブで再利用します。テンプレートの停止は独立したジョブ用コンテナを停止しません。

テンプレート内に手動の Python・SUMO・シェルスクリプトなどが残っている場合は自動停止を見送ります。`sleep infinity` と対話シェルだけの場合は停止するため、開いていた対話シェルは切断されます。手動シミュレーションもジョブとして投入してください。停止失敗はジョブの終了結果を変更せず `template_cleanup_error` に記録します。

ジョブは初回に保存した環境イメージを再利用します。初回準備には数分以上かかる場合があります。テンプレート由来の Compose 管理ラベルは無効にし、元プロジェクトの Compose 操作との干渉を防ぎます。

手動計算と共用していた旧版ジョブの無条件停止を回避する互換処理として、リモートヘルパーの `protect_templates` アクションも残しています。専用コンテナの所有ラベルと稼働を確認してから実行要求をバックアップし、旧版が終了時に読み直すテンプレート停止先を、そのジョブ自身のコンテナへ変更します。実行中の学習・評価は再起動しません。

環境イメージはテンプレートのコンテナ ID ごとに1つです。依存関係やライブラリを変更したら、全ジョブ終了後に対象キャッシュを削除すると次回作り直します。`hosts.json` の `runtime_image` で準備済みイメージを指定することもできます。

tmux は各サーバーの専用ソケットに `jobs` セッションを1つ使い、ジョブごとのウィンドウを終了時に閉じます。SSH 先で画面を見るには次を使います（通常の `tmux ls` には表示されません）。

全ジョブ終了後も管理用の `overview` ウィンドウと共有セッションは1つ残ります。ジョブごとのセッションやウィンドウが蓄積する設計ではありません。コンテナの削除に失敗した場合は `cleanup_error` を表示し、状態を `unknown` として保持します。

```bash
tmux -L job-scheduler attach -t jobs
```

結果は SAN 上に保存し、自動 rsync は無効です。マウント外にだけ保存したファイルはコンテナ削除時に消えます。ログと実行履歴は残ります。

開発用テスト：`python3 -m unittest -v test_scheduler.py`（隔離した tmux と偽 Docker を使用）。

</details>
