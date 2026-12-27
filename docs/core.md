# UI を止めても記録を続ける：合成走行のローカル実験

プロセス分離・保存周期・停車条件の開発機向け検証。`glt.core` だけが合成入力と SQLite の書き手を持ち、画面・CLI は別プロセスから読みます。**合成データ専用**です。実機接続、TF2 の検証、競技計時、PB、外部送信、AI 実行はしません。

## 起動と再接続

macOS / Linux、Python 3.11 以上。リポジトリ直下で、一時的に使う専用ディレクトリを 2 つ作ります。

```sh
export PYTHONPATH=src
if base=$(mktemp -d) && base=$(cd "$base" && pwd -P) &&
   mkdir -m 700 "$base/run" "$base/logs"; then
  python3 -m glt.core --demo --runtime "$base/run" --root "$base/logs" --mode STREET &
  core_pid=$!
fi
```

`READY` が出たら、同じシェルで実行します。`status` は毎回別のプロセスです。最初の有効入力後に `session_id` を変えずに `seq` と受信件数が進むことを確認できます。

```sh
python3 -m glt --runtime "$base/run" status
python3 -m glt --runtime "$base/run" status --public
```

起動後 5 秒間は入力なし。その後は静止 8 秒、移動 10 秒、全断 2 秒を繰り返します。初期確認を試すには起動時に `--start-delay-ms 30000`、すぐ入力を始めるには `--start-delay-ms 0`。受信は 40 ms 間隔で、処理が遅れた分を複製して埋めません。受信後 250 ms を超えた値は項目別に `null` になります。

## 閉鎖コースの合成 2 周を実時間で再生する

通常の `--demo` と別の選択肢です。先に通常の core を終了し、同じ専用ディレクトリを使う場合は次のように起動します。自分の PC の非公開画面で使う検証用で、実車設定・実測・実走 PB には使いません。

```sh
python3 -m glt.core --demo --replay-pair --runtime "$base/run" --root "$base/logs" &
core_pid=$!
```

`READY` の後、`python3 -m glt --runtime "$base/run" status` で状態を確認します。架空の 1,800 m コースで `glt.analysis --demo` と同じ 3 周目・4 周目を **1 回だけ** 再生します。計時・表示・記録は同じ観測を使います。最初の観測まではファイルを作らず、以後は 1 個の SQLite に両周の記録を順に加えます。別の完成済みファイルを作っておくことはありません。

|起動後の経過秒|非公開の `timing.state`|見方|
|---|---|---|
|0 ～ 1.000 未満|`waiting`|まだ観測なし。|
|1.000 ～ 71.415 未満|`running`|3 周目。比較元がないので差・予測・前周・ベストは `null`。|
|71.415 ～ 72.415 未満|`hold`|3 周目の結果を保持。次の出発点までは観測なし。|
|72.415 ～ 145.255 未満|`running`|4 周目。完走済みの 3 周目を比較元に固定。|
|145.255 以降|`complete`|4 周目を確定して自動で REC を終了。結果と `session_id` を残し、core は応答を継続。|

- `t_ms` は core の経過時間、`timing.elapsed_ns` と `distance_m` は直近の実際の観測点の周内時間と中心線上の距離です。表示更新は 40 ms 刻みで、途中の観測も元の時刻で順に保存します。先の点を近いという理由で表示しません。`splits_ns` は 600 / 1,200 / 1,800 m の通過までの累積時間、`split` と `split_ns` は直近の通過番号と累積時間。未通過は `null` です。
- `previous_ns` と `best_ns` はこのセッション内だけ。`delta_ns` は同じ距離での今回 − 前周、`predicted_ns` は前周合計にその差を足した予測です。比較できない時は表示しません。停止時に過去の予測で補いません。終了後もタイムは残りますが、速度などは最後の観測から 250 ms を過ぎると消えます。
- 専用入力は `CIRCUIT`、全項目 `MAX` 固定です。`gps_hz: null` は観測点が距離基準で一定 Hz ではないためです。変速段も合成記録の値で、車両設定からの推定ではありません。`--settings-root`、別モード・別保存周期や開始待ちの指定はできません。早送りもありません。`timing` と `replay_pair` は `live.sock` には配信しません。
- 操作は `stop --confirm` と `privacy --confirm` のみです。途中停止・保存異常は `invalid`、プライバシー中は計時も非表示。途中で終了した周は無効で、両周がそろわない記録や強制終了からの復旧分は比較対象になりません。やり直す場合は core を終了して改めて起動します。

`complete` の `session_id` を使い、同じ記録を再読できます。HTML は未使用の出力先を指定します。最後のコマンドは送信しないローカルプレビューです。

```sh
printf 'session_id: '; IFS= read -r id
python3 -m glt.library --root "$base/logs" inspect "$id"
python3 -m glt.analysis --session "$base/logs/$id.sqlite3" --output "$base/$id.html"
python3 -m glt.coach --session "$base/logs/$id.sqlite3" --lap 4 --sector 2 --question difference
kill -TERM "$core_pid" && wait "$core_pid"
```

## 操作の対象を確認する

直前のローカル `status` または操作結果にある `revision` を、**各操作の前に**読み直して入力します。以下は停止 → GPS 保存を 10 Hz に変更 → 新規記録を有効にする例です。停止とプライバシー開始には明示確認が必要です。

```sh
printf 'stop revision: '; IFS= read -r rev
python3 -m glt --runtime "$base/run" stop --revision "$rev" --confirm
printf 'rate revision: '; IFS= read -r rev
python3 -m glt --runtime "$base/run" rate --revision "$rev" --gps-hz 10
printf 'resume revision: '; IFS= read -r rev
python3 -m glt --runtime "$base/run" resume --revision "$rev"
```

|操作|条件と結果|
|---|---|
|`confirm-parked --confirm`|初回の有効速度より前にローカルでだけ受理。`setup_allowed` は初期設定用で、`parked` にはならず、記録再開の根拠にもなりません。|
|`stop --confirm`|移動中も緊急停止可。セッションを閉じ、メーターを保ったまま自動記録を抑止します。|
|`privacy --confirm`|移動中も可。記録を閉じ、両ソケットの測定値を隠します。再開の停車判定は内部で続けます。閲覧用には移動状態も出しません。|
|`rate --gps-hz 1・5・10・25・MAX・OFF`|停車かつ明示的に `stop` した状態でのみ変更。記録中やプライバシー中は不可。指定する値は 1 つです。|
|`resume`|停車時に保存先を再検証。次の有効標本から別 ID で記録し、停止中の値は遡って保存・配信しません。|

GPS と OBD の一方でも 5 km/h 以上なら移動。少なくとも一方の新鮮な速度があり、全ての有効速度が 5 km/h 未満で 3 秒間続いた場合のみ停車。全断は停車ではなく、一度でも速度を取得した後は初回確認で解錠できません。

## 何が保存されたか

- 開始時の GPS 保存は `--gps-hz` → `--settings-root DIR` で読み込んだ `gps_hz` → モード既定（STREET 1、TOUGE 10、CIRCUIT 25 Hz）の順。`MAX` は届いた全有効標本、`OFF` は GPS を保存せず、OBD の保存と表示は継続。保存可能な最初の有効入力までは DB を作りません。
- `--settings-root` を指定する場合は保存済みワークベンチ設定が必要です。起動時の設定を固定し、各 DB の `snapshot.setup_config` に保存。実際の保存プリセットは `snapshot.preset` に区別して残します。設定を指定しない場合は模擬 ZC33S。`gear` は推定で、未確認車両・判定不能時は `null`。
- ローカル `gps_received` / `gps_selected` はセッションごとの GPS 速度の受信数 / 保存対象数。例：欠測のない 25 件の 1 秒間に既定で 1 / 10 / 25 件を選びます。選択と永続化は別で、`last_committed_seq` は直近の確定点です。プライバシー中は件数・確定点も隠します。
- 保存先は所有者専用の物理パス（0700）。起動時のディレクトリを固定し、同名の別ディレクトリには書きません。`reason: storage` では REC を止め、メーターは継続。別の場所への代替保存や、自動再開はしません。
- 終了には起動した core に SIGTERM または SIGINT を送ります。記録を確定しソケットを閉じます。強制終了した場合は、書き手を止めた状態で `glt.recording.recover(path)` により確定分を復旧します。旧 ID への追記はしません。通常起動で復旧や権限移行は行いません。

同じシェルで上記のバックグラウンド起動を終えるには、次を実行します。記録は `$base/logs` に残ります。

```sh
kill -TERM "$core_pid" && wait "$core_pid"
```

## UI・Web の読み方

`glt.ipc.status(runtime, timeout=0.2)` はローカル用、`public=True` は閲覧専用。`after=seq` を渡すと同じ連番の場合だけ次の更新を待ちます。`seq` と `t_ms` は入力断でも進むプロセス内の連番と経過時間です。欠番時も最新の状態一式を読み直せるため、過去の描画待ちを積みません。`CoreError` やタイムアウトでは **REC と直前値を直ちに消します**。`stale` は速度がない状態で、他の値も項目ごとに `null` を判定します。

`glt.ipc.control(runtime, action, revision, request_id=..., confirm=..., gps_hz=...)` の `revision` は通常の表示更新では変わりません。対象の切替・操作・プロセス再起動で変わります。同じ要求を再送するときだけ同じ ID を使います。直近 128 件を照合し、成功済みなら再実行せず現在の表示を返します。古い版や ID の使い回しは `conflict`。自動で最新の版に差し替えて操作しません。

`core.sock` と `live.sock` は 0600 の Unix ドメインソケットで、双方の UID を検査します。`live.sock` は状態取得のみで、操作用の版やセッション ID を渡しません。プロトコルは 1 接続 1 要求、改行区切りの JSON、`version: 1`、上限 4096 バイト。各入口の待機は最大 16 接続で、遅い相手に合わせて記録を待たせません。同じ OS ユーザーの任意コードを隔離する仕組みではなく、Web 側でも認証・権限・失効の確認が必要です。
