# 日本のオービス接近通知（STREET）

[同梱データ](../../rocknix/cameras.json)は **197 地点、30 都道府県**。日本全域を検索したが、全国の設置場所を網羅するものではない。[OpenStreetMap（OSM）日本](https://www.openstreetmap.org/relation/382313)のデータ基準日時は **2026-12-18 06:20:51 JST**（`2026-12-17T21:20:51Z`）。個々の現地確認日や装置の稼働状況ではない。2012 年の調査日を持つ点もあり、撤去・移設や登録漏れがあり得る。通知の有無にかかわらず現地の標識・規制に従う。

[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright)。この抽出データは [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) で再配布する。データ中の出典・ライセンスと本体の「操作ガイド」のクレジットを維持する。[OSMF の表示指針](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines#Databases)参照。

## 収録範囲

- [Overpass のアジア版](https://wiki.openstreetmap.org/wiki/Overpass_API#Public_Overpass_API_instances)で日本の行政界内の [`highway=speed_camera`](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dspeed_camera) を抽出。[日本語の定義](https://wiki.openstreetmap.org/wiki/JA:Tag:highway%3Dspeed_camera)に対応する固定位置の設備を対象とする。「半固定式オービス」と明記された設置場所が 2 点ある（[n14182659306](https://www.openstreetmap.org/node/14182659306)、[n14184133221](https://www.openstreetmap.org/node/14184133221)）。移動式の目撃情報、警察の現在位置、推測地点は含めない。交通監視タグだけでは採用しない。監視タグを併記した [n4382023789](https://www.openstreetmap.org/node/4382023789) と [n4747941246](https://www.openstreetmap.org/node/4747941246) にも `highway=speed_camera` がある。
- 2026-12-13T21:20:59Z 版と同じ 197 ID（追加・削除なし）。[1 点](https://www.openstreetmap.org/node/4747941247/history)の緯度が 35.9515299 → 35.9515324（約 0.28 m 北）に変更。全点で ID と緯度・経度の組はそれぞれ一意。近接する別車線や別装置は距離だけで統合しない。
- [速度取締リレーション](https://wiki.openstreetmap.org/wiki/Relation:enforcement)（`type=enforcement`、`enforcement=maxspeed`）11 件の `device` は 10 個の既存ノードと重複。`from`・`to` は装置ではない。全 `type=enforcement`、`enforcement` に `speed` を含む要素、道路形状の `highway=speed_camera`、`man_made=speed_camera`、`camera:type`・`surveillance:type` に `speed` を含む点も照合し、別の収録対象はなかった。信号・重量の監視は対象外。[制限速度](https://wiki.openstreetmap.org/wiki/Key:maxspeed)はノードまたはリレーションで明示された 51 点のみ（km/h）。
- OSM の都道府県境（`admin_level=4`、`ISO3166-2=JP-*`）別に照合し、47 境界の合計は 197。北海道 3、東京 34、大阪 27、沖縄 8 など地域差がある。**登録 0 件**は青森、岩手、山形、千葉、新潟、富山、石川、和歌山、鳥取、島根、山口、高知、福岡、佐賀、長崎、熊本、鹿児島。設置がないという意味ではない。

## 進行方向と通知

[OSM の `direction`](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dspeed_camera#Tags_used_in_combination) はカメラの向きで、車両の進行方向とは限らない。撮影は前方・後方どちらからもあり得るため、そのまま使ったり一律に 180° 反転したりしない。JSON の `direction` は**車両の進行方向**（真北 0°、時計回り、整数度、複数は `;` 区切り）。各方位の根拠は同じ順の `direction_source` から追える。

- 8 点：リレーション（`r`）の `from` → `to`（`to` 省略時は `device`）。例：[東名の装置](https://www.openstreetmap.org/node/1059024880)はカメラの向きが 220.2° だが、[取締区間](https://www.openstreetmap.org/relation/21812011)と[一方通行の道路](https://www.openstreetmap.org/way/22735937)が示す進行方向は約 41°。[岐阜の装置](https://www.openstreetmap.org/node/14143665170)は[一方向](https://www.openstreetmap.org/relation/21320290)と[逆方向](https://www.openstreetmap.org/relation/21320291)の両方を収録。
- 132 点：装置ノードを途中に含む道路（`w`）が一つで、[`oneway`](https://wiki.openstreetmap.org/wiki/Key:oneway) が明示される場合に前後の隣接ノードから算出。単に近い道路には割り当てない。
- 残る 57 点は方位の絞り込みなし。たとえば[青梅街道の点](https://www.openstreetmap.org/node/2468464665)は `direction=-73` だけで対象車線を断定できない。どちらからでも前方判定は行う。並走路・立体交差・急カーブでは誤通知や見落としがあり得る。

[STREET](../../rocknix/drive_mode_ui.py) で測位中、GNSS 速度 10 km/h 以上・進行方向ありの場合、[本体内で](../../rocknix/dm_cameras.py)前方 ±30° の最近点を判定する。車両方位が確認できた点はその方位 ±45° に限る。直線距離 600 m、300 m 以内で各段階 1 回。15 m 以内の隣接装置で最近点が入れ替わっても同じ段階の音を繰り返さない。通知に通信・有料 API・走行位置の送信は不要。

## 更新方法（整備用 PC のみ）

[抽出ツール](../../deploy/rocknix/update_cameras.py)が [Overpass QL](https://wiki.openstreetmap.org/wiki/Overpass_API/Overpass_QL) と変換処理を保持する。[本体向けパッケージ](../../deploy/rocknix/deploy.py)には JSON と通知処理だけが入り、更新ツールは入らない。リポジトリ直下で Python 3.11 以降と `ax` を使い、候補を別ファイルに作る。

```sh
work=$(mktemp -d)
tool=deploy/rocknix/update_cameras.py
ax "$(python3 "$tool" --url)" --fresh -m 120 \
  -H 'User-Agent: KISEKI-Japan-OSM-audit/1.0' -o "$work/overpass.json"
python3 "$tool" --input "$work/overpass.json" > "$work/cameras.json" &&
  diff -u rocknix/cameras.json "$work/cameras.json"
```

HTTP 200 でも `remark` があれば不完全な場合がある。エラー、古いデータ、既存 ID の欠落、座標重複、リレーションのみの新しい装置は自動採用せず OSM の履歴・タグを確認する。新規・移動点、速度、根拠の道路と方位、対象外の混入を確認してから候補で `rocknix/cameras.json` を置き換える。取得時の応答を保存すれば同じ入力で再生成できる。通常の再取得は最新のレプリカを使うため過去版と同一とは限らない。
