# 停車中の受信試験

RaceBox Micro と OBDLink MX+ の単独・併用受信を確認するための独立した試験用コマンド。実車・実機での動作、周波数、同時接続数、車両ごとの対応 PID は未確認。安全な停車を確認した操作者が明示的に開始する。自動起動や走行中の操作には使わない。

<a id="sim"></a>
## 実機なしで受信画面と記録を試す

`SIM` は人工の RaceBox 通知と OBDLink 応答をデコードする。Bluetooth・端末ソケット・外部サービスにはつながない。`--source` は `gps` / `obd` / `both`（既定）。画面ありでは [pygame-ce](native.md) が必要。画面なしなら Python 3.11 以上の標準ライブラリだけで試せる。

```sh
PYTHONPATH=src python3 -B -m glt.simulate --source both --seconds 60
# 時間待ちなしで 20 秒分を専用の新しいフォルダに保存
out=$(mktemp -d) && out=$(cd "$out" && pwd -P) &&
PYTHONPATH=src python3 -B -m glt.simulate --headless --record-dir "$out" --gps-hz 1
```

20 秒周期で、停止 → 加速 → 8 秒で未測位（IMU は継続）→ 10 秒で GPS 切断 → 12 秒で復帰 → 14 秒で OBD 切断 → 16 秒で両方切断 → 18 秒で両方復帰。両方の速度が欠けると `--` になり、停止時の `0` と区別できる。これは受信・表示・保存の試験で、計時や実際の車両の挙動を再現するものではない。

保存は `--record-dir` 指定時だけ。新規 `sim-*.sqlite3` は `synthetic` で実測や PB に混ぜない。`--gps-hz` は保存だけに適用し、既定 1 Hz、選択肢は `1 / 5 / 10 / 25 / MAX / OFF`。`gps_received` は未測位を含む受信フレーム数、`gps_selected` は保存した有効な GPS 速度の件数。欠測は別途 NULL で残す。`OFF` では GPS・IMU を保存しない。

## 無線を使わない確認

```sh
PYTHONPATH=src:tests python3 -B -m unittest test_receivers test_receiver_ipc test_receiver_bluez test_receiver_storage test_sensors
```

Python 3.11 以降の標準ライブラリのみ。人工のパケット、ローカルのソケットペア、一時ディレクトリの SQLite、仮の mountinfo・sysfs を使う。Bluetooth、実媒体、ペアリング、車両は不要。`glt.receivers.Receiver(id, kind, emit)` は接続ごとに `connected(rx_ns)`、OBD 要求時に `request(pid, request_ns)`、受信ごとに `feed(chunk, rx_ns)`、切断時に `lost(rx_ns)` を呼ぶ。時計は全機器に共通の試験開始からの単調 ns。`emit` には 1 件ずつ `recording.Sample` が届く。オフラインの人工入力から実際の記録 DB までの例は `tests/test_receivers.py`。`sensor` は `sensors.status` 用で、切断時は `None`、車速 0 と未取得は別。欠測は `NULL` と理由で、前回値を複製しない。

## 実機用コマンド（別途承認が必要）

Linux の専用環境のみ。[BlueZ Device1](https://bluez.readthedocs.io/en/latest/device-api/) と [GATT AcquireNotify](https://bluez.readthedocs.io/en/latest/gatt-api/)、Classic では Python の RFCOMM サポート、加えて隔離した Python 環境に [dbus-fast](https://dbus-fast.readthedocs.io/en/latest/message-bus/aio-message-bus.html) が必要。アプリからインストールや OS 設定変更はしない。実機は管理者が事前に承認し、`hci0` でペアリングを済ませておく。BlueZ に登録済みの識別アドレスと `Paired` を接続のたびに確認する。ペアリングを提供しない機器や未対応の OS は試験対象外で、名前や一時アドレスには切り替えない。無線スキャン、ペアリング、信頼設定、VIN 読取、車両推定、任意コマンド、設定変更は行わない。

私有ディレクトリの絶対パスに、操作者所有・権限 `0600` の JSON を用意する。リポジトリや共有場所に置かない。次は架空の値で、実行用の機器登録ではない。`devices` には今回試す機器だけを列挙し、`id` は個人情報を含まない仮名、`address` は承認済みの大文字表記とする。GPS 複数可、OBD は 1 台まで、合計 1～32 台。OBD の `channel` は確認済み SPP チャンネル（1～30）。同じ設定での同時起動は拒否する。

```json
{"devices":[{"id":"gps1","kind":"GPS","address":"02:00:00:00:00:01"},
            {"id":"obd1","kind":"OBD","address":"02:00:00:00:00:02","channel":1}]}
```

```sh
PYTHONPATH=src python3 -B -m glt.receivers --stopped --allowlist "$PRIVATE_CONFIG" --seconds 30
```

1～600 秒。既定は **集計のみ**。標準出力は登録順の機種区分、接続試行・成功・有効件数、エラー別件数、応答間隔の最小・最大、各接続から最初の有効値、断から再接続と最初の有効値までの時間（ms）、全試験時間を分母にした項目別の有効 Hz。GPS は有効位置と車速、OBD は対応表以外の有効応答を成功として数える。時刻、座標、実測値、アドレス、機器 ID、生ログは出力しない。終了コード 0 は各機器で有効値あり、1 は一部または全部でなし、2 は設定・環境・保存エラー、130 は中断。エラー件数と有効件数を併せて確認する。接続処理は機器ごとに独立。無通信・正常フレームなしは 3 秒で打ち切り、再接続は最大 5 回（0.5、1、2、4、8 秒待機）。明示停止時は再接続しない。

## 停車中の本体表示（任意）

承認・機器設定と以下の tmpfs を用意した後は、受信と画面を一緒に起動できる。`--fullscreen` は任意。記録する場合に限り、下記「記録の追加条件」を満たして `--record --gps-hz 1` 等を付ける。

```sh
PYTHONPATH=src python3 -B -m glt.station --stopped --allowlist "$PRIVATE_CONFIG" \
  --seconds 60 --runtime "$BENCH_RUNTIME" --fullscreen
```

同じ起動の受信側にだけ接続し、デモや他の受信セッションに切り替えない。`station` では画面を閉じると受信と記録も終了する（中断 130、設定・起動失敗 2）。下記のように別々に起動した場合は、画面を閉じても受信を継続する。

`STREET → Engine` は吸気温、MAP、大気圧、ブースト、スロットル、ペダル、瞬間燃料流量も表示。ブーストは同一接続の有効な MAP と大気圧の差で、片方だけなら `--`。`DEVICES → Satellites` は測位状態、衛星数、水平精度、PDOP、GPS 速度。GPS 診断値は 1 秒、MAP・開度・燃料流量は 2 秒、大気圧・吸気温は 10 秒で失効する。

`--runtime` がない限り受信側はソケットを作らず、画面に配信しない。表示する場合は Linux の tmpfs 上に、操作者所有で権限 `0700` の空の専用ディレクトリを事前に用意する。親は root または操作者所有で、グループ・他者の書込不可。マウント直下の私有ディレクトリまたはその中を使い、シンボリックリンク・別名マウント・TF1・記録ディレクトリ・合成データ用ランタイムを使わない。

```sh
# 受信側。既定の集計に加えて読み取り専用の本体表示を許可する。記録なし。
PYTHONPATH=src python3 -B -m glt.receivers --stopped --allowlist "$PRIVATE_CONFIG" --seconds 60 --runtime "$BENCH_RUNTIME"
# 同一操作者の別端末から、同じ絶対パスを指定する。
PYTHONPATH=src python3 -B -m glt.ui --bench --runtime "$BENCH_RUNTIME"
```

同一 UID の `bench.sock`（`0600`）だけを使う。`glt.core` は不要。`DEMO` と相互代用せず、ブラウザ向け配信、撮影、制御、履歴・PB・コーチ連携はない。表示するのは現在の車速、回転数、水温・油温・ECU 電圧、装置座標の IMU、欠測理由と記録状態。座標、実日時、機器・車両・セッション ID は送らない。登録順で最初の新鮮な GPS を選び、GPS 速度がない場合は有効な VSS を表示する。GPS・IMU は 1 秒、OBD 速度・回転数は 2 秒、温度・電圧は 10 秒を過ぎると失効し、切断時にはすぐに消す。停止確定や車両判定には使わない。

`--runtime` と `--record` の併用時は、監視側が先に表示用ソケットを確保し、記録側だけを Landlock で隔離する。記録側に tmpfs への書込・削除権限は追加しない。監視側の終了は専用パイプで検知して受信・記録を止める。通常終了時は監視側が子処理を回収しソケットを削除する。強制終了で残った接続不能な同一所有者のソケットだけ、次の起動で確認後に置き換える。

## 記録の追加条件

`--record` の明示と同じ JSON の `storage` が両方必要。停止中の隔離されたベンチ専用。**保存先の自動決定、TF1、代替保存、マウント操作、ディレクトリの作成はしない**。承認できなければ無線を開始する前に拒否する。開発 PC 上での実入力の保存は不可。保存は `origin="bench"`、車両は `unknown`。実位置・UTC を含むため DB は非公開。通常の合成データ用読出し、ブラウザ、コーチ、PB・周回判定には渡さない。許可されたローカル確認には `inspect_session(path, origin="bench")`、`read_samples(path, origin="bench", include_missing=True)` を使う。

記録時だけ `--gps-hz 1`、`5`、`10`、`25`、`MAX`（既定）、`OFF` が指定できる。GPS 機器ごとの全項目（同梱の IMU を含む）の保存だけを変更し、受信、表示、OBD の取得・保存は間引かない。`OFF` では GPS の実測値・欠測行のどちらも保存しない。

|`storage` の必須キー|事前承認する値|
|---|---|
|`kind`|`TF2`（別スロットのリムーバブル SD）または `USB`（固有 serial を持つリムーバブル USB）。|
|`tf1_slot`|ルートを収容する TF1 の物理コントローラー。`/sys` からの相対パスで、`mmc_host` の親。|
|`slot`|TF2 なら別の物理コントローラー、USB なら `idVendor` と `idProduct` を持つ USB 機器の物理パス。どちらも `/sys` からの相対パス。機器ノード名では選ばない。|
|`partition`|検証したパーティション番号（整数）。|
|`media_sha256`|TF2 の CID（小文字の 32 桁の 16 進文字列）または USB の serial の前後空白を除き、ASCII のままハッシュした SHA-256 の小文字 16 進表記。|
|`path`|検証済みマウント直下に事前作成した操作者所有 `0700` の専用ディレクトリの絶対パス。親はすべて root 所有でグループ・他者の書込不可。|
|`library_id`|事前作成した同ディレクトリの `.bench-id`（操作者所有 `0600`）と照合する、英数字・`_`・`-` の 16～64 文字。|

管理側が用意する専用プロセスは非 root、権限昇格禁止 `NoNewPrivs=1`、実効・許可・アンビエント capability なし、Linux aarch64 / x86_64、[Landlock](https://docs.kernel.org/userspace-api/landlock.html) ABI 3 以上、PID 1 とは別のプライベートなマウント名前空間が条件。標準の直接マウントだけを管理側で許可し、bind や統合パスを使わない。両方の mountinfo で同じ媒体・同じ位置の単独マウントを要求する。ルートが overlay などで TF1 を物理的に証明できない場合、別名・サブツリー・重複・入れ子のマウント、シンボリックリンク、読取専用、空き 100 MiB 未満は拒否する。媒体同定の後、Landlock で SQLite 本体・WAL などへの書込を専用ディレクトリに限定し、一時ファイルで WAL、排他、読書き、fsync を試す。この制限はプロセス終了まで解除されない。媒体や権限を変更したら停止して再承認する。試験コードは名前空間、無線、実媒体の安全性を実機で検証した証拠ではない。

## デコードの根拠と範囲

- RaceBox LLC [BLE Protocol Documentation, revision 9, pp.1–8](https://www.racebox.pro/products/mini-micro-protocol-documentation)。Micro のモデルを読み取り、UART の TX 通知だけを購読する。`B5 62`、little endian、クラス/ID `FF 01`、80 バイトのペイロード、CK_A/B を検証する。複数通知・結合通知に対応。緯度経度は 10⁻⁷ 度、高さ・精度は mm→m、速度は mm/s→km/h。FW 3.3 以降は設定により 3D 速度にもなるので、対地速度モードを別途確認する。3D fix と有効ビットを要求し、位置無効と方位無効は項目ごとに扱う。UTC は日付・時刻・解決済みの各フラグと利用可能な確認フラグを検証し、符号付き ns を加算する。曖昧なうるう秒は未知。IMU は未測位でも独立。装置座標で X 前後・Y 左右・Z 上下を mg→g、回転は X ロール・Y ピッチ・Z ヨーを 0.01°/s→°/s として保存し、[取付](https://www.racebox.pro/info/racebox-micro-user-manual)補正はしない。
- 読取専用の Mode 01。`00`、対応時だけ `20`、`40` のビットマップをたどり、対応する定義済み PID のみを 1 要求ずつ送る。プロンプト `>` まで待ち、エコー、分割応答、ヘッダーなし／CAN 単一フレームを処理。複数 ECU の混在や応答元変更、長さ・PID 不一致は採用しない。回転数と VSS を優先し、他は順番に読む。応答なしと非対応を区別する。`request_ns`、`rtt_ns`、`obd_pid` と要求・応答の中点を記録する。アダプターの初期化・設定コマンドは送らない。
- 接続をまたいだ断片の引継ぎなし。連番は機器・時計区間ごとに 1 から、同じフレームは同じ番号・時刻。GPS の標本時刻は最初の受信と iTOW 差で復元し、週またぎを展開、時計の飛び・再接続で別区間にする。受信時刻は最終断片の実時刻を保持する。このベンチの時刻対応は測定精度やドリフト補償を保証しない。
