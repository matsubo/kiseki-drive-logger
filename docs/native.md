# キセキアプリの本体画面をデスクトップで試す

本体の操作設計と、記録と画面の分離のうち、640×480 の表示と操作を合成データで試せます。通常の `glt.ui` は `glt.core` の DEMO 専用クライアントです。ブラウザー、実機、実走データ、アカウントは不要です。画面を閉じても記録は終わりません。停車ベンチは明示的に別の起動方法を選ぶ場合だけ読み取ります。

## 起動

macOS / Linux、Python 3.11 以上。リポジトリ直下で、使い捨ての仮想環境にだけ **pygame-ce 2.5.6**（SDL2）を入れます。`pygame` とは同居させません。取得済みの wheel を使う場合は `pip install` に `--no-index --find-links /path/to/wheels` を追加できます。動作中の通信は同じユーザーの Unix ソケットだけです。

```sh
work=$(mktemp -d) && work=$(cd "$work" && pwd -P)
python3 -m venv "$work/venv"
"$work/venv/bin/python" -m pip install --only-binary=:all: --no-deps pygame-ce==2.5.6
mkdir -m 700 "$work/runtime" "$work/library"
PYTHONPATH=src python3 -m glt.core --demo --runtime "$work/runtime" --root "$work/library" &
core_pid=$!
```

`READY` が出たら同じシェルで起動します。デスクトップではウィンドウ表示、640×480 の全画面表示には `--fullscreen` を追加します。

```sh
PYTHONPATH=src "$work/venv/bin/python" -m glt.ui --runtime "$work/runtime"
```

開始直後の 5 秒は速度入力がなく、その後 8 秒停止・10 秒走行・2 秒欠測を繰り返します。初回の駐車確認をゆっくり試すには、core の起動時に `--start-delay-ms 30000` を追加します。画面を開き直すときは `glt.ui` だけをもう一度実行します。**試験終了時に限り** `kill -TERM "$core_pid"; wait "$core_pid"` でこの core を終了します。記録は `$work/library` に残ります。

## 仮想コースの 2 周を計時する

上の通常デモの **代わりに**、同じ仮想環境で次の core を起動します。`READY` の後、上と同じ `glt.ui --runtime "$work/runtime"` を実行します。同じディレクトリで core を二重起動しないでください。

```sh
PYTHONPATH=src python3 -m glt.core --demo --replay-pair --runtime "$work/runtime" --root "$work/library" &
core_pid=$!
```

この再生だけは最初に **CIRCUIT → Lap Timer** を開きます。中央は現在のラップタイム、上は周番号・状態・距離・車速、下は通過した S1〜S3 の累積タイム、直前の周と同じ地点での差（秒）、予測タイム、前周、ベストです。`+` は遅れ、`-` は先行。計測開始前や比較相手のない 3 周目には未来の値を出しません。右に送ると Sector で各区間の所要時間と累積タイムを比較できます。その先には速度・回転の波形、G-Force、ブースト・ペダル・スロットル・吸気温、保存状況があります。

約 71 秒で 3 周目が終了し、次の開始線まで結果を表示します。4 周目の開始で区間をリセットし、約 145 秒で 2 周の結果が確定します。完走後は `FINISH` になり、古くなった車速は消えても確定タイムは残ります。記録途中の停止・保存失敗は `INVALID LAP` です。緊急停止とプライバシー開始は通常デモと同じ確認が必要です。レート変更・途中再開はできません。もう一度試す場合は core を終了して起動し直します。UI の再起動だけでは巻き戻りません。

<a id="idle"></a>
## RG40XX H の画面だけを消す

ROCKNIX の `glt-display-idle.service` はホーム画面やデモも含めて無操作 5 分で内蔵液晶だけを消す。電源断・スリープはせず、音量と輝度設定は変えない。ゲームパッドのボタンかスティックで復帰する。最初のゲームパッド操作は復帰用。外付けキーボードやマウスの操作はそのままアプリにも届く。

`BENCH` 画面が開いていて移動中または速度不明の間は消灯を抑止する。合成の `SIM` と `DEMO` は走行判定に使わない。受信・記録プロセスの動作と消灯は独立している。

この機種専用の[サービス定義](../deploy/rocknix/glt-display-idle.service)は `/storage/.config/system.d/`、[実行ファイル](../src/glt/display_idle.py)は `/storage/.config/glt-display-idle.py` に配置。待ち時間はサービスの `GLT_IDLE_SECONDS`（秒）。無効にするには `systemctl disable --now glt-display-idle.service`。

## 操作

| SDL2 標準コントローラー | キーボード | 動作 |
|---|---|---|
| L1 / R1 | Q / E | 6 モードを循環。戻ると前回のページを表示 |
| L2 / R2・十字キー左右・左スティック左右 | ← / → | ページ移動。設定中は値を変更 |
| SELECT | Tab | ナビゲータ。上下でモード、左右でページ、決定で移動 |
| 十字キー上下・左スティック上下 | ↑ / ↓ | 項目選択 |
| A / B | Enter / Esc | 決定 / 取消 |
| X | X | 記録操作。初回駐車確認、緊急停止、プライバシー開始、再開のうち実行できるものを表示 |
| Y | Y | プライバシー開始の確認画面 |
| 右スティック左右 | `[` / `]` | HISTORY の波形を約 0.5 秒ずつ移動。B で現在に戻る |
| START | Space | 操作案内。A で表示だけを終了、B で戻る |

- **初回の駐車確認**：速度を一度も取得していない間に X → `Confirm parked for initial setup` → A。初期設定の許可だけで、記録再開やレート変更の停車判定を代替しません。
- **緊急停止・プライバシー開始**：確認画面で A を新たに 0.8 秒長押しします。途中で離すと進捗をリセットし、B で操作を取り消します。走行中も可能です。停止後もメーターを表示しますが、プライバシー中は入力値・履歴を表示しません。停車判定後に X → `Resume recording` → A で解除します。
- **GPS 保存レート**：停車判定済み、かつ記録を明示的に停止した状態で SETTINGS → Recording → A。左右で 1 / 5 / 10 / 25 Hz、MAX、OFF を選び、A で反映、B で取消。次の記録に適用されます。画面のモード切替では core の記録プロファイルを変えません。
- **保存先エラー**：`SD ERR` と理由が出たら記録中ではありません。別媒体に切り替えず、有効なメーターは表示します。元の保存先を使える状態に戻し、停車中に X → `Recheck storage and resume` → A で再検証を依頼します。

## 表示範囲と限界

通常デモの STREET は速度・回転・推定ギア・シフトライト・水温・油温・電圧、CIRCUIT は速度と回転の波形・保存件数、TOUGE は GPS / OBD の速度比較とメーター、HISTORY は直近 12 秒の画面用波形と保存状況、DEVICES は入力状態と速度比較、SETTINGS は GPS 保存レートと車両確認状態を表示します。CIRCUIT を開くだけでは競技計時は始まりません。`#` の番号は core の状態連番で、永続化した件数ではありません。

- `REC` は core が記録中、`WAIT` は入力待ちです。`--` は未取得・期限切れ。通常デモのギアは `EST.`（推定）で、車両未確認ならギアとシフトライトを出しません。2 周再生はデータに含まれるギアを `RECORDED` として表示します。GPS / OBD の点灯は実際に値が届いていることを表し、Bluetooth 接続を保証しません。通常デモには IMU 入力がないため `N/A` です。
- ソケットが切れるか core の時刻が 0.5 秒以上止まると `OFFLINE` に変わり、直前の値、記録表示、波形、実行待ちの確認を消します。再接続時は現在の状態を取得し直し、失敗した操作は自動再送しません。
- 保存済み DB、機器登録、実センサー、競技計測、全 59 ページを扱う実機ビルドではありません。RG40XX H の物理ボタン配置、Wayland 全画面、描画性能や記録精度は別途実機での確認が必要です。

## 停車ベンチ専用・読み取りのみ

承認済みの停車ベンチで `glt.receivers` が専用の `--runtime` を使って起動済みの場合だけ、**同じユーザーで**次のように接続します。`BENCH_RUNTIME` は受信側に指定した物理パスです（Linux の tmpfs 上に設けた専用の 0700 ディレクトリ）。通常デモとは共用しません。画面から受信機の起動、接続、記録開始はできません。

```sh
PYTHONPATH=src "$work/venv/bin/python" -m glt.ui --bench --runtime "$BENCH_RUNTIME"
```

青い `BENCH` 表示を確認します。STREET と DEVICES だけを循環し、速度・回転・温度・電圧、GPS と OBD 個別の速度・欠測理由、センサー座標系での加速度と角速度、受信・保存状況を表示します。機器の切断や期限切れで該当値を消し、受信プロセスとの切断で全値を消します。DEMO への自動切替、計時、波形の保持、ギア推定、記録操作、設定変更、`--snapshot` はできません。専用テストは人工の受信バイト列と一時ソケットだけで実行します。

## 画面なしで確認する

core の実行中に `--snapshot` を使うと 1 画面を新規 PNG として保存し、表示だけが終了します。core に接続できない場合は `OFFLINE` 画面になります。既存のファイルは上書きしません。専用テストは別の一時領域で合成 core を起動します。pygame-ce がなければ SDL 関連テストだけをスキップします。

```sh
SDL_VIDEODRIVER=dummy PYTHONPATH=src "$work/venv/bin/python" -m glt.ui \
  --runtime "$work/runtime" --snapshot "$work/frame.png"
SDL_VIDEODRIVER=dummy PYTHONPATH=src "$work/venv/bin/python" -m unittest discover \
  -s tests -p 'test_ui*.py'
```
