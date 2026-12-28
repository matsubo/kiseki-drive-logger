# キセキアプリ：国内サーキットの収録根拠

[端末同梱データ](../../rocknix/courses.json)には、北海道から九州まで **14 施設・17 レイアウト**を収録。公道の神宮外苑はここにはなく、[峠・観光道路のデータ](../../rocknix/passes.json)に形だけがある。端末だけで使える参考線で、主催者・施設の承認、走行許可、公式計時やサーバー上の認定を意味しない。走行前に当日の使用コース、向き、規則を確認すること。

## 何を計っているか

- S/F は**推定位置**。施設の図で「どの線か」を決め、その位置を空中写真で測った点（もてぎは施設の公表座標）で、測量点やトランスポンダーループの実測値ではない。写真の測り方の誤差は 2〜3 m。スタートとフィニッシュが別なら周回計測用のフィニッシュ側を参照した。下の「計測線の位置」のとおり、4 レイアウトはまだ確かめられていない。
- 区間は S/F から測った地図上の周長の 1/3 と 2/3 で自動分割。S/F を動かすと区間の境目も同じだけ動く。公式セクターとは異なる。ウェット、改修、ショートコース、二輪シケイン、逆走枠にはそのまま適用しない。
- 表の「公表」は施設・競技団体の数値。「端末」は地図の折れ線に沿う平面距離（m）。走行ライン、測り方、高低差、地図の精度・更新時期で差が出る。公表値に合うよう線を伸縮していない。特に筑波は差が大きいので、実走ログとの照合を推奨する。

## コース別の照合先

施設名から施設のコース図・諸元へ、右・左のリンクから日本自動車連盟（JAF）の掲載図と方向・距離へ移動できる。リンクのない向きは施設図の進行矢印やコーナー順から読み取った。方位は推定 S/F を通るときの進行方向。確認日：2026-12-18。

| ID・施設 / レイアウト | 回り | 公表 m | 端末 m | S/F の目印と経路の選択 |
|---|---|---:|---:|---|
| `tokachi` [十勝 GP](http://tokachi.msf.ne.jp/course-grand.php) | [右](https://motorsports.jaf.or.jp/course/circuit/tokachi) | 5,091.45 | 5,082.2 | [共通図](http://tokachi.msf.ne.jp/file/course.pdf)の START｜FINISH、管制塔の正面を東へ。西側の区間を含む。 |
| `tokachi-clubman` [十勝 クラブマン](http://tokachi.msf.ne.jp/course-clubman.php) | [右](https://motorsports.jaf.or.jp/course/circuit/tokachi) | 3,405.87 | 3,397.9 | GP と同じ線。共通図のクラブマン専用接続部で戻る。ジュニアコースとは逆向きに接続路を使う。 |
| `sugo` [スポーツランド SUGO](https://sportsland-sugo.co.jp/course/c-racing) | [右](https://motorsports.jaf.or.jp/course/circuit/sugo) | 3,586.570 | 3,577.4 | [管制塔前](https://www.sportsland-sugo.co.jp/assets/docs/course/c-racing/2026_racing-course_layout.pdf)から東南東へ。四輪用、最終シケインなし。 |
| `ebisu-east` [エビス 東](https://www.ebisu-circuit.com/c-images/higashi.pdf) | [右](https://motorsports.jaf.or.jp/course/circuit/ebisu) | 2,061 | 2,027.1 | 東コース管制塔前を西北西へ。距離は図面と JAF の値。 |
| `motegi` [もてぎ フル](https://www.mr-motegi.jp/course_m/) | [右](https://motorsports.jaf.or.jp/course/circuit/motegi) | 4,801.379 | 4,799.1 | [Start & Finish](https://mr-motegi.jp/course_m/pdf/racing_course.pdf)に対応する西側管制塔前を北北西へ。東西分割なし。 |
| `nikko` [日光](https://www.nikko-circuit.jp/base114.html) | 右 | 1,027 | 1,018.5 | 12 → 1 番の内側の直線を南西へ。250 m のバックストレートではない。掲載図の旧全長でなく、2018 年改修後の記載を採用。図に計測線の明記なし。 |
| `tsukuba-tc2000` [筑波 TC2000](https://www.tsukuba-circuit.jp/guide/img/course-spec_2000_01.pdf) | [右](https://motorsports.jaf.or.jp/course/circuit/tsukuba) | 2,045 | 2,113.6 | [メインスタンド・管制塔前](https://www.tsukuba-circuit.jp/guide/guidemap.html)を北北東へ。四輪 80R を通り二輪 MC は通らない。公表値より約 3.4% 長い。 |
| `tsukuba-tc1000` [筑波 TC1000](https://www.tsukuba-circuit.jp/guide/img/course-spec_1000.pdf) | 右 | 約 1,000 | 1,025.7 | [専用管制塔の START](https://www.tsukuba-circuit.jp/guide/img/guidemap1000.jpg)を南南西へ。四輪インフィールド経由。直線のシケインは使わない。[全長は概数](https://www.tsukuba-circuit.jp/guide/guidemap.html#sec02)。 |
| `sodegaura` [袖ヶ浦フォレスト](https://www.sodegaura-forest-raceway.com/course/index.html) | [右](https://motorsports.jaf.or.jp/course/circuit/sodegaura) | 2,436 | 2,414.7 | 管制塔の手前端を北東へ。距離は JAF の概数より施設値を優先。計測線は[計画平面図](https://www.sodegaura-forest-raceway.com/course/a01-model.pdf)のコントロールライン。 |
| `fuji` [富士スピードウェイ](https://www.fsw.tv/guide/facility/racing.html) | [右](https://motorsports.jaf.or.jp/course/circuit/fuji) | 4,563 | 4,541.9 | コントロールセンター前を北東へ（2022 年の大会規則のパドック図）。[講習資料 p.2](https://www.fsw.tv/driving/file/licence_text.pdf#page=2)の図はもう少し先に線を描いている。4,526 m 仕様でない。 |
| `spa-nishiura` [スパ西浦](https://itoracing.co.jp/snmp/img/course_map1.pdf) | [右](https://motorsports.jaf.or.jp/course/circuit/nishiura) | 1,561 | 1,551.1 | 図の F、管制塔前を南西へ。正回りは立体交差後の第 1 コーナーが左。 |
| `suzuka` [鈴鹿 フル](https://www.suzukacircuit.jp/course_s/) | [右](https://motorsports.jaf.or.jp/course/circuit/suzuka) | 5,807 | 5,795.0 | [四輪図](https://www.suzukacircuit.jp/course_s/pdf/suzuka_courseguide.pdf)の経路。計測線は[規則書の図](https://www.suzukacircuit.jp/funandrun2_s/pdf/funandrun2-regulation.pdf)のコントロールライン（ピットビルの始まり、管制塔側）を南東へ。スタートラインはその約 300 m 先。デグナー後と 130R 前は立体交差。二輪専用シケインは除外。 |
| `suzuka-south` [鈴鹿 国際南](https://www.suzukacircuit.jp/moto-challenge/pdf/guide.pdf) | 左 | 1,264.58 | 1,261.1 | 講習テキストの南コース図の S.L／G.L を南西へ。図の観戦地点 A → B（1・2 コーナー）→ C（3・4 コーナー）の順。 |
| `central` [セントラル](https://central-circuit.com/コース紹介/) | [右](https://motorsports.jaf.or.jp/course/circuit/central) | 2,804 | 2,788.9 | 立体交差を過ぎた管制塔側の直線を南南西へ。並走する戻りの直線ではない。 |
| `okayama` [岡山国際](https://www.okayama-international-circuit.jp/guide/course.html) | [右](https://motorsports.jaf.or.jp/course/circuit/okayama) | 3,703 | 3,684.3 | [CONTROL LINE](https://www.okayama-international-circuit.jp/guide/pdf/course.pdf)の位置を参照し、メインスタンド前を北へ。二輪用シケインなし。 |
| `asan` [阿讃](https://www.nmt.ne.jp/~asan/interest.htm) | [左](https://motorsports.jaf.or.jp/course/circuit/asan) | 1,004.817 | 1,000.7 | **裏の直線を南へ（誤り）。** [施設図](https://www.nmt.ne.jp/~asan/course01.gif)の管制塔・0 番ポストは反対側のピット側の直線にある。 |
| `autopolis` [オートポリス](https://autopolis.jp/ap/facility/course-map/main-course/) | [右](https://motorsports.jaf.or.jp/course/circuit/autopolis) | 4,674.003 | 4,621.5 | [場内図](https://autopolis.jp/ap/wp-content/uploads/2024/12/2024-12-map.pdf)の FINISH LINE 側、管制塔前を南東へ。START LINE とは別。 |

## 計測線の位置

2026-12-23 に、施設の図と空中写真で 17 レイアウトの S/F を確かめ、11 の位置を直した。道の形・向き・周長は変えていない（動いた道は最大 1 cm）。「手前」「先」は走行方向。

| レイアウト | 直した距離 |
|---|---|
| 鈴鹿 フル | 手前へ 203.4 m |
| 鈴鹿 南 | 手前へ 58.9 m |
| 袖ヶ浦 | 先へ 20.0 m |
| 富士 | 先へ 15.0 m |
| もてぎ | 手前へ 9.8 m |
| 岡山 | 先へ 6.6 m |
| 筑波 TC2000・筑波 TC1000・オートポリス | 手前へ 5.0 m・4.9 m・4.7 m |
| 十勝 GP・クラブマン | 先へ 3.3 m |
| SUGO・エビス 東 | 直していない（差は約 1 m） |
| 日光・スパ西浦・セントラル | 直していない。施設の図から計測線を決められない |
| 阿讃 | 直していない。今の S/F は裏の直線にあり、管制塔前の白線（計測線かどうかは未確認）の約 290 m 先 |

直す前に記録したラップ（`.laps.csv`）と VBO の計測線は、前の位置のまま残る。区間タイムは境目が違うので、鈴鹿 フル・鈴鹿 南・袖ヶ浦・富士では前後の走行を比べない。

## 地図データと再確認方法

経緯度データ：**© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)**。加工したコースデータベースは [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) に従って提供する。施設図は経路と計測線の特定・照合だけに用い、座標をトレースしていない（もてぎの計測線だけは、施設が[公表する座標](https://www.mr-motegi.jp/mcom/pdf/measurement_point.pdf)）。配布時には地図の帰属表示とライセンスを保持する。

計測線の位置：[地理院タイル](https://maps.gsi.go.jp/development/ichiran.html)「全国最新写真（シームレス）」（国土地理院）をもとに KISEKI 作成。直した 11 のうち、もてぎを除く 10 レイアウト。このタイルは一覧の「基本測量成果以外で出典の記載のみで利用可能なもの」にあり、[国土地理院コンテンツ利用規約](https://www.gsi.go.jp/kikakuchousei/kikakuchousei40182.html)（公共データ利用規約 1.0。CC BY 4.0 と互換）に従い、出典と加工したことを示して使う。各コースの `start_source` に同じ表示を入れている。OpenStreetMap 本体への登録には別の決まりがあるので、この座標は登録に使わない。

- [Overpass API](https://overpass-api.de/api/interpreter) の `highway=raceway` を地域ごとに `out geom` で取得。OSM 基準時刻は 2026-12-18 14:51:51 UTC（セントラル・阿讃は同日 14:56:51 UTC）。各 `source` に採用した way ID を通過順に記載。例：[富士の way 148622740](https://www.openstreetmap.org/way/148622740)。当時の線を再取得するには `[out:json][date:"2026-12-18T14:51:51Z"];way(id:148622740);out geom;` の ID と時刻を差し替える。
- 共通ノードで閉路を作り、ピット・場内道路・別レイアウトの分岐を除外。逆向きの地図線は公式の通過順を優先した（阿讃、鈴鹿南、十勝クラブマンの接続路）。立体交差の鈴鹿フル・スパ西浦・セントラルでは、平面上の交点で別の区間につなぎ替えない。
- `points` は緯度、経度の順。元の折れ線上に推定 S/F と長い直線の分割点を線形補間し、小数 7 桁に丸めた。先頭が S/F で、終点から先頭への一辺も含む。S/F から 1 m 以内の点は省く。先頭点は重複させない。端末と同じく緯度差に 110,540、経度差に 111,320 × cos(平均緯度) を掛けて各辺の長さを合計する。
- 17 閉路について、日本国内の座標範囲、点の重複とゼロ長辺、閉じ辺を含む各辺（55.1 m 未満）、進行方向、折り返しの有無、平面交差数（上記 3 件のみ各 1 回）、公表長との差（4% 未満）を照合。これは地図の整合性確認であり、現地での GNSS 精度や計時の保証ではない。
