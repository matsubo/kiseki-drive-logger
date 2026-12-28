# 日本のオービス接近通知（STREET）

本体が通知するのは **235 地点**：OpenStreetMap の 197 地点から[撤去された 18 地点](#撤去された所)を除いた **179 地点**と、[公表資料から作った 64 地点](#公表資料から作った一覧)（うち 8 地点は OpenStreetMap にもあり、通知は 1 回）。**全部ではない。通知がなくても、オービスがないとは限らない。**

[OpenStreetMap の抽出](../../rocknix/cameras.json)は **197 地点、30 都道府県**。日本全域を検索したが、全国の設置場所を網羅するものではない。[OpenStreetMap（OSM）日本](https://www.openstreetmap.org/relation/382313)のデータ基準日時は **2026-12-18 06:20:51 JST**（`2026-12-17T21:20:51Z`）。個々の現地確認日や装置の稼働状況ではない。2012 年の調査日を持つ点もあり、撤去・移設や登録漏れがあり得る。通知の有無にかかわらず現地の標識・規制に従う。

[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright)。この抽出データは [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) で再配布する。データ中の出典・ライセンスと本体の「操作ガイド」のクレジットを維持する。[OSMF の表示指針](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines#Databases)参照。

## 収録範囲

- [Overpass のアジア版](https://wiki.openstreetmap.org/wiki/Overpass_API#Public_Overpass_API_instances)で日本の行政界内の [`highway=speed_camera`](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dspeed_camera) を抽出。[日本語の定義](https://wiki.openstreetmap.org/wiki/JA:Tag:highway%3Dspeed_camera)に対応する固定位置の設備を対象とする。「半固定式オービス」と明記された設置場所が 2 点ある（[n14182659306](https://www.openstreetmap.org/node/14182659306)、[n14184133221](https://www.openstreetmap.org/node/14184133221)）。移動式の目撃情報、警察の現在位置、推測地点は含めない。交通監視タグだけでは採用しない。監視タグを併記した [n4382023789](https://www.openstreetmap.org/node/4382023789) と [n4747941246](https://www.openstreetmap.org/node/4747941246) にも `highway=speed_camera` がある。
- 2026-12-13T21:20:59Z 版と同じ 197 ID（追加・削除なし）。[1 点](https://www.openstreetmap.org/node/4747941247/history)の緯度が 35.9515299 → 35.9515324（約 0.28 m 北）に変更。全点で ID と緯度・経度の組はそれぞれ一意。近接する別車線や別装置は距離だけで統合しない。
- [速度取締リレーション](https://wiki.openstreetmap.org/wiki/Relation:enforcement)（`type=enforcement`、`enforcement=maxspeed`）11 件の `device` は 10 個の既存ノードと重複。`from`・`to` は装置ではない。全 `type=enforcement`、`enforcement` に `speed` を含む要素、道路形状の `highway=speed_camera`、`man_made=speed_camera`、`camera:type`・`surveillance:type` に `speed` を含む点も照合し、別の収録対象はなかった。信号・重量の監視は対象外。[制限速度](https://wiki.openstreetmap.org/wiki/Key:maxspeed)はノードまたはリレーションで明示された 51 点のみ（km/h）。
- OSM の都道府県境（`admin_level=4`、`ISO3166-2=JP-*`）別に照合し、47 境界の合計は 197。北海道 3、東京 34、大阪 27、沖縄 8 など地域差がある。**登録 0 件**は青森、岩手、山形、千葉、新潟、富山、石川、和歌山、鳥取、島根、山口、高知、福岡、佐賀、長崎、熊本、鹿児島。設置がないという意味ではない。

## 公表資料から作った一覧

[cameras-own.json](../../rocknix/cameras-own.json)（2026-12-28 確認）は **65 地点**。半固定式は、カメラが置かれることのある拠点で、空の日もある。移動式は入れない。

**採用の条件**：今あるという、2022 年以降の資料があり、道路と方向がわかること。そのうえで、次のどれか。

- 互いに独立した 2 つの資料、または警察などの公式資料が 1 つ。
- 資料が 1 つでも、2024 年以降に、書いた人が自分で見たもの。JSON では `"proof": "one"`、表では「資料 1 つ」（7 地点）。通知はほかと同じ。

位置は、キロポストから求めた誤差が 150 m 以内か、場所の説明から 250 m 以内に決まること。キロポストは 1 つの資料だけにあることが多く、残りの資料は、道路・方向・区間が合うことを別に確かめたもの。キロポストを公表する警察は見つからなかった。[京都府警察の指針](https://www.pref.kyoto.jp/fukei/kotsu/sokudo/torisimari/documents/25kousokutai.pdf)は、名神・京滋バイパス・京都縦貫道の重点区間に半固定式を設置していると書いている。

「くるまのニュース」のこの話題の記事、その筆者の動画、2022 年のベストカーの写真は、オービスガイドの運営者によるので、合わせて 1 つと数える。Motor-Fan と clicccar も同じ会社の記事なので 1 つ。**65 地点のうち 57 は、このオービスガイドの運営者の資料にも頼っている。** 最新の資料が 2022〜2023 年の所が 29 あり、そのあとに撤去されたかもしれない。

**場所の資料の古さ**：いちばん新しい資料が、区間や路線しか書いていないことがある。その時は、キロポスト（ない所は場所の言葉）を書いた最も新しい資料の日付を、JSON の `place_seen` と、表の「場所は」に示す（30 地点）。2022 年より前なのは次の 9 地点。

- 関越道 59.7：キロポストは 2020 年の記事。2023 年の運転者は、花園ICと寄居PAの間とだけ書いている。
- C2 山手トンネル 10.64：キロポストは 2015 年ごろの記事（ページに日付がない）。2024 年の運転者は、五反田入口の合流から約 1 km 先と書いている。
- 東名 326.8：キロポストは 2021 年の記事。2026 年の運転者は、名古屋ICの手前とだけ書いている。
- 名神 今須トンネル：トンネルの出口と書いたのは 2011 年の運転者。2026 年の運転者は、関ヶ原とだけ書いている。
- 中央道 229.3：キロポストは 2019 年の記事と運転者のブログ。2024 年の同じブログは、下りのほかの装置は残っているとだけ書いている。
- 中央道 276.5：キロポストは 2015 年の同じブログ。2024 年の記事は、229.3 と同じ。
- 中央道 281.8：276.5 と同じ。
- 阪和道 93.9：キロポストは 2012 年の回答。2025 年の運転者は、海南東ICと和歌山ICの間とだけ書いている。
- 阪和道 87.2：キロポストは 2014 年の回答。2023 年と 2024 年の運転者は、紀の川を渡った先、和歌山北ICと和歌山ICの間と書いている。93.9 と 87.2 の回答は、どちらも日付のない同じサイトを挙げていて、キロポストの元は 1 つとみられる。

沖縄道 46.0 は、同じ筆者の 2 つの記事でキロポストが違う。2026 年 1 月の記事は、金武ICと宜野座ICの間の拠点も、沖縄北ICと沖縄南ICの間の拠点も「19.4」と書き、4 月の記事は前者を 46 としている。計算した位置は 46 が金武ICと宜野座ICの間、19.4 が沖縄北ICと沖縄南ICの間なので、1 月の「19.4」の片方は誤記とみて、46 を採った。

| 道路 | 方向 | キロポスト・場所 | 都道府県 | 種類 | 制限 | 誤差 | 最新の資料 | 資料 |
|---|---|---|---|---|---|---|---|---|
| 東名高速道路 | 東京方面 | 111.2 | 静岡 | 半固定 |  | 70 m | 2023-05（場所は 2023-04） | [1](https://kuruma-news.jp/post/624580)、[2](https://kuruma-news.jp/post/635714)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 東名高速道路 | 名古屋方面 | 110.1 | 静岡 | 半固定 |  | 70 m | 2023-05（場所は 2023-04） | [1](https://kuruma-news.jp/post/624580)、[2](https://kuruma-news.jp/post/635714)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 東名高速道路 | 東京方面 | 213.5 | 静岡 | 半固定 |  | 80 m | 2023-05（場所は 2023-04） | [1](https://kuruma-news.jp/post/624580)、[2](https://kuruma-news.jp/post/635714)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 新東名高速道路 | 名古屋方面 | 65.1 | 静岡 | 固定 | 120 | 70 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://news.infoseek.co.jp/article/motorfan_10017083/) |
| 新東名高速道路 | 名古屋方面 | 140.5 | 静岡 | 固定 | 120 | 80 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://news.infoseek.co.jp/article/motorfan_10007857/)、[3](https://radiolife.com/security/police/1945) |
| 新東名高速道路 | 東京方面 | 140.7 | 静岡 | 固定 | 120 | 80 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://news.infoseek.co.jp/article/motorfan_10003789/)、[3](https://news.infoseek.co.jp/article/motorfan_10007857/) |
| 新東名高速道路 | 東京方面 | 171.0 | 静岡 | 固定 | 120 | 70 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://news.infoseek.co.jp/article/motorfan_10007857/)、[3](https://radiolife.com/security/police/1945) |
| 名神高速道路 | 大阪方面 | 481.5 | 京都 | 半固定 | 80 | 80 m | 2026（場所は 2025-04） | [1](https://www.pref.kyoto.jp/fukei/kotsu/sokudo/torisimari/documents/25kousokutai.pdf)、[2](https://kuruma-news.jp/post/893448/2) |
| 京滋バイパス | 大山崎方面 | 493.9 | 京都 | 半固定 | 80 | 80 m | 2026（場所は 2025-04） | [1](https://www.pref.kyoto.jp/fukei/kotsu/sokudo/torisimari/documents/25kousokutai.pdf)、[2](https://kuruma-news.jp/post/893448/2) |
| 京都縦貫自動車道 | 丹波方面 | 87.6 | 京都 | 半固定 | 80 | 130 m | 2026（場所は 2025-04） | [1](https://www.pref.kyoto.jp/fukei/kotsu/sokudo/torisimari/documents/25kousokutai.pdf)、[2](https://kuruma-news.jp/post/893448/2) |
| 東北自動車道 | 青森方面 | 14.3 | 埼玉 | 固定 | 120 | 110 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://motor-fan.jp/article/1514621)、[3](https://news.infoseek.co.jp/article/motorfan_10013285/) |
| 東北自動車道 | 東京方面 | 37.2 | 埼玉 | 固定 | 120 | 100 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://motor-fan.jp/article/1514621) |
| 東北自動車道 | 青森方面 | 104.2 | 栃木 | 半固定 |  | 90 m | 2024-11 | [1](https://kuruma-news.jp/post/746475)、[2](https://minkara.carview.co.jp/userid/345314/blog/48099290) |
| 東北自動車道 | 青森方面 | 320.8 | 宮城 | 半固定 | 80 | 120 m | 2026-07（場所は 2024-03） | [1](https://kuruma-news.jp/post/759271)、[2](https://nbox-life.com/2026/07/13/orbis-20260713) |
| 常磐自動車道 | 仙台方面 | 25.1 | 茨城 | 固定 |  | 90 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://bestcarweb.jp/news/704) |
| 常磐自動車道 | 東京方面 | 56.8 | 茨城 | 固定 |  | 120 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://news.infoseek.co.jp/article/motorfan_10018462/) |
| 常磐自動車道 | 東京方面 | 89.4 | 茨城 | 半固定 |  | 110 m | 2023-04 | [1](https://kuruma-news.jp/post/488666/2)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 常磐自動車道 | 仙台方面 | 89.6 | 茨城 | 半固定 |  | 130 m | 2023-04 | [1](https://kuruma-news.jp/post/488666/2)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 関越自動車道 | 新潟方面 | 59.7 | 埼玉 | 固定 | 100 | 130 m | 2023-05（場所は 2020-01） | [1](https://news.infoseek.co.jp/article/motorfan_10013285/)、[2](https://minkara.carview.co.jp/userid/3533404/blog/46939719) |
| 北関東自動車道 | 高崎方面 | 23.0 | 群馬 | 半固定 |  | 100 m | 2026-11（場所は 2024-02） | [1](https://kuruma-news.jp/post/748414/2)、[2](https://ameblo.jp/sora-3a/entry-12842125763.html)、[3](https://nbox-life.com/2026/11/24/orbis-20261124) |
| 北関東自動車道 | 水戸方面 | 9.4 | 群馬 | 半固定 |  | 110 m | 2024-08 | [1](https://kuruma-news.jp/post/748414/2)、[2](https://x.com/manabooooon95/status/1818787585625669660) |
| 北関東自動車道 | 高崎方面 | 121.8 | 栃木 | 半固定 |  | 130 m | 2024-04 | [1](https://kuruma-news.jp/post/746475)、[2](https://minkara.carview.co.jp/userid/345314/blog/47673770) |
| 上信越自動車道 | 上越方面 | 117.0 | 長野 | 半固定 |  | 110 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 長野自動車道 | 松本方面 | 67.6 | 長野 | 半固定 |  | 80 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 長野自動車道 | 長野方面 | 50.1 | 長野 | 半固定 |  | 110 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 北陸自動車道 | 米原方面 | 83.3 | 福井 | 半固定 |  | 90 m | 2023-05（場所は 2023-04） | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 北陸自動車道 | 米原方面 | 107.0 | 福井 | 半固定 |  | 100 m | 2023-05（場所は 2023-04） | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 阪神高速1号環状線 | 一方通行 | 7.7 | 大阪 | 半固定 |  | 70 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://news.infoseek.co.jp/article/motorfan_10018862/)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 阪神高速3号神戸線 | 大阪方面 | 4.6 | 大阪 | 半固定 |  | 80 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://news.infoseek.co.jp/article/motorfan_10018862/)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 阪神高速11号池田線 | 大阪方面 | 10.3 | 大阪 | 半固定 |  | 80 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://news.infoseek.co.jp/article/motorfan_10018862/)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 九州自動車道 | 鹿児島方面 | 70.9 | 福岡 | 半固定 |  | 60 m | 2023-05（場所は 2023-04） | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 九州自動車道 | 福岡方面 | 149.6 | 熊本 | 半固定 |  | 80 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 九州自動車道 | 鹿児島方面 | 161.4 | 熊本 | 半固定 |  | 100 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 九州自動車道 | 鹿児島方面 | 211.4 | 熊本 | 半固定 |  | 80 m | 2023-04 | [1](https://kuruma-news.jp/post/514050)、[2](https://bestcarweb.jp/feature/column/406188)、[3](https://clicccar.com/2023/04/19/1277270/) |
| 福岡高速1号線（環状線外回り） | 天神方面 | 11.6 | 福岡 | 半固定 |  | 90 m | 2023-05（場所は 2023-04） | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 福岡高速1号線（環状線内回り） | 百道方面 | 11.6 | 福岡 | 半固定 |  | 90 m | 2023-05（場所は 2023-04） | [1](https://kuruma-news.jp/post/635714)、[2](https://clicccar.com/2023/04/19/1277270/) |
| 東関東自動車道 | 東京方面 | 32.1 | 千葉 | 固定 |  | 100 m | 2022-10 | [1](https://kuruma-news.jp/post/566848/2)、[2](https://clicccar.com/2011/10/08/68686/) |
| 道央自動車道 | 札幌方面 | 65.4 | 北海道 | 半固定 |  | 100 m | 2026-04 | [1](https://kuruma-news.jp/post/1040379/2)、[2](https://www.youtube.com/watch?v=XymEE5z1HJ8) |
| 道央自動車道 | 苫小牧方面 | 43.9 | 北海道 | 半固定 |  | 130 m | 2026-04 | [1](https://kuruma-news.jp/post/1040379/2)、[2](https://akamimi1964.com/entry/2026/04/19/013719) |
| 道東自動車道 | 帯広方面 | 13.5 | 北海道 | 半固定 |  | 90 m | 2026-04 | [1](https://kuruma-news.jp/post/1040379/2)、[2](https://www.youtube.com/watch?v=-o3zFC92sIM) |
| 仙台東部道路 | 仙台港方面 | 11.2 | 宮城 | 半固定 |  | 100 m | 2024-06（場所は 2024-03） | [1](https://kuruma-news.jp/post/759271)、[2](https://minkara.carview.co.jp/userid/214102/blog/47645905/)、[3](https://minkara.carview.co.jp/userid/1535348/spot/853659/) |
| 三陸沿岸道路 | 仙台港方面 | 32.6 | 宮城 | 半固定 |  | 90 m | 2024-05（場所は 2024-03） | [1](https://kuruma-news.jp/post/759271)、[2](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q11295293976)、[3](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q13297073808) |
| 東北自動車道 | 東京方面 | 141.4 | 栃木 | 半固定 |  | 120 m | 2024-04（場所は 2024-02） | [1](https://kuruma-news.jp/post/746475)、[2](https://minkara.carview.co.jp/userid/214102/blog/47645905/) |
| 関越自動車道 | 新潟方面 | 95.3 | 群馬 | 半固定 |  | 110 m | 2024-02 | [1](https://kuruma-news.jp/post/748414/2)（資料 1 つ） |
| 国道16号（西大宮バイパス） | 川越方面 | 西遊馬、県道2号からの合流 | 埼玉 | 固定 |  | 200 m | 2026-06（場所は 2022-02） | [1](https://minkara.carview.co.jp/userid/118420/blog/32827731/)、[2](https://www.youtube.com/watch?v=e5X5SFslUnA)、[3](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q14329178199) |
| 首都高速中央環状線（山手トンネル、外回り） | 大橋JCT方面 | 10.64 | 東京 | 固定 |  | 180 m | 2024-11（場所は 2015） | [1](https://radiolife.com/security/police/1972/)、[2](https://motor-fan.jp/article/1530099/)、[3](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q14307291539)（トンネル内） |
| 首都高速中央環状線（外回り） | 小菅JCT方面 | 千住新橋からの合流 | 東京 | 固定 |  | 200 m | 2026-04 | [1](https://www.youtube.com/watch?v=yFeDjTDQ-zc)（資料 1 つ） |
| 東名高速道路 | 東京方面 | 326.8 | 愛知 | 固定 | 100 | 60 m | 2026-02（場所は 2021-04） | [1](https://carview.yahoo.co.jp/news/detail/90f9262f6f12f2ffc3fef0c194077558c886dcc9/)、[2](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q14325800994) |
| 名神高速道路 | 名古屋方面 | 今須トンネルの出口 | 岐阜 | 固定 |  | 200 m | 2026-02（場所は 2011-12） | [1](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q1177324351)、[2](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q14325800994) |
| 北陸自動車道 | 新潟方面 | 135.2 | 石川 | 半固定 | 80 | 120 m | 2025-04 | [1](https://kuruma-news.jp/post/893448/3)（資料 1 つ） |
| 北陸自動車道 | 新潟方面 | 167.3 | 石川 | 半固定 | 100 | 150 m | 2026-08（場所は 2025-04） | [1](https://kuruma-news.jp/post/893448/3)、[2](https://www.hokkoku.co.jp/articles/tym/2208298)、[3](https://news-uwasa.com/2026/08/26/72062/) |
| 北陸自動車道 | 米原方面 | 187.2 | 石川 | 半固定 | 80 | 130 m | 2025-04 | [1](https://kuruma-news.jp/post/893448/3)（資料 1 つ） |
| 中央自動車道 | 名古屋方面 | 229.3 | 長野 | 固定 | 80 | 80 m | 2024-05（場所は 2019-04） | [1](https://home.kingsoft.jp/news/transport/motorfan/10009057.html)、[2](https://minkara.carview.co.jp/userid/674478/blog/42609624/)、[3](https://minkara.carview.co.jp/userid/674478/blog/47691801/) |
| 中央自動車道 | 名古屋方面 | 276.5 | 岐阜 | 固定 |  | 90 m | 2024-05（場所は 2015-04） | [1](https://minkara.carview.co.jp/userid/674478/blog/35455649/)、[2](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q10143584175)、[3](https://www.youtube.com/watch?v=U9_GK5T4hF8)、[4](https://minkara.carview.co.jp/userid/674478/blog/47691801/) |
| 中央自動車道 | 名古屋方面 | 281.8 | 岐阜 | 固定 |  | 90 m | 2024-05（場所は 2015-04） | [1](https://minkara.carview.co.jp/userid/674478/blog/35455649/)、[2](https://www.youtube.com/watch?v=U9_GK5T4hF8)、[3](https://minkara.carview.co.jp/userid/674478/blog/47691801/) |
| 京奈和自動車道 | 和歌山方面 | 97.4 | 和歌山 | 半固定 |  | 60 m | 2025-10（場所は 2025-04） | [1](https://kuruma-news.jp/post/893448/3)、[2](https://ameblo.jp/pochi-nara/entry-12906725933.html)、[3](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q12320778272) |
| 阪和自動車道 | 松原方面 | 93.9 | 和歌山 | 固定 | 80 | 60 m | 2025-10（場所は 2012-12） | [1](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q1198843786)、[2](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q10320565500) |
| 阪和自動車道 | 白浜方面 | 87.2 | 和歌山 | 固定 | 80 | 60 m | 2024-02（場所は 2014-07） | [1](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q12131820502)、[2](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q13284531843)、[3](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q14292941689) |
| 高松自動車道 | 愛媛方面 | 131.2 | 香川 | 半固定 |  | 80 m | 2026-04 | [1](https://kuruma-news.jp/post/1040379/2)、[2](https://himajinstr.blog/archives/2026/04/25-2020.html) |
| 高松自動車道 | 徳島方面 | 21.6 | 香川 | 半固定 |  | 60 m | 2026-04 | [1](https://kuruma-news.jp/post/1040379/2)、[2](https://himajinstr.blog/archives/2026/04/12-0601.html) |
| 高松自動車道 | 愛媛方面 | 33.9 | 香川 | 半固定 |  | 60 m | 2026-05 | [1](https://kuruma-news.jp/post/1040379/2)、[2](https://himajinstr.blog/archives/2026/05/09-0701.html) |
| 高知自動車道 | 高知方面 | 川口トンネルの手前、大豊ICの約1km手前 | 高知 | 固定 | 80 | 250 m | 2025-09 | [1](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q13179693578)、[2](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q10319807440) |
| 沖縄自動車道 | 許田方面 | 46.0 | 沖縄 | 半固定 |  | 70 m | 2026-04 | [1](https://kuruma-news.jp/post/1040379/2)、[2](https://kuruma-news.jp/post/1001648)（資料 1 つ） |
| 沖縄自動車道 | 那覇方面 | 19.4 | 沖縄 | 半固定 |  | 70 m | 2026-04 | [1](https://kuruma-news.jp/post/1040379/2)、[2](https://kuruma-news.jp/post/1001648)（資料 1 つ） |
| 沖縄自動車道 | 那覇方面 | 8.0 | 沖縄 | 半固定 |  | 70 m | 2026-04 | [1](https://kuruma-news.jp/post/1040379/2)（資料 1 つ） |

制限速度は、資料に書かれている所だけ。北海道のキロポストは、札幌から各方面へ数える。

**トンネル内**（JSON では `in_tunnel`）では衛星の測位ができないので、本体は通知しない。上の道路を走る車に間違って知らせないためでもある。KISEKI Web の地図のために載せている。

### 位置の求め方

1. 警察庁の[交通事故統計情報のオープンデータ](https://www.npa.go.jp/publications/statistics/koutsuu/opendata/index_opendata.html)（2019〜2025 年）には、高速道路の事故ごとに「地点票のキロポスト」と緯度・経度がある（約 4 万件）。同じ路線で前後 6 km（少ない所は 14 km、北陸道の 135.2 だけは 30 km）の事故を使う。
2. [国土数値情報の道路データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N13-2024.html)（2024 年）の中心線に沿って距離を測り、事故のキロポストとの差の中央の値から、目的のキロポストの位置を出す。線から 60 m、差が 350 m を超える事故は除く。
3. 車両の進行方位は、その位置の前後 60 m の線の向きから出す。
4. 誤差（表の値）は、差のばらつきから出した標準誤差の 2 倍に、キロポストの刻みの分 50 m を足したもの。150 m を超える所は載せない。道央道の 43.9 と北陸道の 167.3 は、前後 6 km では 173 m と 231 m になったので、14 km に広げた（124 m と 145 m）。どちらも、広げても位置は約 30 m しか変わらなかった。通知に使わないトンネル内の 1 地点（180 m）だけは別。北陸道の 135.2 は、近くの事故が少ないので計算値（71 m）より大きくした。
5. キロポストのない 4 地点は、同じ中心線の上で、資料の言葉に合う所に置いた：西大宮バイパスは県道2号からの合流、千住新橋は入口の合流、今須トンネルは名古屋側の出口から 100 m、大豊は川口トンネルの入口から約 230 m 手前。誤差（200〜250 m）は、言葉に合う範囲から見積もった。
6. 出てきた位置の町名を[国土地理院の逆ジオコーダー](https://maps.gsi.go.jp/)で調べ、[国土数値情報の高速道路データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N06-2024.html)（2024 年度の現況）の IC の位置と合わせて、資料の区間や町名と合うことを確かめた。

本体は前方 ±30° を見て、2000 m 手前から知らせる。位置は道路の中心線の上にあるので、250 m ずれても通知は出る。ただし、始まりと終わり、表示する距離が、その分ずれる。

OpenStreetMap にもある 8 地点では、計算した位置との差は 11〜55 m だった。OpenStreetMap は確かめるためだけに見ていて、この一覧には何も写していない。そのためライセンスは ODbL ではなく [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)で、ファイルも分けている。本体は起動のときに 2 つを読み、150 m 以内で同じ向き（向きがわからない点を含む）のものは OpenStreetMap の 1 点にまとめる。沖縄道の 8.0 の約 460 m 手前には、2012 年の調査による OpenStreetMap の点がある。撤去の資料がないので、両方で知らせる。

### 載せなかった所

今あるという資料はあるが、条件に足りない所と、理由。

| 道路 | 方向 | 場所 | 都道府県 | 理由 |
|---|---|---|---|---|
| 北関東自動車道 | 西行き | 174.1（茨城町東ICと茨城町JCTの間） | 茨城 | 位置の誤差が 246 m。近くの事故のキロポストが、位置と 1 km 以上食い違う |
| 山形自動車道 | 山形方面 | 寒河江SAの約 2 km 先 | 山形 | 「約 2 km」だけで、250 m 以内に決まらない |
| 館山自動車道 | 千葉方面 | 木更津北ICの先 | 千葉 | 1.5 km 先と 5 km 先の 2 通りの資料がある |
| 首都高速中央環状線（外回り） | 西池袋方面 | 中野長者橋と西池袋の間（トンネル内） | 東京 | 出入口の間としかわからない |
| 東名高速道路 | 東京方面 | 岡崎ICの手前 | 愛知 | 「出口の 9 km 手前」だけで、位置が決まらない |
| 関越自動車道 | 新潟方面 | 小千谷市片貝 | 新潟 | 片貝町の区間が約 3 km ある |
| 北陸自動車道 | 新潟方面 | 柏崎ICと西山ICの間 | 新潟 | 区間しかわからない |
| 北陸自動車道 | 米原方面 | 370（上越市柿崎区上下浜） | 新潟 | 2014 年の記事と、2024 年に通った運転者がいる。誤差は前後 6 km の事故で 315 m。14 km に広げると 104 m だが、位置が約 200 m 動くので、150 m 以内とは言えない |
| 北陸自動車道 | 新潟方面 | 107.8（福井北ICと丸岡ICの間） | 福井 | 資料が 1 つで、2023 年のもの |
| 中央自動車道 | 名古屋方面 | 193.9 | 長野 | 1 人の資料。場所を名指ししたのは 2015 年 |
| 名古屋高速5号万場線 |  | 名古屋市中村区畑江通 | 愛知 | 愛知県の公表資料にあるが、方向が書かれていない |
| 国道23号（名四国道） |  | 名古屋市緑区大高町 | 愛知 | 同上 |
| 国道1号 | 名古屋方面 | 豊橋市の一里山交差点の先 | 愛知 | 交差点からの距離がわからない |
| 阪神高速13号東大阪線 | 環状線方面 | 高井田付近の非常駐車帯 | 大阪 | 非常駐車帯の位置を示す公的データがない |
| 国道2号（加古川バイパス） | 神戸方面 | 加古川東ランプの約 2 km 先 | 兵庫 | 「約 2 km」だけで、位置が決まらない |
| 国道43号 | 神戸方面 | 芦屋市竹園町 | 兵庫 | 方向を書いた資料が、ほかの一覧の転載とみられる 1 つだけ |
| 国道43号 | 神戸方面 | 尼崎市道意町付近 | 兵庫 | 2 つの資料が同じ装置のことか、わからない |
| 山陽自動車道 | 広島方面 | 防府西ICの先（防府市大崎） | 山口 | 大崎の区間が 2 km を超える |
| 長崎自動車道 | 長崎方面 | 佐賀大和ICの約 5 km 先（小城市三日月町織島） | 佐賀 | 織島の区間が約 1.8 km ある |
| 東九州自動車道 | 別府方面 | 大分松岡PAの手前（大分市横尾） | 大分 | 町名と「松岡PA 1 km」の標識とで、位置が約 600 m 食い違う |
| 九州自動車道 | 鹿児島方面 | 306.2 | 鹿児島 | 警察庁の表では、鹿児島県の固定式は 0（2024 年 3 月末） |
| 東北自動車道 | 東京方面 | 484.4 | 岩手 | 0.9.6 まで登録していた。警察庁の表では、岩手県の固定式は 2023 年 3 月末の 2 から、2024 年 3 月末に 0 になり、2023 年の撮影も 0。残っていると書く運転者の回答（2024 年 9 月）はあるが、見た日は書かれていない |
| 東北自動車道 | 青森方面 | 454.8 | 岩手 | 同上 |

**今あるかわからない所**（109）。2022 年以降に、その場所を書いた資料が見つからなかった：

- 宮城：東北自動車道（青森方面） 373.5、三本木PAの先、「古川IC 2km」標識の約400m先（大崎市古川塚目）／国道4号（仙台方面）、大崎市、ファミリーマート通過後
- 秋田：秋田自動車道（北上方面）、河辺JCTの手前／秋田自動車道（秋田方面）、山内PAから西へ行った所／秋田県道56号（両方向）、潟上市天王（天王町天王）
- 福島：東北自動車道（青森方面） 176.6、白河中央スマートICの終わり付近（阿武隈川から約3km、東北新幹線の交差の先の緩い右カーブ）／東北自動車道（東京方面） 196.45、須賀川ICの約2km先（鏡石スマートICとの間）／東北自動車道（東京方面） 268.5、国見ICから約8km先（上下線をまたぐ門型）
- 茨城：国道6号（東京方面）、土浦バイパス、中貫交差点から1km余り先
- 埼玉：国道17号（東京方面）、北本市深井
- 千葉：首都高速湾岸線（市川・千葉方面）、千鳥町と湾岸市川ICの間、西行き市川本線料金所の横（右側）／国道16号（千葉方面）、八千代市米本／国道16号（方向不明）、柏市大島田、オートバックスの先／国道126号（九十九里・成東）、東金市、小野交差点の先（東金ICから九十九里有料道路へ行く途中）
- 東京：首都高速都心環状線（浜崎橋JCT方面） 1.3、京橋JCTの先（高架下）／首都高速都心環状線（江戸橋JCT方面）、京橋と京橋JCTの間／首都高速5号池袋線（板橋JCT・都心方面） 17.5、戸田南ランプの先、荒川を渡った後の急なカーブ／首都高速5号池袋線（戸田南）、板橋本町の先（2基続く1基目）／首都高速5号池袋線（戸田南）、志村PAの直前（2基続く2基目）／首都高速5号池袋線（戸田南）、高島平を過ぎた所／首都高速7号小松川線（両国JCT方面）、錦糸町と両国JCTの間（左側）／首都高速9号深川線（辰巳JCT方面）、木場と塩浜の間（首都高速道路 木場分室の出入口）／国道357号（新木場・葛西）、東雲交差点の約150m手前／国道357号（お台場方面）、東雲交差点の約150m手前（りんかい線東雲駅の横）／国道6号（都心方面）、葛飾区白鳥付近、環七を過ぎた所／環七通り（都道318号）（葛飾方面）、江戸川区大杉5-36／首都高速4号新宿線（高井戸方面）、渋谷区代々木神園町
- 神奈川：首都高速神奈川2号三ツ沢線（保土ケ谷JCT方面）、三ツ沢と保土ケ谷JCTの間
- 富山：北陸自動車道（米原方面）、立山町、立山ICと流杉PAの間／国道160号（高岡方面）、氷見市
- 石川：のと里山海道（輪島方面）、米出IC下り付近／北陸自動車道（米原方面）、能美IC上り付近
- 福井：国道416号（藤島通り）（国道8号方面）、福井市林町・若栄町、コマツ営業所付近（福井北ICから市街へ）／国道8号（福井バイパス）（加賀方面）、福井市新田本町、福井大橋の手前／国道158号（大野方面）、福井市篠尾町、荒木新保交差点と天神交差点の間
- 長野：中央自動車道（東京方面） 229.3、飯島町／国道19号（名古屋方面）、木曽町日義（宮ノ越付近）／国道19号（塩尻方面）、南木曽町田立
- 岐阜：中央自動車道（東京方面） 281.9、下り281.8kpの向かい／中央自動車道（東京方面） 314.7／東海北陸自動車道（富山方面） 15.0、岐阜各務原ICと関ICの間（各務原ICの約2km先）／東海北陸自動車道（富山方面） 72.5、ぎふ大和ICと白鳥ICの間（大和ICの約7km先）／国道156号（上下）、郡上市白鳥町中津屋／市道（方向不明）、大垣市三塚町（生活道路、センシスSSS）
- 静岡：東名高速道路（名古屋方面） 217.6、掛川ICと袋井ICの間、袋井IC 2km手前の看板の先／東名高速道路（名古屋方面） 183.0、焼津ICと吉田ICの間（吉田ICの2.2km手前）／東名高速道路（東京方面）、焼津IC出口の8.6km手前／東名高速道路（名古屋方面） 159.1、清水ICと静岡ICの間、日本平PAの先／国道1号（東京方面）、浜松市南区福塚町
- 愛知：東名高速道路（名古屋方面） 285.8、音羽蒲郡ICと岡崎ICの間、美合PAの手前／新東名高速道路（名古屋方面） 213.3、新城市矢部、長篠設楽原PAの先（追越車線）／国道1号（東京方面）、豊橋市大岩町・二川町、シンフォニアテクノロジーの前付近／国道1号（名古屋方面）、岡崎市藤川町、道の駅藤川宿の約800m西／国道23号（豊橋バイパス）（名古屋方面）、豊橋市富久縞町／国道23号（知立バイパス）（蒲郡・豊橋方面）、知立市上重原町、上重原ICの先（高架上）／国道22号（名岐バイパス）（名古屋方面）、一宮市、木曽川を渡って約1.5km、北方狐塚交差点の先／国道248号（蒲郡方面）、幸田町大草付近／国道247号（西知多産業道路）（知多方面）、東海市元浜町、加家ICの先（横須賀ICの手前）／伊勢湾岸自動車道（四日市方面）、豊田南IC出口の0.3km手前／名古屋第二環状自動車道（名二環）（外回り）、松河戸IC付近
- 三重：国道1号（亀山バイパス）（大阪方面）、亀山市羽若町、羽若町交差点の約1km先／国道23号（方向不明）、鈴鹿市／国道1号（四日市方面）、桑名市長島町、又木交差点の先
- 大阪：国道26号（第二阪和国道）（大阪方面）、箱の浦ランプ～箱作ランプ間／国道26号（泉南）、岸和田市、西之内東交差点の先
- 兵庫：山陽自動車道（岡山方面） 5.9、神戸北IC～淡河PA間、陸橋の直後／山陽自動車道（岡山方面） 50.0、山陽姫路東IC合流付近／国道43号（大阪方面）、西宮市鳴尾付近／国道43号（大阪方面）、尼崎市西本町、貴布祢交差点の先約290m／国道43号（大阪方面）、神戸市 大石～新在家
- 岡山：山陽自動車道（神戸方面） 167.95、鴨方IC先（浅口市金光町上竹）
- 広島：山陽自動車道（下関方面） 187.8、笠岡IC～福山東IC間（福山市坪生町）／国道2号（西広島バイパス）（広島方面）、広島市佐伯区坪井・五日市付近／国道54号（方向不明）、安芸高田市吉田町桂
- 山口：中国自動車道（下関方面）、王司PAの手前（下関市王司神田町）
- 愛媛：国道11号（松山方面）、松山市水泥町／国道56号（松前方面）、伊予郡松前町
- 福岡：九州自動車道（熊本方面） 115.4、広川SA～八女IC間（八女郡広川町）／九州自動車道（福岡方面） 100.6、久留米IC～鳥栖JCT間（小郡市服童）／国道10号（東）、築上郡築上町
- 佐賀：長崎自動車道（鳥栖方面）、東脊振IC～山浦PA間（みやき町簑原）
- 熊本：九州自動車道（鹿児島方面） 184.9、御船IC～緑川PA間
- 大分：国道10号（別府方面）、日出町豊岡、太田信号の先約800m

2022 年以降の資料はあるが、食い違うか、使われていないとみられるか、場所や方向が足りない：

- 岩手：国道4号（東京方面）、岩手町。奥中山から坂を下って約3km、「マンガ館まで4キロ」の縦看板から約300m先
- 秋田：東北自動車道（東京方面） 611.4、小坂PAから約2.5km先、「小坂・十和田町出口1km」標識の直後の陸橋付近
- 栃木：東北自動車道（青森方面） 101.1、大谷PAの約2km先（宇都宮ICの手前）
- 東京：首都高速中央環状線（山手トンネル）（大井JCT方面） 11.24、五反田出口の約1km手前／首都高速中央環状線（山手トンネル）（中野長者橋方面）、西池袋と中野長者橋の間（東中野）／首都高速中央環状線（板橋JCT方面）、千住新橋と扇大橋の間
- 神奈川：国道246号（大井松田方面）、秦野市菖蒲、菖蒲交差点の約1km先
- 静岡：東名高速道路（東京方面） 215.3、掛川ICと袋井ICの間（半固定式213.5の手前）
- 愛知：名神高速道路（名古屋方面）、羽島ICと一宮JCTの間、木曽川を渡った後
- 京都：名神高速道路（大阪方面） 493.1、長岡京市神足（京都南IC～茨木IC）
- 大阪：阪神高速12号守口線（方向不明）、守口を入ってすぐの非常駐車帯
- 兵庫：阪神高速5号湾岸線（方向不明）、芦屋浜／国道312号（北）、姫路市砥堀
- 奈良：国道25号（名阪国道）（亀山方面）、山添村切幡、小倉ICの先
- 和歌山：阪和自動車道（湯浅御坊道路）（白浜方面）、川辺IC出口の先
- 岡山：岡山自動車道（方向不明）、賀陽IC～総社IC間か
- 広島：山陽自動車道（山口方面） 264.0、西条IC～志和IC間
- 山口：山陽自動車道（下関方面） 371.8、徳山東IC～徳山西IC間、平原トンネル手前（周南市平原町）／中国自動車道（下関方面）、美祢西IC付近
- 愛媛：松山自動車道（高松方面）、新居浜ICの先
- 福岡：九州自動車道（両方向） 38.4、鞍手PA～若宮IC間／九州自動車道（門司方面） 1.5、新門司IC～門司IC間
- 長崎：長崎自動車道（長崎方面）、大村IC通過後、木場PAの手前
- 熊本：九州自動車道（福岡方面） 191.7、松橋IC～緑川PA間（宇城市松橋町小保山）／九州自動車道（鹿児島方面） 161.1、植木IC～北熊本SA間
- 大分：国道10号（別大国道）（大分方面）、別府市～大分市間

ほかに 99 か所は、撤去の資料があり、もともとどちらの一覧にもなかった。

**探して見つからなかったもの**：警察の公表資料、入札、議会の記録、判決、報道のどれにも、固定式の場所の一覧はなかった。入札でわかったのは撤去だけ。首都高速は、中央環状線のほかに、2020 年より後の場所ごとの資料がなかった。青森・鳥取・島根では、今ある所を確かめられなかった。

## 撤去された所

[cameras-removed.json](../../rocknix/cameras-removed.json)（CC BY 4.0）は、OpenStreetMap にはあるが、撤去の資料がある **18 地点**。本体はここでは通知しない。OpenStreetMap の抽出そのものは変えず、ノードの ID だけを参照する。ファイルがない、または壊れているときは、すべての点で通知する。

条件は、道路・方向・町が疑いなく合い、**その装置が撤去された**と、公式の発表、公表された記事、または互いに独立した 2 人の運転者が書いていること。1 つの回答や投稿だけでは、通知を止めない。香川県の 4 地点は 1 人のブログによるが、装置ごとに現地へ行き、日付と写真を付けて書いているので、公表された記事として扱う。環状2号の 2 つの投稿は別のアカウントで、3 日違い。別人であることまでは確かめられない。北海道の 2 地点は、一般道の 68 機がすべて撤去されたという、道警への取材による新聞記事と、道内の固定式は江別東ICと岩見沢ICの間の 1 つだけという資料による。ノードに方向がない所は、その町にほかの装置の資料がないこと、または県内の一般道に 1 つも残っていないことを確かめた。

| ノード | 道路 | 場所 | 都道府県 | 最初の報告 | 資料 |
|---|---|---|---|---|---|
| [n31295427](https://www.openstreetmap.org/node/31295427) | 首都高速都心環状線（外回り） | 港区芝公園付近 | 東京 | 2018-04 | [1](https://news.infoseek.co.jp/article/motorfan_10003808/) |
| [n577524525](https://www.openstreetmap.org/node/577524525) | 首都高速4号新宿線（下り） | 三宅坂ランプの先（港区元赤坂1） | 東京 | 2019-01 | [1](https://news.infoseek.co.jp/article/motorfan_10007663/) |
| [n5607484647](https://www.openstreetmap.org/node/5607484647) | 首都高速神奈川3号狩場線（上り） | 4.3、横浜市南区浦舟町2 | 神奈川 | 2020-12 | [1](https://news.infoseek.co.jp/article/motorfan_10017799/) |
| [n8810960183](https://www.openstreetmap.org/node/8810960183) | 横浜市道環状2号線（磯子方面） | 横浜市保土ケ谷区川島町 | 神奈川 | 2025-01 | [1](https://x.com/kyo_suk/status/1882248381210476570)、[2](https://x.com/lagopus_gxpa16/status/1883530713619931305) |
| [n1386204335](https://www.openstreetmap.org/node/1386204335) | 国道7号（下り） | 秋田市浜田 | 秋田 | 2019-09 | [1](https://news.infoseek.co.jp/article/motorfan_10011624/) |
| [n4595606995](https://www.openstreetmap.org/node/4595606995) | 士幌町の一般道 | 士幌町中士幌 | 北海道 | 2022-12 | [1](https://sangyousokuhou.blog.jp/archives/19695835.html)、[2](https://carview.yahoo.co.jp/news/detail/2a2e3fcf7743a7e96b5de6a881e526c8ea050248/)、[3](https://driver-web.jp/articles/detail/41045) |
| [n3704154636](https://www.openstreetmap.org/node/3704154636) | 厚真町の道路 | 厚真町共和 | 北海道 | 2022-12 | [1](https://sangyousokuhou.blog.jp/archives/19695835.html)、[2](https://carview.yahoo.co.jp/news/detail/2a2e3fcf7743a7e96b5de6a881e526c8ea050248/)、[3](https://driver-web.jp/articles/detail/41045) |
| [n634339521](https://www.openstreetmap.org/node/634339521) | 香川県道16号（上り） | 高松市香西北町 | 香川 | 2023-07 | [1](https://himaj.in/blog/archives/2023/07/09-1604.php)、[2](https://himajinstr.blog/archives/2024/02/13-2014.html) |
| [n2468642834](https://www.openstreetmap.org/node/2468642834) | 国道11号（上り） | 高松市御厩町 | 香川 | 2023-02 | [1](https://himajinstr.blog/archives/2023/02/28-2050.html)、[2](https://himajinstr.blog/archives/2024/02/13-2014.html) |
| [n538715409](https://www.openstreetmap.org/node/538715409) | 香川県道10号 | 高松市由良町 | 香川 | 2024-02 | [1](https://himajinstr.blog/archives/2024/02/12-1058.html)、[2](https://himajinstr.blog/archives/2024/02/13-2014.html) |
| [n2339276652](https://www.openstreetmap.org/node/2339276652) | 香川県道10号 | 三木町 | 香川 | 2024-02 | [1](https://himajinstr.blog/archives/2024/02/12-1058.html)、[2](https://himajinstr.blog/archives/2024/02/13-2014.html) |
| [n612807214](https://www.openstreetmap.org/node/612807214) | 松山自動車道（下り） | いよ西条ICと石鎚山SAの間 | 愛媛 | 2023-12 | [1](https://minkara.carview.co.jp/userid/767968/blog/47405683/)、[2](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q12291119517) |
| [n832650215](https://www.openstreetmap.org/node/832650215) | 中国自動車道（上り） | 49.0、滝野社ICとひょうご東条ICの間 | 兵庫 | 2018-03 | [1](https://news.infoseek.co.jp/article/motorfan_10006962/)、[2](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q10187438880) |
| [n5599344716](https://www.openstreetmap.org/node/5599344716) | 国道423号（北行き） | 吹田市春日1 | 大阪 | 2020-05 | [1](https://news.infoseek.co.jp/article/motorfan_10014953/)、[2](https://news.infoseek.co.jp/article/motorfan_10015460/) |
| [n5592599418](https://www.openstreetmap.org/node/5592599418) | 国道423号（南行き） | 吹田市春日1 | 大阪 | 2020-05 | [1](https://news.infoseek.co.jp/article/motorfan_10014953/)、[2](https://news.infoseek.co.jp/article/motorfan_10015460/) |
| [n1998449006](https://www.openstreetmap.org/node/1998449006) | 大阪府道2号中央環状線（外回り） | 豊中市新千里東町 | 大阪 | 2021-04 | [1](https://news.infoseek.co.jp/article/motorfan_10018752/) |
| [n2552533081](https://www.openstreetmap.org/node/2552533081) | 国道9号（西行き） | 京都市西京区大枝沓掛町 | 京都 | 2020-01 | [1](https://news.infoseek.co.jp/article/motorfan_10012955/) |
| [n1998682620](https://www.openstreetmap.org/node/1998682620) | 名神高速道路（下り） | 430.7、秦荘PAの先 | 滋賀 | 2019-09 | [1](https://news.infoseek.co.jp/article/motorfan_10011458/)、[2](https://news.infoseek.co.jp/article/motorfan_10012955/)、[3](https://news.infoseek.co.jp/article/motorfan_10015460/) |

**疑いがあり、通知を続ける所**：

- [n267810141](https://www.openstreetmap.org/node/267810141)（首都高速4号、代々木）：「4号にはもうない」という 2019 年の記事だけで、装置の名指しがない。
- [n775528161](https://www.openstreetmap.org/node/775528161)（国道6号、ひたちなか市）：茨城県の一般道に 1 つ残ったのが、ここか土浦市か、わからない。
- [n6743732060](https://www.openstreetmap.org/node/6743732060)（狩場線、横浜市南区万世町）：撤去されたのは浦舟町の 2 つで、町名が合わない。
- [n1998530522](https://www.openstreetmap.org/node/1998530522)（阪神高速13号、高井田付近、東行き）：撤去の報告があるが、[1 つの質問と回答](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q13297440598)（2024 年 5 月）だけ。
- [n3999960984](https://www.openstreetmap.org/node/3999960984)（名阪国道、天理市福住町、下り）：撤去の報告があるが、[1 つの質問と回答](https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q13315034238)（2025 年 5 月）だけ。
- [n3999991403](https://www.openstreetmap.org/node/3999991403)（名阪国道、針）：1 つの回答の一言だけ。
- [n8119414991](https://www.openstreetmap.org/node/8119414991)（高松市牟礼町）：県内の一般道に残っていないという資料はあるが、撤去の一覧にこの場所がない。
- [n5027311790](https://www.openstreetmap.org/node/5027311790)、[n260952723](https://www.openstreetmap.org/node/260952723)（国道11号、徳島県）：一般道に残っていないという回答だけ。
- [n2420390627](https://www.openstreetmap.org/node/2420390627)（岐南町八剣北）：撤去の記事と、丁目と路線が合わない。
- 京都府の一般道の、国道9号の西行き（上の表）を除く点：「もうない」という 1 つの回答だけ。

### 更新

条件を満たさない所は載せない。撤去されたとわかったら、公表資料から作った一覧からは項目を消し、OpenStreetMap の点は `cameras-removed.json` に足す。新しい所は、上の条件を満たす資料と一緒に足す。

## 進行方向と通知

[OSM の `direction`](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dspeed_camera#Tags_used_in_combination) はカメラの向きで、車両の進行方向とは限らない。撮影は前方・後方どちらからもあり得るため、そのまま使ったり一律に 180° 反転したりしない。JSON の `direction` は**車両の進行方向**（真北 0°、時計回り、整数度、複数は `;` 区切り）。各方位の根拠は同じ順の `direction_source` から追える。

- 8 点：リレーション（`r`）の `from` → `to`（`to` 省略時は `device`）。例：[東名の装置](https://www.openstreetmap.org/node/1059024880)はカメラの向きが 220.2° だが、[取締区間](https://www.openstreetmap.org/relation/21812011)と[一方通行の道路](https://www.openstreetmap.org/way/22735937)が示す進行方向は約 41°。[岐阜の装置](https://www.openstreetmap.org/node/14143665170)は[一方向](https://www.openstreetmap.org/relation/21320290)と[逆方向](https://www.openstreetmap.org/relation/21320291)の両方を収録。
- 132 点：装置ノードを途中に含む道路（`w`）が一つで、[`oneway`](https://wiki.openstreetmap.org/wiki/Key:oneway) が明示される場合に前後の隣接ノードから算出。単に近い道路には割り当てない。
- 残る 57 点は方位の絞り込みなし。たとえば[青梅街道の点](https://www.openstreetmap.org/node/2468464665)は `direction=-73` だけで対象車線を断定できない。どちらからでも前方判定は行う。並走路・立体交差・急カーブでは誤通知や見落としがあり得る。

[STREET](../../rocknix/drive_mode_ui.py) で測位中、GNSS 速度 10 km/h 以上・進行方向ありの場合、[本体内で](../../rocknix/dm_cameras.py)前方 ±30° の最近点を判定する。車両方位が確認できた点はその方位 ±45° に限る。直線距離 2000 m 以内で始まり、始まりの音は 1 回の接近に 1 回。15 m 以内の隣接装置で最近点が入れ替わっても繰り返さない。通知に通信・有料 API・走行位置の送信は不要。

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
