# PC で 1 件の走行を非公開で取り込む

端末やアカウントがなくても、合成データで取り込みと再生を試せる。これは **ローカルの検証用**。ネットワーク、Google SSO、公開 API、端末連携は使わない。取り込んでも実走履歴・PB・順位表・投稿・外部 AI 送信には反映しない。実データの受け入れや外部招待は別途承認が必要。

## 合成データで試す

リポジトリ直下で Python 3.11 以上を使う。保存先には自分だけが読み書きできる既存のディレクトリを指定する。次の例ではリポジトリ外に新しく用意し、シンボリックリンクを含まない物理パスを渡す。

```sh
private=$(mktemp -d)
private=$(cd "$private" && pwd -P)
export PYTHONPATH=src
python3 -m glt.intake --consent --root "$private" --owner member-a --vehicle car-a --session run-a \
  --file tests/fixtures/intake-racechrono-v3.csv.txt
python3 -m glt.intake --consent --root "$private" --owner member-a --vehicle car-a --session run-a \
  --replay --epoch 0 --at-ms 40
python3 -m glt.intake --consent --root "$private" --owner member-a --vehicle car-a --session run-a \
  --replay --epoch 0 --at-ms 300
```

`--consent` はこの操作だけの許可。指定した 1 ファイルの時刻・位置・対応するセンサー値を読み、変換した詳細を `intake.db` に保存する。元ファイルの探索、変更、関連ファイルの読み込みはしない。所有者のみアクセスできる通常ファイル（0600）で、暗号化ではない。信頼できる同一 OS ユーザーのローカル環境で使う。シェル履歴やプロセス一覧には引数が残り得るため、ID に氏名やメールを使わない。

- `accepted` は非公開での受領。`channels` は項目別の値あり・欠測の標本数。`exclusions` は閉鎖利用未確認、時計の欠落、欠測、途切れなどの理由別件数。チャンネルごとに数えるため、走行回数や欠測時間ではない。`ignored_columns` は変換対象外の列数。診断にはパス、ID、地点、実測値、ハッシュを表示しない。
- `--replay` は原本が移動しても同じ非公開記録を開く。`--epoch` と `--at-ms` を組み合わせると、その時点で読める項目名のみを `available_channels` に返す。例の 40 ms は停止の車速 0 を取得でき、回転数は欠測。300 ms は途切れているため空になる。位置・速度を推定して埋めない。
- 同じ所有者・セッション・版・帰属で同じバイト列を再指定すると `duplicate`。ファイル名に依存しない。内容変更、別の帰属、同一所有者による同一 SHA-256 の別 ID への付け替えは競合とし、上書きしない。入力と保存内容には別々の SHA-256 を使う。整合性検査は署名や機器の証明ではない。
- `--owner` は記録管理者。`--vehicle-owner` は車両所有者、`--driver` は運転者。省略した二者は不明のまま。`--revision` は記録の版（既定 1）、`--course-zone` はコースの IANA 時間帯。指定時は開始の絶対時刻が分かる場合のみ現地日を残す。再生時も同じ帰属・版・時間帯を渡す。

## PC のブラウザーで波形を見る

上の例で受領した記録を、1 個の自己完結した HTML として書き出せる。通常の `--replay` ではファイルを作らない。詳細を書き出すときだけ、別途 `--export-consent` と新しい `.html` ファイル名を渡す。

```sh
python3 -m glt.intake --consent --root "$private" --owner member-a --vehicle car-a --session run-a \
  --replay --export-consent --output "$private/review.html"
```

ブラウザーで `review.html` を直接開く。サーバーやネット接続は不要。上の合成例では車速と回転数が並ぶ。グラフ上のクリック・ドラッグで共通カーソルを動かす。前後のボタン、またはグラフにフォーカスして左右キーで、実際の標本に移動できる。40 ms で車速は 0、回転数は欠測。斜線部分では値を補わない。

- 全セッションを対象に、車速・回転数・ギア・ブースト・ペダル・スロットル・加速度・水温・油温・吸気温のうち有効な項目を 5 系統ずつ表示する。複数の系統を混ぜない。時計が戻った場合は区間を切り替えて見る。停止時間を推定して連結しない。
- 連続区間内の最寄りの値（ギアは直前の値）と最小・最大・時間加重平均・有効時間の割合を示す。孤立した標本は点だけで示す。平均を計算できない場合やギアは平均欄に `—` を表示する。周回や PB としては扱わない。
- 出力には経過時間と対象項目の数値・統計が含まれる。絶対時刻、位置・方位・走行距離、ファイル名や機器・利用者の ID は含めない。保存先は既存の物理ディレクトリに限り、ファイルは 0600 で新規作成する。既存ファイルを置き換えない。データベースとは独立した非公開のコピーなので、取り扱いに注意する。

## 入力と時計

**RaceChrono CSV v3** は、[UltraLog の形式説明](https://ultralog.co/ecus/racechrono)と[公開例のヘッダー](https://github.com/ClassicMiniDIY/UltraLog/blob/main/exampleLogs/racechrono/session_massa_finalese_v3_excerpt.csv)で列名・単位・出典行を確認した。上の例の地点・時刻・数値は独自の合成値で、第三者の走行記録は含まない。UTF-8 のバナー、`Format,3`、メタデータに続く `timestamp,fragment_id,lap_number,elapsed_time` から始まる列名行、単位行、出典行が必要。GPS の緯度・経度列は度。GPS 速度（m/s、km/h、mph）は元の値・単位を残して km/h に換算する。方位、衛星数、OBD/CAN の回転数にも対応する。同名の `calc` 速度は GPS 速度の代替にしない。タイトル・周番号・算出値・未対応列は取り込まず、`fix_type` の数値から測位品質を推定しない。

`timestamp` は Unix 秒で、最初の行との差をセッションの標本時刻とする。小数は最大 9 桁。`fragment_id` で区切り、再開時に戻り得る `elapsed_time` も別に保存する。GPS の測位 UTC や受信時計が記録されているとはみなさない。

**GLT** は `python3 -m glt.export --demo --formats json csv --output "$private/export"` の `session.json`（`glt.export/1`）または `samples.csv` を別々に選べる。JSON は合成由来と設定版を保持し、CSV は由来を断定しない。`t_ns` は標本時計、`rx_ns` は受信時計、`gps_utc_ns` は欠測可能な GPS の UTC。いずれも整数 ns で相互に代用しない。宣言された周回結果は採用しない。ZIP・RCZ・周回表だけの CSV は対象外。

入力上限は 32 MiB、変換後は 25 万標本（各項目を 1 標本と数える）。非対応版、未知の必須単位、曖昧な列、重複標本、不正な数値・範囲は拒否する。再生には GLT の時系列分析を使い、別ソース・別 epoch・連番欠落・時計の不連続・欠測・250 ms を超える間隔はつながない。閉鎖利用や計時定義は確認できないためラップ判定は行わない。

## 同一プロセスでの取り込み契約

`glt.intake.receive(root, grant, target, payload, consent=True, schema="glt.intake/1")` は詳細のみを受け付ける。`Grant` は信頼した呼び出し側が別途確認した API 種別・管理者 ID・対象車両 ID・許可の集合。ファイルの宣言から権限を付与しない。`Target` は記録管理者、セッション ID、対象車両、版と任意の帰属・時間帯。CLI の ID 指定はローカル試験用で本人認証ではない。

|操作|許可|入力・結果|
|---|---|---|
|PC / User|`user:import`|`import_file` で選んだファイル、または `receive` の同じ形式のバイト列。由来は `file`|
|Device|`device:submit`|`glt.device-recording/1` の JSON バイト列のみ。`state` は `closed`、`origin` は `measured` または `synthetic`、`session` は `dataclasses.asdict(target)` と一致、`samples` は GLT 出力と同じ標本。受領由来は `device`。受領結果は詳細閲覧権限ではない|
|本人の再生|`user:read`|`open_private(root, grant, target, consent=True)` で確認済みの同じ詳細を開き、`series(record, device, channel, epoch=...)` で 1 系統を読む。戻り値には非公開データを含むのでログに出さない|
|本人の波形出力|`user:read` と `user:export`|`export_review(root, grant, target, output, consent=True, export_consent=True)` で全セッションの HTML を新規作成する。時点指定のプレビューとは併用できない|

適合試験は `PYTHONPATH=src python3 -B -m unittest discover -s tests -p test_intake.py`。合成例と GLT の合成出力だけを使用する。
