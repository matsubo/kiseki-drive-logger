# 峠・観光道路のオフライン位置データ

[passes.json](../../rocknix/passes.json) の36区間（7県と東京都）。2026年12月19日（日本時間）に公表資料を確認。**現地の標識・規制、警察・道路管理者の最新情報を優先**する。冬期閉鎖中の道も収録しており、掲載は現在の通行可・安全を意味しない。標識のない地点での停車・転回を勧めるものでもない。

`kind: touge`、`public_road: true`。矢印は位置データの並びを示す。神宮外苑のほかは開いた線で、端点同士を結ばない。神宮外苑は一周の線で、最後の点が最初の点と同じ。案内経路、周回計測、計時線、区間タイム、対戦用コースではない。一般道と、一般に供用される有料道路を含む。`restriction` は注意点の要約であり、未表示でも規制がないとは限らない。

## 地名と作品の関係

- [群馬県の観光特集](https://gunma-kanko.jp/features/380) が榛名山（秋名山）・赤城山・妙義山・碓氷峠を、[群馬県公式観光ガイド](https://www.visit-gunma.jp/en/spots/lake-haruna/) が榛名湖（秋名湖）を紹介している。
- [栃木県のロケ地紹介](https://www.tochigi-iju.jp/about/location) にいろは坂・もみじライン・塩那スカイライン・八方ヶ原。[ファンによる地域一覧](https://initiald.fan/ja/regions) は筑波山などの地名を調べる手掛かりに限った。
- 『頭文字D』ゆかりの地域と周辺の観光道路を選んだ。道路の取り方は現地の地形・交差点に基づく独自の区切り。漫画の端点やゲーム内の線形の再現、権利者・自治体の公認ではない。裏榛名、天神峠、松の沢峠などは周辺道路も楽しめるように加えた。「箱根レーダー」は固有の公道区間を特定できず、周辺の道路をそれぞれ実名で収録した。ゲームの画像・地図・ファイルは使用していない。

## 通行制限のある山間部

**栃木県の令和8～9年冬期規制予定**（日本時間）。日付は積雪・災害等で変わる。[大田原土木事務所の通年・冬期・雨量規制](https://www.pref.tochigi.lg.jp/h57/system/desaki/desaki/tusukoukisei/zyuutai7.html) と [県の一覧・位置図（PDF、表⑤・⑨、C・D）](https://www.pref.tochigi.lg.jp/h05/documents/toukiheisa2026-2027.pdf) を参照。

- **塩那道路（塩原側）**：表示「冬期閉鎖・日中限定」。塩原運動公園先ゲート～土平園地ゲートの7.0 kmは **2026-11-27 11:00～2027-04-09 11:00** 冬期閉鎖。他の時期も18時～翌8時は通行止め、大型車は終日通行止め。収録線は中塩原からの取付部も含むため約8.47 km。[土平園地](https://nasushiobara-kanko.jp/spots/11768) 付近の [OSMノード1481301464](https://www.openstreetmap.org/node/1481301464) で終わり、[ゲート1481301649](https://www.openstreetmap.org/node/1481301649) の約70 m手前。**土平園地～深山園地の通年通行止め36.5 kmは収録していない。** [県の図（青が冬期・赤が通年）](https://www.pref.tochigi.lg.jp/h57/system/desaki/desaki/tusukoukisei/documents/tsuukoudomeichizu_touki_nakashiobaraitamuronasu_shiobara.pdf)
- **八方ヶ原**：表示「一部冬期閉鎖」。県道56号の学校平（山の駅たかはら前）～塩の湯（甘湯林道分岐付近）の11.8 kmは **2026-12-01 11:00～2027-03-26 11:00** 冬期閉鎖。泉～塩原の収録線全体の長さや通年規制とは別。[県の区間図](https://www.pref.tochigi.lg.jp/h57/system/desaki/desaki/tusukoukisei/documents/tsuukoudomeichizu_touki_shiobarayaita.pdf)
- 群馬県は[冬期閉鎖の一覧](https://www.pref.gunma.jp/page/11074.html)と[道路規制情報](https://www.kendobousai-gunma.jp/kisei/RegulationList.htm)を参照。茨城県は[二輪・原付の禁止区間](https://www.pref.ibaraki.jp/kenkei/a02_traffic/road_guidance/traffic_ban.html)に特に注意。正丸峠は柵の前後をつないでいない。林道や私道を使った迂回路は含めない。

## 区間別の根拠

距離は端末と同じ平面近似で求めた線の長さ（標高差を含まない）。道路全線の公称延長ではない。資料は道路名・接続・規制の確認用で、緯度経度の出典は全件 OpenStreetMap。

| ID | 収録区間（概算） | 範囲・注意事項 | 根拠・確認先 |
|---|---|---|---|
| `hakone-main` | 箱根ターンパイク：箱根小田原本線、小田原側→大観山側（12.89 km） | 既存の主要区間。自動車専用・有料。時間・車種・催事規制を確認。 | [本線](https://www.openstreetmap.org/way/924123337)・[運営者の営業時間・料金](https://www.htpl.co.jp/?cat=16889&p=we-page-entry&pageno=3&spot=64313&type=spot) |
| `izu-link` | 箱根伊豆連絡線：県道75号側→湯河原峠手前（1.56 km） | 既存の神奈川県内の区間。自動車専用・有料。伊豆スカイラインではない。 | [連絡線](https://www.openstreetmap.org/way/131330547)・[運営者の営業時間・料金](https://www.htpl.co.jp/?cat=16889&p=we-page-entry&pageno=3&spot=64313&type=spot) |
| `haruna` | 榛名山：伊香保→榛名湖側（10.25 km） | 県道33号渋川松井田線。湖東の周遊道分岐まで。高崎側の天神峠とは別。 | [群馬県](https://www.pref.gunma.jp/page/1223.html)・[群馬バスの停留所](https://gunbus.co.jp/routebus/pdf/ikahoharunakosen.pdf) |
| `haruna-lake` | 榛名湖：沼ノ原側→北岸→西岸（3.90 km） | ロープウェイ付近、ゆうすげ付近を通る湖周道路の一部。南岸を結ぶ一周線ではない。行事で規制されることがある。 | [県立榛名公園](https://www.pref.gunma.jp/page/1223.html)・[交通規制図の例](https://harunako-marathon.jp/2026/wp-content/uploads/2026/07/traffic-regulation.png) |
| `ura-haruna` | 裏榛名：厚田→榛名湖西岸（13.22 km） | 県道28号高崎東吾妻線の東吾妻側。湖西の周遊道分岐まで。 | [群馬県中之条土木事務所](https://www.pref.gunma.jp/page/19283.html)・[厚田](https://www.openstreetmap.org/node/921123545) |
| `tenjin` | 天神峠：南榛名山線分岐→榛名湖（4.78 km） | 県道33号のみ。林道に入らない。八本松～天神峠の雨量規制対象区間と一部重なる。 | [高崎土木事務所](https://www.pref.gunma.jp/page/18814.html)・[天神峠](https://www.openstreetmap.org/node/922076357) |
| `matsunosawa` | 松の沢峠：箕郷側→県道33号交点（7.70 km） | 県道28号の南側。松之沢～榛名湖町に雨量規制。 | [高崎土木事務所](https://www.pref.gunma.jp/page/18814.html)・[峠](https://www.openstreetmap.org/node/1831797278) |
| `akagi` | 赤城山：畜産試験場→大沼西岸（16.68 km） | 県道4号前橋赤城線の表側。季節規制の異なる大胡赤城線・沼田赤城線とは別。 | [前橋市](https://www.city.maebashi.gunma.jp/soshiki/seisaku/kohobrand/gyomu/4/3692.html)・[群馬県](https://www.pref.gunma.jp/page/610085.html)・[規制](https://www.pref.gunma.jp/page/18110.html) |
| `myogi` | 妙義山：妙義神社側→下仁田側（14.51 km） | 県道196号上小坂四ツ家妙義線（妙義紅葉ライン）。下仁田の県道51号交点まで。 | [富岡市観光資料](https://www.tomioka-silk.jp/files/topics/691_ext_01_0.pdf)・[群馬県](https://www.pref.gunma.jp/uploaded/attachment/20246.pdf) |
| `usui` | 碓氷峠：横川→軽井沢・矢ケ崎（16.64 km） | 国道18号旧道。碓氷バイパスではない。坂本愛宕山～県境の12.5 kmに雨量規制。 | [安中土木事務所](https://www.pref.gunma.jp/page/18841.html)・[長野県](https://www.pref.nagano.lg.jp/sakuken/jimusho/doroichiran.html) |
| `iroha-first` | 第一いろは坂：二荒橋前→馬返（6.58 km） | 国道120号。下り専用区間。両端の接続道路を含む。馬返で第二に折り返す線ではない。 | [日光市観光協会](https://www.nikko-kankou.org/spot/9)・[馬返の直進指定](https://www.openstreetmap.org/relation/5588682) |
| `iroha-second` | 第二いろは坂：馬返→二荒橋前（9.40 km） | 国道120号の上り。明智平～立木観音方面への交差部も上り一方通行。第一の点列を逆転したものではない。 | [栃木県](https://www.pref.tochigi.lg.jp/h03/town/douro/jyouhou/r1irohazakaippoutuukou.html) |
| `happogahara` | 八方ヶ原：矢板・泉→塩原（27.49 km） | 県道56号塩原矢板線。学校平～塩の湯の冬期閉鎖は上記。 | [矢板土木事務所](https://www.pref.tochigi.lg.jp/h56/tsuukoukisei.html)・[位置図](https://www.pref.tochigi.lg.jp/h57/system/desaki/desaki/tusukoukisei/documents/tsuukoudomeichizu_touki_shiobarayaita.pdf) |
| `momiji-line` | 日塩もみじライン：龍王峡側→塩原側（27.38 km） | 県道19号の山間部。市観光案内では約28 km。龍王峡ラインとは別。2020年12月11日無料化。 | [日光市観光協会](https://www.nikko-kankou.org/spot/1111)・[栃木県道路公社](https://www.totidoko.or.jp/wp/wp-content/uploads/2021/08/nitienmuryouka.pdf) |
| `enna` | 塩那道路：中塩原八幡下→土平園地（8.47 km） | 県道266号中塩原板室那須線の塩原側のみ。冬期・夜間・車種制限は上記。 | [大田原土木事務所](https://www.pref.tochigi.lg.jp/h57/system/desaki/desaki/tusukoukisei/zyuutai7.html)・[園地](https://nasushiobara-kanko.jp/spots/11768) |
| `tsukuba-fruit` | 筑波山フルーツライン：二本松→朝日峠→辻（8.09 km） | 県道199号の取付部に市道などを含む。全体が県道199号ではない。朝日トンネルを通らない。峠～辻など二輪車・原付が終日通行禁止の区間あり。 | [茨城県警](https://www.pref.ibaraki.jp/kenkei/a02_traffic/road_guidance/traffic_ban.html)・[規制図](https://www.pref.ibaraki.jp/kenkei/a02_traffic/road_guidance/documents/tukubasanhigasi.pdf) |
| `omote-tsukuba` | 表筑波スカイライン：朝日峠→風返し峠（9.81 km） | 県道236号筑波公園永井線、不動橋経由。二輪車・原付は終日通行禁止。 | [茨城県警](https://www.pref.ibaraki.jp/kenkei/a02_traffic/road_guidance/traffic_ban.html)・[つくば市](https://www.city.tsukuba.lg.jp/tourism/tsukubasan/13717.html) |
| `shomaru` | 正丸峠旧道・上名栗側：県道53号分岐→正丸峠（1.45 km） | 旧国道299号の舗装路。峠で終了し、規制柵のある坂元側との通り抜けを前提にしない。 | [旧道](https://www.openstreetmap.org/way/547562505)・[峠](https://www.openstreetmap.org/node/291761275)・[飯能市の道路情報](https://www.city.hanno.lg.jp/kurashi_seikatsukankyo/doro_suiro_kukakuseiri/dorotsuko_seibijoho/index.html) |
| `shomaru-east` | 正丸峠旧道・坂元側：国道299号分岐→規制柵手前（4.19 km） | 旧道の東側だけ。柵の開閉・通過可否は未確認。峠に達しない。末端は駐停車・転回地点の指定ではない。 | [旧道](https://www.openstreetmap.org/way/1037490948)・[柵1](https://www.openstreetmap.org/node/291761204)・[柵2](https://www.openstreetmap.org/node/2802943010)・[飯能市](https://www.city.hanno.lg.jp/kurashi_seikatsukankyo/doro_suiro_kukakuseiri/dorotsuko_seibijoho/index.html) |
| `sadamine` | 定峰峠：県道11号、白石車庫付近→栃谷（13.79 km） | 熊谷小川秩父線。県が全面通行止めを示す林道定峰線・定峰支線とは別の道。 | [峠](https://www.openstreetmap.org/node/1446512485)・[県道](https://www.pref.saitama.lg.jp/b1007/chisei-kanri-doro.html)・[林道規制](https://www.pref.saitama.lg.jp/b0904/tukoseigen/index.html) |
| `maze` | 間瀬峠：県道287号、長瀞・国道140号→児玉総合支所南入口（12.35 km） | 長瀞児玉線のみ。野上下郷～河内に自動二輪・原付が終日通行禁止の区間あり。林道は含めない。 | [峠](https://www.openstreetmap.org/node/1368631264)・[県道](https://www.pref.saitama.lg.jp/b1007/chisei-kanri-doro.html)・[警察提供の規制情報](https://www.jmpsa.or.jp/society/roadinfo/area-119-127-4418.html) |
| `tsuchisaka` | 土坂峠：県道71号、秩父・塚越→神流・生利大橋（12.52 km） | 県境の土坂隧道を通る。群馬側に雨量規制。通行止めの林道西秩父線・矢久峠方面には入らない。 | [隧道](https://www.openstreetmap.org/way/216231380)・[群馬県の区間14](https://www.pref.gunma.jp/page/18922.html)・[埼玉県](https://www.pref.saitama.lg.jp/b0904/tukoseigen/index.html) |
| `shiraishi` | 白石峠：県道172号、西平→白石峠分岐（10.10 km） | ときがわ町の大野東松山線。峠の県道終端まで。林道で定峰峠や堂平山へは延長しない。 | [県道終端](https://www.openstreetmap.org/node/1407060837)・[ときがわ町](https://www.town.tokigawa.lg.jp/info/786)・[周辺林道](https://www.pref.saitama.lg.jp/b0923/tuukoudome.html) |
| `matsugo` | 松郷峠：県道273号、西平→松郷峠入口（5.97 km） | 西平小川線で峠を越え、県道11号との交差点まで。 | [峠](https://www.openstreetmap.org/node/1407075363)・[埼玉県・東松山県土整備事務所資料](https://www.pref.saitama.lg.jp/documents/4147/06higashimatsuyama~ver3~.pdf) |
| `yamabushi` | 山伏峠：県道53号、名郷付近→正丸トンネル交差点（9.04 km） | 青梅秩父線のみ。旧国道299号の正丸峠方面と分け、トンネルに入る前の交差点で終了。 | [峠](https://www.openstreetmap.org/node/291759118)・[交差点](https://www.openstreetmap.org/node/291760116)・[埼玉県](https://www.pref.saitama.lg.jp/b1007/chisei-kanri-doro.html) |
| `yabitsu` | ヤビツ峠：県道70号、名古木→ヤビツ峠（11.71 km） | 秦野側のみ。清川村の塩水橋方面は対象外。秦野市が清川側の工事規制を予告。 | [峠](https://www.openstreetmap.org/node/5467281219)・[秦野市の区間案内](https://www.city.hadano.kanagawa.jp/kanko/spot-shisetsu/2/1045.html)・[規制](https://www.city.hadano.kanagawa.jp/soshiki/9/1063/1/1739.html) |
| `nagao` | 長尾峠：県道736・401号、仙石原の国道138号分岐→深沢東（10.72 km） | 御殿場箱根線、長尾隧道経由。狭路・雨量規制に注意。乙女トンネルとは別。 | [県境付近](https://www.openstreetmap.org/node/390300161)・[神奈川県の区間13](https://www.pref.kanagawa.jp/docs/b4w/cnt/f52/p200000.html)・[静岡県](https://douro.pref.shizuoka.jp/) |
| `nanamagari` | 箱根七曲り・旧東海道：県道732号、三枚橋→畑宿入口（10.82 km） | 湯本元箱根線の車道で、石畳の歩道ではない。畑宿の一部で4～11月の土日祝8～15時に550cc未満の自動二輪車を規制。 | [三枚橋](https://www.openstreetmap.org/node/257060821)・[神奈川県の区間9](https://www.pref.kanagawa.jp/docs/b4w/cnt/f52/p200000.html)・[警察提供の規制情報](https://www.jmpsa.or.jp/society/roadinfo/area-119-129-4441.html) |
| `tsubaki` | 椿ライン：県道75号、湯河原側→大観山（11.12 km） | 湯河原箱根仙石原線の一部。大観山のターンパイク接続部まで。雨量規制あり。 | [県道](https://www.openstreetmap.org/way/327079316)・[湯河原町](https://www.town.yugawara.kanagawa.jp/site/bousaipotaru/1907.html)・[神奈川県の区間5](https://www.pref.kanagawa.jp/docs/b4w/cnt/f52/p200000.html) |
| `ashinoko-skyline` | 芦ノ湖スカイライン本線：箱根峠→湖尻峠（9.01 km） | 自動車専用・有料。通常7～19時、時間外は本線閉鎖。125cc以下も不可。 | [本線](https://www.openstreetmap.org/way/327550662)・[運営者](https://www.ashinoko-skyline.co.jp/about/route/)・[道路状況](https://www.ashinoko-skyline.co.jp/) |
| `hakone-skyline` | 箱根スカイライン：湖尻峠→長尾峠出入口（4.96 km） | 静岡県側の自動車専用有料道路。芦ノ湖スカイラインと別料金。貸切・気象等による規制あり。 | [道路](https://www.openstreetmap.org/way/56759882)・[静岡県道路公社](https://siz-road.or.jp/road/hakone)・[通行規制](https://siz-road.or.jp/regulate) |
| `kojiri` | 芦ノ湖スカイライン湖尻線：湖尻峠→湖尻水門側（1.74 km） | 特別区間の車道。自動車専用・有料、時間外は本線と扱いが異なる。水門側の県道接続まで。 | [道路](https://www.openstreetmap.org/way/750640011)・[運営者の通行案内](https://www.ashinoko-skyline.co.jp/about/route/) |
| `otome` | 乙女峠：国道138号、仙石原→深沢東（7.71 km） | 現道の乙女トンネル経由。旧峠の歩道・登山道は含まない。雨量規制あり。 | [分岐](https://www.openstreetmap.org/node/257064804)・[神奈川県の区間4](https://www.pref.kanagawa.jp/docs/b4w/cnt/f52/p200000.html)・[静岡県](https://douro.pref.shizuoka.jp/) |
| `ashinoko-east` | 芦ノ湖東岸：県道75号、大芝→仙石原（14.13 km） | 湯河原箱根仙石原線の北側区間。湖西側の有料道路とは別。大芝～湖尻三叉路で雨量規制あり。 | [大芝](https://www.openstreetmap.org/node/358051165)・[神奈川県の区間6](https://www.pref.kanagawa.jp/docs/b4w/cnt/f52/p200000.html) |
| `hakone-route-1` | 箱根国道1号：三枚橋→宮の下→大芝（15.66 km） | 国道1号の一般道。箱根新道や旧東海道ではない。塔之沢～大芝に雨量規制。 | [宮の下](https://www.openstreetmap.org/node/293710005)・[神奈川県の区間1](https://www.pref.kanagawa.jp/docs/b4w/cnt/f52/p200000.html) |
| `jingu-gaien` | 神宮外苑：四谷角筈線の一周（1.38 km） | 峠ではない公道。時計回りの一方通行。日曜・祝日は車両通行不可。0.9.1 まではサーキットのコースにあり、ラップを計っていた。今は形と現在地だけ。 | [道路](https://www.openstreetmap.org/way/23648217) |

## 地図データと再利用

© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)。地図の派生データベース `passes.json` は [Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/) で再利用できる。再配布時も出典、ライセンス表示、同ライセンスでのデータ提供を維持する。自治体・観光協会等の画像や地図を転記したものではない。

- **元データの時刻（UTC）**：既存の `hakone-main` と `izu-link` は 2026-12-13 21:20:59。`haruna`～`omote-tsukuba` は Overpass API（overpass-api.de）2026-12-18 15:52:50・15:53:51。`shomaru`～`hakone-route-1` と通行制限の照合は Overpass Asia（ovp.dresel.systems）2026-12-17 21:20:51。地図の取得日時であり、現地の調査日ではない。
- **神宮外苑**：2026-12-15 に抽出した線をそのまま使い、最初の点を最後にも置いて閉じた。隣接点間は約3.0～100.0 m。
- **再照合**：各項目の `ways` は収録順に並べた OSM way ID。例：[塩那の末端を含む way 415281651](https://www.openstreetmap.org/way/415281651)。先頭・末尾は way の途中で切る場合があり、way 全体に延長しない。`points` は緯度・経度（WGS84、度数法）。OSM の現行版が変わった場合は `source` の取得日と点列を基準に履歴を照合する。
- **選定**：道路名・路線番号と実在の分岐を基に対象の車道を抽出。元の隣接ノードを一方通行に従ってつなぎ、分断部を直線で補わない。OSM の進入制限、物理的な柵、右左折等の制限を確認した。馬返の両方向を一続きにするなど、異なる項目間の接続は想定しない。OSM に未登録の規制や臨時閉鎖は反映できない。
- **軽量化と点間隔**：追加33区間は端点を固定して局所平面上で許容差0.8 mの形状簡略化を行い、長い直線は線上で等分した。元の線からの延長変化は各区間0.24%未満。既存2区間は全ての元頂点を維持し、長い直線だけを分割。これは位置情報の測量精度を示す数値ではない。
- **整合性**：神宮外苑を除く35区間・574 way・15,911点、端末の概算合計366.33 km。線ごとに重複点・自己交差なし、隣接点間は約1.98～64.98 m。両端を結ぶ仮想区間は含まない。
