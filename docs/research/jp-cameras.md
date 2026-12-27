# 日本のオービス接近通知（STREET）

本体の登録は 2 つのファイルで、合わせて **231 地点**：OpenStreetMap の **197 地点**と、[公表資料から作った高速道路の 40 地点](#公表資料から作った一覧高速道路)（うち 6 地点は OpenStreetMap にもあり、通知は 1 回）。**全部ではない。通知がなくても、オービスがないとは限らない。**

[OpenStreetMap の抽出](../../rocknix/cameras.json)は **197 地点、30 都道府県**。日本全域を検索したが、全国の設置場所を網羅するものではない。[OpenStreetMap（OSM）日本](https://www.openstreetmap.org/relation/382313)のデータ基準日時は **2026-12-18 06:20:51 JST**（`2026-12-17T21:20:51Z`）。個々の現地確認日や装置の稼働状況ではない。2012 年の調査日を持つ点もあり、撤去・移設や登録漏れがあり得る。通知の有無にかかわらず現地の標識・規制に従う。

[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright)。この抽出データは [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) で再配布する。データ中の出典・ライセンスと本体の「操作ガイド」のクレジットを維持する。[OSMF の表示指針](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines#Databases)参照。

## 収録範囲

- [Overpass のアジア版](https://wiki.openstreetmap.org/wiki/Overpass_API#Public_Overpass_API_instances)で日本の行政界内の [`highway=speed_camera`](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dspeed_camera) を抽出。[日本語の定義](https://wiki.openstreetmap.org/wiki/JA:Tag:highway%3Dspeed_camera)に対応する固定位置の設備を対象とする。「半固定式オービス」と明記された設置場所が 2 点ある（[n14182659306](https://www.openstreetmap.org/node/14182659306)、[n14184133221](https://www.openstreetmap.org/node/14184133221)）。移動式の目撃情報、警察の現在位置、推測地点は含めない。交通監視タグだけでは採用しない。監視タグを併記した [n4382023789](https://www.openstreetmap.org/node/4382023789) と [n4747941246](https://www.openstreetmap.org/node/4747941246) にも `highway=speed_camera` がある。
- 2026-12-13T21:20:59Z 版と同じ 197 ID（追加・削除なし）。[1 点](https://www.openstreetmap.org/node/4747941247/history)の緯度が 35.9515299 → 35.9515324（約 0.28 m 北）に変更。全点で ID と緯度・経度の組はそれぞれ一意。近接する別車線や別装置は距離だけで統合しない。
- [速度取締リレーション](https://wiki.openstreetmap.org/wiki/Relation:enforcement)（`type=enforcement`、`enforcement=maxspeed`）11 件の `device` は 10 個の既存ノードと重複。`from`・`to` は装置ではない。全 `type=enforcement`、`enforcement` に `speed` を含む要素、道路形状の `highway=speed_camera`、`man_made=speed_camera`、`camera:type`・`surveillance:type` に `speed` を含む点も照合し、別の収録対象はなかった。信号・重量の監視は対象外。[制限速度](https://wiki.openstreetmap.org/wiki/Key:maxspeed)はノードまたはリレーションで明示された 51 点のみ（km/h）。
- OSM の都道府県境（`admin_level=4`、`ISO3166-2=JP-*`）別に照合し、47 境界の合計は 197。北海道 3、東京 34、大阪 27、沖縄 8 など地域差がある。**登録 0 件**は青森、岩手、山形、千葉、新潟、富山、石川、和歌山、鳥取、島根、山口、高知、福岡、佐賀、長崎、熊本、鹿児島。設置がないという意味ではない。

## 公表資料から作った一覧（高速道路）

[cameras-own.json](../../rocknix/cameras-own.json)（2026-12-28 確認）。半固定式は、カメラが置かれることのある拠点で、空の日もある。移動式は入れない。

**採用の条件**：互いに独立した 2 つの資料、または警察などの公式資料が 1 つ。道路・方向・キロポストが一致し、2022 年以降の資料に出ていること。キロポストを公表する警察は見つからなかった。[京都府警察の指針](https://www.pref.kyoto.jp/fukei/kotsu/sokudo/torisimari/documents/25kousokutai.pdf)は、名神・京滋バイパス・京都縦貫道の重点区間に半固定式を設置していると書いている。「くるまのニュース」のこの話題の記事と 2022 年のベストカーの写真はオービスガイドの運営者によるので、合わせて 1 つと数える。Motor-Fan と clicccar も同じ会社の記事なので 1 つ。オービスの一覧サイトやアプリのデータは使わず、照合にも使っていない。

| 道路 | 方向 | キロポスト | 都道府県 | 種類 | 制限 | 誤差 | 最新の資料 | 資料 |
|---|---|---|---|---|---|---|---|---|
| 東名高速道路 | 東京方面 | 111.2 | 静岡 | 半固定 |  | 70 m | 2023-05 | [1](https://kuruma-news.jp/post/624580)、[2](https://kuruma-news.jp/post/635714)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 東名高速道路 | 名古屋方面 | 110.1 | 静岡 | 半固定 |  | 70 m | 2023-05 | [1](https://kuruma-news.jp/post/624580)、[2](https://kuruma-news.jp/post/635714)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 東名高速道路 | 東京方面 | 213.5 | 静岡 | 半固定 |  | 80 m | 2023-05 | [1](https://kuruma-news.jp/post/624580)、[2](https://kuruma-news.jp/post/635714)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 新東名高速道路 | 名古屋方面 | 65.1 | 静岡 | 固定 | 120 | 70 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://news.infoseek.co.jp/article/motorfan_10017083/) |
| 新東名高速道路 | 名古屋方面 | 140.5 | 静岡 | 固定 | 120 | 80 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://news.infoseek.co.jp/article/motorfan_10007857/)、[3](https://radiolife.com/security/police/1945) |
| 新東名高速道路 | 東京方面 | 140.7 | 静岡 | 固定 | 120 | 80 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://news.infoseek.co.jp/article/motorfan_10003789/)、[3](https://news.infoseek.co.jp/article/motorfan_10007857/) |
| 新東名高速道路 | 東京方面 | 171.0 | 静岡 | 固定 | 120 | 70 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://news.infoseek.co.jp/article/motorfan_10007857/)、[3](https://radiolife.com/security/police/1945) |
| 名神高速道路 | 大阪方面 | 481.5 | 京都 | 半固定 | 80 | 80 m | 2026 | [1](https://www.pref.kyoto.jp/fukei/kotsu/sokudo/torisimari/documents/25kousokutai.pdf)、[2](https://kuruma-news.jp/post/893448/2) |
| 京滋バイパス | 大山崎方面 | 493.9 | 京都 | 半固定 | 80 | 80 m | 2026 | [1](https://www.pref.kyoto.jp/fukei/kotsu/sokudo/torisimari/documents/25kousokutai.pdf)、[2](https://kuruma-news.jp/post/893448/2) |
| 京都縦貫自動車道 | 丹波方面 | 87.6 | 京都 | 半固定 | 80 | 130 m | 2026 | [1](https://www.pref.kyoto.jp/fukei/kotsu/sokudo/torisimari/documents/25kousokutai.pdf)、[2](https://kuruma-news.jp/post/893448/2) |
| 東北自動車道 | 青森方面 | 14.3 | 埼玉 | 固定 | 120 | 110 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://motor-fan.jp/article/1514621)、[3](https://news.infoseek.co.jp/article/motorfan_10013285/) |
| 東北自動車道 | 東京方面 | 37.2 | 埼玉 | 固定 | 120 | 100 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://motor-fan.jp/article/1514621) |
| 東北自動車道 | 青森方面 | 104.2 | 栃木 | 半固定 |  | 90 m | 2024-11 | [1](https://kuruma-news.jp/post/746475)、[2](https://minkara.carview.co.jp/userid/345314/blog/48099290) |
| 東北自動車道 | 青森方面 | 320.8 | 宮城 | 半固定 | 80 | 120 m | 2026-07 | [1](https://kuruma-news.jp/post/759271)、[2](https://nbox-life.com/2026/07/13/orbis-20260713) |
| 東北自動車道 | 東京方面 | 484.4 | 岩手 | 固定 | 120 | 110 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://motor-fan.jp/article/1514621) |
| 常磐自動車道 | 仙台方面 | 25.1 | 茨城 | 固定 |  | 90 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://bestcarweb.jp/news/704) |
| 常磐自動車道 | 東京方面 | 56.8 | 茨城 | 固定 |  | 120 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://news.infoseek.co.jp/article/motorfan_10018462/) |
| 常磐自動車道 | 東京方面 | 89.4 | 茨城 | 半固定 |  | 110 m | 2023-04 | [1](https://kuruma-news.jp/post/488666/2)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 常磐自動車道 | 仙台方面 | 89.6 | 茨城 | 半固定 |  | 130 m | 2023-04 | [1](https://kuruma-news.jp/post/488666/2)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 関越自動車道 | 新潟方面 | 59.7 | 埼玉 | 固定 | 100 | 130 m | 2023-05 | [1](https://news.infoseek.co.jp/article/motorfan_10013285/)、[2](https://minkara.carview.co.jp/userid/3533404/blog/46939719) |
| 北関東自動車道 | 高崎方面 | 23.0 | 群馬 | 半固定 |  | 100 m | 2026-11 | [1](https://kuruma-news.jp/post/748414/2)、[2](https://ameblo.jp/sora-3a/entry-12842125763.html)、[3](https://nbox-life.com/2026/11/24/orbis-20261124) |
| 北関東自動車道 | 水戸方面 | 9.4 | 群馬 | 半固定 |  | 110 m | 2024-08 | [1](https://kuruma-news.jp/post/748414/2)、[2](https://x.com/manabooooon95/status/1818787585625669660) |
| 北関東自動車道 | 高崎方面 | 121.8 | 栃木 | 半固定 |  | 130 m | 2024-04 | [1](https://kuruma-news.jp/post/746475)、[2](https://minkara.carview.co.jp/userid/345314/blog/47673770) |
| 上信越自動車道 | 上越方面 | 117.0 | 長野 | 半固定 |  | 110 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 長野自動車道 | 松本方面 | 67.6 | 長野 | 半固定 |  | 80 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 長野自動車道 | 長野方面 | 50.1 | 長野 | 半固定 |  | 110 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 北陸自動車道 | 米原方面 | 83.3 | 福井 | 半固定 |  | 90 m | 2023-05 | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 北陸自動車道 | 米原方面 | 107.0 | 福井 | 半固定 |  | 100 m | 2023-05 | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 北陸自動車道 | 新潟方面 | 107.9 | 福井 | 半固定 |  | 120 m | 2023-05 | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 阪神高速1号環状線 | 一方通行 | 7.7 | 大阪 | 半固定 |  | 70 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://news.infoseek.co.jp/article/motorfan_10018862/)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 阪神高速3号神戸線 | 大阪方面 | 4.6 | 大阪 | 半固定 |  | 80 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://news.infoseek.co.jp/article/motorfan_10018862/)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 阪神高速11号池田線 | 大阪方面 | 10.3 | 大阪 | 半固定 |  | 80 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://news.infoseek.co.jp/article/motorfan_10018862/)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 九州自動車道 | 鹿児島方面 | 70.9 | 福岡 | 半固定 |  | 60 m | 2023-05 | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 九州自動車道 | 福岡方面 | 149.6 | 熊本 | 半固定 |  | 80 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 九州自動車道 | 鹿児島方面 | 161.4 | 熊本 | 半固定 |  | 100 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 九州自動車道 | 鹿児島方面 | 211.4 | 熊本 | 半固定 |  | 80 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 福岡高速1号線（環状線外回り） | 天神方面 | 11.6 | 福岡 | 半固定 |  | 90 m | 2023-05 | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 福岡高速1号線（環状線内回り） | 百道方面 | 11.6 | 福岡 | 半固定 |  | 90 m | 2023-05 | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 仙台東部道路 | 仙台港方面 | 11.2 | 宮城 | 半固定 | 100 | 100 m | 2026-12 | [1](https://kuruma-news.jp/post/759271)、[2](https://nbox-life.com/2026/12/22/orbis-3-2-2) |
| 東関東自動車道 | 東京方面 | 32.1 | 千葉 | 固定 |  | 100 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://clicccar.com/2011/10/08/68686/) |

制限速度は、資料に書かれている所だけ。

### 位置の求め方

1. 警察庁の[交通事故統計情報のオープンデータ](https://www.npa.go.jp/publications/statistics/koutsuu/opendata/index_opendata.html)（2019〜2025 年）には、高速道路の事故ごとに「地点票のキロポスト」と緯度・経度がある（約 4 万件）。同じ路線・都道府県で前後 6 km（少ない所は 14 km）の事故を使う。
2. [国土数値情報の道路データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N13-2024.html)（2024 年）の中心線に沿って距離を測り、事故のキロポストとの差の中央の値から、目的のキロポストの位置を出す。線から 60 m、差が 350 m を超える事故は除く。
3. 車両の進行方位は、その位置の前後 60 m の線の向きから出す。
4. 誤差（表の値）は、差のばらつきから出した標準誤差の 2 倍に、キロポストの刻みの分 50 m を足したもの。150 m を超える所は載せない。

OpenStreetMap にもある 6 地点では、計算した位置との差は 11〜55 m だった。OpenStreetMap は確かめるためだけに見ていて、この一覧には何も写していない。そのためライセンスは ODbL ではなく [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)で、ファイルも分けている。本体は起動のときに 2 つを読み、150 m 以内で同じ向き（向きがわからない点を含む）のものは OpenStreetMap の 1 点にまとめる。

### 載せていない所

- **伊勢湾岸道・新名神**：条件を満たす資料がない。新名神の固定式は撤去されたという投稿がある。
- **資料が 2 つあるが 2017〜2019 年まで**：新東名 下り 213.3、中央道 下り 18.5 と 229.3、長野道 下り 11.8、九州道 下り 115.4。
- **資料が 1 つ**：東名 上り 326.7、名神 上り 429.2 と 下り 372.5、山陽道 上り 167.95、東北道 上り 141.4、関越道 下り 95.3 など。
- **位置の誤差が大きい**：北関東道 西行き 174.1。**道路データの対象外**：三陸道 上り 32.6。

撤去されたとわかったら、項目を消す。新しい所は、上の条件を満たす資料と一緒に足す。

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
