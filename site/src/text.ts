// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// The words of the pages, in both languages; those of the home page and the long pages are in front.ts, start.ts, guide.ts and design.ts. What holds tags is put
// in as HTML.
import { amazon } from './gear';
import { repository } from './open';
import { published, targets, version } from './release';

const { device, os } = targets[0];
const appMB = published && (published.app.size / 1e6).toFixed(1);

/** A screen of the app (src/assets/screens): its picture, title, words, and what the picture shows. */
type Shot = [picture: string, title: string, words: string, alt: string];
/** `line`: all that the page above says of it. The shots stand in the order of the page. */
export type Group = { id: string; name: string; line: string; text: string; shots: Shot[] };

const ja = {
  skip: '本文へ',
  navLabel: 'サイトの中',
  nav: { features: '機能', start: '始める', help: '困った時' },
  more: { changes: '変更履歴', design: 'しくみ', sources: 'ソース' },
  crumbs: 'いまいる所',
  notYet: '準備中',
  updated: '更新日',
  begin: '始める',
  what: {
    title: '機能',
    of: `${device}（${os}）で動く無料のアプリ、KISEKI Drive Logger の機能です。`,
    safety: ['運転中は操作しないでください。', '操作は、停車中か、助手席の人が行ってください。道路の標識と交通ルールが、いつも先です。'],
    groups: <Group[]>[
      {
        id: 'drive', name: '走りながら見る', line: '計器、グラフ、オービス、温度の警告', text: '車の値は OBD から、速度と位置と G は GPS の機器から読みます。見たい計器に、ボタン 1 つで切り替わります。',
        shots: [
          ['dash', '速度と回転数', '速度、回転数、ギア、水温、電圧を 1 つの画面に出します。はじめに出るのは、この画面です。', '速度 45 km/h、回転数のバー、4 速、水温 88°C、電圧 14.1 V の画面'],
          ['boost', 'ブースト計', '過給圧を針と数字で出します。吸気圧、吸気温、スロットルも並びます。', '丸いブースト計が +0.29 bar を指し、右に吸気圧、大気圧、吸気温、スロットルが並ぶ画面'],
          ['shift', 'シフト灯', '決めた回転数になると赤くなり、変速の時を知らせます。次のギアでの回転数も出ます。サーキットのラップタイマーとギアの画面では、左右の縁が赤くなります。', '回転数のバーと数字が赤くなり、1 速から 2 速へ上げると 3398 rpm になると示す画面'],
          ['gear', 'ギア', '回転数と車速から、今のギアを計算して出します。', '4 速を大きく示し、右に変速比、誤差、車速、回転数が並ぶ画面'],
          ['g', '前後・左右の G', '加速、ブレーキ、曲がる力を点の動きで見られます。機器の傾きは、停車のたびに自分で直します。', '丸い目盛りの上を G の点が動き、右に左右、前後、合計の G が並ぶ画面'],
          ['peak', '最大値', 'A を押すと、これまでの最大値を 10 秒だけ見られます。黄色い枠が目印です。X で消して、測り直せます。', '黄色い枠で囲まれたブースト計が、最大値の +0.35 bar を示す画面'],
          ['graph', '6 つのグラフ', '水温や電圧の変わり方を、6 つ同時に線で見られます。長さは 30 秒から 15 分まで。線を見れば、ゆっくり上がる水温にも気づけます。', 'グラフの画面。左の列に水温、吸気温、ブースト、右の列に回転数、車速、電圧の線'],
          ['camera', 'オービスの通知', '登録した場所の 2 km 手前から、音と画面の点滅で距離を知らせます。音も点滅も、設定で切れます。全国 375 か所だけで、すべてではありません。通知がなくても、オービスがないとは限りません。', '速度の画面の下に、オービスまで 419 m、制限 60 km/h と出ている'],
          ['graph-heat', '温度の警告', '水温や油温が、決めた温度を超えると赤い帯と音で知らせます。音は、設定で切れます。油温は、車が出す時だけ使えます。', 'サーキットのグラフ。水温の線が黄色い警告の線を超え、下に水温 104°C の警告が出ている'],
          ['touge', '峠の地図', '神宮外苑も入れて 36 区間の形と、今いる所の目安を見られます。電波は要りません。公道なので、タイムは出しません。', '峠の区間の一覧と、選んだ道の形の上に今の位置を示す画面'],
        ],
      },
      {
        id: 'circuit', name: 'サーキットで計る', line: '自動で始まるラップ、区間、ゴースト、0-100 km/h', text: 'クローズドコースのための画面です。タイムは自分の記録用で、公式のものではありません。',
        shots: [
          ['lap', 'ラップタイマー', '計測線を通ると、自分で計り始めます。今の周と、一番速い周との差が、走りながら分かります。線を通った後の 5 秒は、終えた周のタイムを大きく出します。その日のベストは次の記録にも残り、X、コースの変更、アプリの終了、日付が変わった後の記録の開始・終了で消えます。区間は 3 つです。公道のラップタイムは出しません。', 'ラップタイマーの画面。計測中の 5 周目、一番速い周との差、前の周と一番速い周、コースの形、3 つの区間のタイム'],
          ['course', 'コース選び', '国内のサーキットのコースを収録しています。無いコースは、KISEKI Web で自分の走行から作って、本体に渡せます。', 'サーキットの一覧と、選んだコースの形、スタートライン、区間の境目'],
          ['ghost', 'ゴースト', 'KISEKI Web で選んだ周と、同じ地点での差を見られます。閉鎖したコースだけで使えます。実際のコースでは、まだ確かめていません。', '基準の周より 1.88 秒先に通過したと示し、コースの上に自分と基準の位置を並べた画面'],
          ['run-laps', '周ごとの記録', '走り終えた後に、すべての周と区間のタイムを見直せます。区間ごとの最速は紫です。最速の区間を足した「理論」のタイムも出ます。', 'サーキットの走行の詳細。距離と時間の下に、周ごとのタイムと 3 つの区間'],
          ['drag', '発進とブレーキ', '停車から動き出すと、自分で計り始めます。0-100 km/h や 400 m のタイムと、100 km/h から止まるまでの距離が出ます。', '発進加速とブレーキの結果。0-60、0-100、400 m などのタイムと、その日の一番良い値'],
        ],
      },
      {
        id: 'record', name: '記録して、振り返る', line: '2 つのボタンで記録。日・週・月・年で振り返る', text: '走行は本体の SD カードに、CSV と VBO の形式で残ります。アカウントもネットワークも要りません。',
        shots: [
          ['started', '記録の開始', 'L2 と R2 を一緒に 1 秒押すと始まります。右上の印で、記録、電池、カードの様子がいつでも分かります。', '「記録を開始しました」と大きく出た画面'],
          ['hold', '一時停止と終了', '記録中に 1 秒押して離すと一時停止、3 秒押し続けると終了です。押している間、どちらになるかが下に出ます。終えると、走った距離と時間が出ます。', '画面の下のバーに「離すと一時停止」「押し続けると終了」と出ている'],
          ['paused', '休憩の間', '一時停止の間は、位置も車の値も書きません。再開すると、同じ走行の続きになります。', '「一時停止しました」と大きく出た紫の画面'],
          ['forgotten', '押し忘れの知らせ', '記録せずに走り出すと、音と大きな文字で知らせます。要らない時は、その走行の間だけ止められます。', '「記録していません」と大きく出た赤い画面'],
          ['resumed', '電源が切れても', 'そこまでの記録は残ります。失うのは最後の約 5 秒だけです。3 時間以内に起動すれば、自分で続きを記録します。', '「記録を続けています」と大きく出た画面'],
          ['statistics', '統計', '日、週、月、年ごとに、距離と時間をまとめます。記録中の走行も入ります。', '1 か月の統計。距離 275.7 km、移動時間、走行数、走った日の数'],
          ['history', '走行履歴', '走行を日時の順に並べます。距離と時間、サーキットなら一番速いラップ、KISEKI Web に送ったかどうかが分かります。', '走行の一覧。日時、距離と時間か一番速いラップ、Web に送ったかどうか'],
          ['run', '1 つの走行', '距離、記録した時間、動いていた時間、最高水温が分かります。油温は、車が出す時だけ残ります。', '走行の詳細。距離 34.45 km、記録時間、移動時間、速度を記録できた割合、最高水温'],
          ['goal', '次の目標', '「速度をもれなく記録する」「最高水温を確かめる」などを決めて、次の走行と比べられます。', '次回の目標の画面。速度記録率 90% 以上の目標と、前回と今回の値'],
        ],
      },
      {
        id: 'send', name: '送りたい時だけ送る', line: '地図で見たい時だけ。送る中身は自分で決める', text: '送らなくても、本体だけで使えます。地図やパソコンで見たい時に、KISEKI Web に送れます。はじめは何も送りません。',
        shots: [
          ['web-send', '送る内容を選ぶ', '要約だけ、または詳細。位置と日時は、別々に許します。初めに選ばれているのは、自動送信と同じ内容です。自動送信がオフなら、前に手動で送った内容、一度も送っていなければ要約だけです。だれに見えるかは KISEKI Web で決め、送る前に本体でも確かめられます。', '送信する範囲を選ぶ画面。詳細を選び、緯度・経度は許可、GPS 日時は除外になっている'],
          ['web-link', 'スマホでつなぐ', 'QR コードを読み取って、スマホで許可します。本体で文字を打つことはありません。', 'QR コードと、見本の連携コードが出ている画面'],
          ['web-auto', '自動で送る', '走行を終えて 10 分後、サーキットの走行は停車中なら 1 分後に、選んだ形で送ります。サーキットも 10 分後にできます。元の記録ファイルも保存できます。いつでも止められます。', '自動送信の形式の一覧。オフ、要約のみ、詳細、位置と日時を入れるかどうか'],
        ],
      },
      {
        id: 'settings', name: '設定と確かめ', line: '機器の登録から警告の温度まで、本体だけで', text: 'すべて本体のボタンだけでできます。変えた設定は、自動で保存されます。',
        shots: [
          ['menu', 'メニュー', 'SELECT で開きます。左で走り方か行き先を選び、右で計器を選びます。', '左にストリート、サーキット、峠、ドラッグ、走行履歴、衛星状態、設定、右にサーキットの計器が並ぶメニュー'],
          ['guide', '操作ガイド', 'どのボタンで何ができるかを、本体で見られます。', 'ボタンと動作の一覧'],
          ['settings-devices', '機器の登録', 'GPS と OBD の機器を探して、一度だけ登録します。次からは自動でつながります。', '登録した OBD と GPS の機器の状態と、G のゼロ点'],
          ['satellites', '衛星の受信', 'ラップを計れる精度かどうかを、走る前に確かめられます。', '衛星 17 個、水平精度 0.4 m、ラップ計測は良好と示す画面'],
          ['car-data', '車のデータ', '車が OBD で出す値を、一覧で見られます。読むだけで、車の設定は変えません。車台番号は読みません。', '車速、回転数、エンジン負荷、点火時期などの今の値の一覧'],
          ['settings-vehicle', '車と表示', '単位、警告の温度と音、オービスの音と点滅、タイヤ、シフト灯の回転数を変えられます。', 'タイヤ、シフト灯、レッドラインなどの設定と、変速比の表'],
          ['settings-recording', '記録のしかた', '記録するカードと、1 秒に何回記録するかを選べます。1 時間の大きさも出ます。', '記録先と、ストリート、サーキット、峠、ドラッグごとの記録の頻度'],
          ['graph-pick', 'グラフの項目', '車が出す値から、線で見たいものを選べます。', 'グラフに出す項目の一覧。エンジン負荷、燃料補正、空気量などと、今の値'],
        ],
      },
    ],
  },
  install: {
    zip: `kiseki.zip（${appMB} MB）を受け取る`,
    version: `版 ${version}、`,
    notYet: 'まだ配っていません。最初の版を出すと、ここから受け取れます。',
    runtime: 'kiseki-runtime.squashfs を受け取る',
    about: 'Python と pygame-ce。中にライセンスのコピーがあります。<a href="/sources/">LGPL の部品のソース</a>。',
  },
  history: { title: '変更履歴' },
  web: {
    title: 'KISEKI Web とは別のもの',
    text: 'このアプリだけで、記録も、計測も、振り返りもできます。走行を地図で見たい時や、パソコンやスマホで見たい時は、<a href="https://kiseki.teraren.com/">KISEKI Web</a> に送れます。送るかどうかは自分で選びます。はじめは何も送りません。',
    apart: 'KISEKI Web が止まっていても、アプリの起動と更新はできます。',
    facts: [
      ['記録ファイル', '位置と日時も入れて自動で送る時は、元の記録ファイルも Web に保存できます。見られるのは本人だけです。スマホの回線では、自分で許すまで送りません。'],
      ['受け取るもの', '自分で作ったコースと、ゴーストの周です。どちらも、Web で自分が渡すと決めた時だけ届きます。'],
      ['本体をなくした時', 'Web の「連携の一覧」で「本体をなくした」を選ぶと、連携が終わります。本体の走行記録も消すように頼めます。本体が次にインターネットにつながった時に消えます。'],
    ],
  },
  help: {
    title: '困った時',
    answer: `KISEKI Drive Logger は、${targets[0].device} と ${targets[0].os} で動く無料のアプリです。GPS の RaceBox Micro が要ります。OBD2 のアダプターとネットワークは、なくても使えます。`,
    asked: 'よくある質問',
    questions: [
      ['どのゲーム機で動きますか？', `${targets[0].device} だけです。OS は ${targets[0].os} ${targets[0].os_from} 以降です。RG40XX V や RG35XX など、ほかの機種では起動しません。<a href="/start/#compatibility">動くものの表</a>にまとめています。`],
      ['無料ですか？', 'はい。アプリは無料で、アカウントも広告もありません。ゲーム機と GPS の機器は、自分で用意します。'],
      ['OBD がなくても使えますか？', 'はい。RaceBox Micro だけで、速度、G、ラップタイマー、0-100 km/h、記録、統計が使えます。回転数、水温、ブースト計などには、OBDLink MX+ が要ります。'],
      ['ネットワークがなくても使えますか？', 'はい。計器も、ラップ計測も、記録も、電波のない所で動きます。使うのは、初めての起動の時、アプリとデータを更新する時、KISEKI Web に送る時だけです。初めての部品は、<a href="/install/#offline">手でコピーする</a>こともできます。'],
      ['RaceBox Mini や Mini S で使えますか？', 'いいえ。今の版がつながるのは、RaceBox Micro だけです。'],
      ['Knulli や muOS で動きますか？', 'いいえ。今は ROCKNIX だけです。Knulli は準備中ですが、時期は決まっていません。'],
      ['スイフトスポーツ（ZC33S）でない車でも使えますか？', 'GPS を使う機能は、車に関係なく使えるはずです。OBD2 の値は、車が標準の形で出すものだけが出ます。ギアの表示は ZC33S の変速比で計算するので、ほかの車では合いません。試した車は ZC33S だけです。'],
      ['ROCKNIX に手で入れるには？', 'ZIP を展開し、<code>KISEKI.sh</code> と <code>kiseki</code> フォルダーを <code>roms/ports</code> に入れて、PORTS から起動します。Wi-Fi、microSD、SSH での手順は、<a href="/install/">入れ方のページ</a>にあります。'],
      ['スマホのアプリと何が違いますか？', '専用のゲーム機で動くので、走っている間にスマホを使いません。操作は、押した感触のあるボタンです。記録は microSD カードに CSV と VBO で残り、アカウントは要りません。その代わり、スマホの GPS では動かず、RaceBox Micro が要ります。動画は撮れません。'],
      ['公道のタイムは計れますか？', 'いいえ。ラップの計測は、クローズドコースのためのものです。公道では、地図の上の今いる所だけを出します。'],
    ],
    facts: [
      { id: 'report', title: '不具合を知らせる', text: [
        '<a href="https://teraren.com/contact/">お問い合わせフォーム</a>から、種別「メディア事業・自社サービスについて」を選んで、「KISEKI Drive Logger」と版の番号を書いてください。',
        '走った場所や車のナンバーは書かないでください。',
      ] },
      { id: 'start', title: '起動しない', text: [
        '「入れられませんでした」と出た時、または前は動いていたのに起動しなくなった時は、同じ ZIP をもう一度コピーして、PORTS から起動してください。',
        '壊れたところだけを直します。設定と走行の記録は、そのままです。',
        'くわしくは<a href="/install/#trouble">うまくいかない時</a>の表へ。',
      ] },
      { id: 'terms', title: '使う条件', text: [
        '© 2026 @suisupokun。ライセンスは <a href="https://www.gnu.org/licenses/gpl-3.0.html">GPL-3.0-or-later</a> です。だれでも無料で使えます。変えることも、配ることもできます。配る時は、同じライセンスで、ソースも渡してください。',
        '改造版を配る時は、変えたことを書き、KISEKI や @suisupokun とは別の名前にしてください（くわしくは ZIP の <code>kiseki/licenses/NOTICE.txt</code>）。',
        `ライセンスの文と、ほかの人が作った部分の条件は、ZIP の <code>kiseki/licenses</code> にあります。${repository ? `コードは <a href="${repository}">GitHub</a> にあります。` : '公開のリポジトリは準備中です。'}`,
        '無保証です。法律で認められる範囲で、故障、記録の消失、計測の誤りについて責任を負いません。計測は公式のタイムではありません。',
      ] },
      { id: 'credits', title: '使っているもの', text: [
        'Python（PSF）、pygame-ce（LGPL 2.1）、bleak と dbus-fast（MIT）、Barlow（SIL OFL 1.1）、Material Design Icons（Apache 2.0）。',
        'OBD の計算式は <a href="https://github.com/OBDb/SAEJ1979">OBDb</a>（CC BY-SA 4.0）。',
        'オービスの位置とコースの形は © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>（ODbL 1.0）。',
        'オービス 196 か所の位置は、<a href="https://www.npa.go.jp/publications/statistics/koutsuu/opendata/index_opendata.html">交通事故統計情報のオープンデータ</a>（警察庁）と<a href="https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N13-2024.html">国土数値情報（道路データ）</a>（国土交通省）を加工して作成（CC BY 4.0）。うち約 20 か所（多くは兵庫県の一般道）は、運転者が自分のページ（警察取締り情報局、gogo.gs、みんカラ）の地図に付けた印を、道路の線の上へ移しました。位置の誤差は、道に沿って 60〜500 m の見込みです。一部の制限速度は、<a href="https://www.jartic.or.jp/service/opendata/">交通規制情報</a>（公益財団法人日本道路交通情報センター）を加工して作成。',
        '計測線の位置は、<a href="https://maps.gsi.go.jp/development/ichiran.html">地理院タイル</a>「全国最新写真（シームレス）」（国土地理院）をもとに作成。',
      ] },
    ],
    ask: {
      title: '解決しない時は',
      text: (url: string) => [
        `<a href="${url}/issues">GitHub の Issues</a> で聞いてください。日本語で書けます。GitHub のアカウントがなければ、<a href="#report">お問い合わせフォーム</a>から送れます。`,
        '<b>書いてほしいこと</b>：アプリの版（設定 → 情報）、本体と OS の版、何をしたか、何が起きたか、どうなるはずだったか。関係がありそうなら、GPS と OBD の機器、車、画像やログも。',
        '<b>書かないもの</b>：位置、実際の走行の記録、車のナンバー、車や機器の番号、鍵。Issues は、だれでも読めます。画像に写っていないかも見てください。',
        `安全に関わる問題は、Issues に書かず、<a href="${url}/blob/main/SECURITY.md">SECURITY.md</a>（英語）のとおり、非公開で知らせてください。`,
      ],
    },
  },
  footer: [
    `KISEKI Drive Logger ${version}　<span class="whole">© <a href="https://x.com/suisupokun">@suisupokun</a></span>`,
    'このサイトのアプリの画面は、すべて本物です。数字、走行、コースは、見本のために作ったものです。',
    'このサイトは Cookie も解析も使いません。配布サイトは、Cloudflare を通して、作者のサーバーから配っています。ページやファイルを受け取ると、通常の接続記録（IP アドレス、日時、開いたページ、ブラウザの種類、リンク元）が両方に残ることがあります。サーバーの記録は、古いものから消えます。本体の番号、版、走行は送りません。' + (amazon.on ? '商品の画像は、Amazon のサーバーから届きます。その時、あなたの訪問（IP アドレス、日時、ブラウザの種類）が Amazon に伝わります。Amazon へのリンクを開くと、このサイトの作者のリンクから来たことが、Amazon に伝わります。その先の Cookie などは、Amazon の決まりによります。' : ''),
    'RaceBox、OBDLink、スイフトスポーツなどの名前は、それぞれの会社の商標です。各社とは関係ありません。',
  ],
  sources: {
    title: 'LGPL の部品のソース',
    text: `版 ${version} を動かす部品（<code>kiseki-runtime.squashfs</code>）に入っている pygame-ce、fluidsynth、mpg123、libsndfile は、LGPL 2.1 の自由なソフトウェアです。そのソースと、作り方です。ライセンスの文は、部品の中の <code>licenses</code> にあります。`,
    font: 'このサイトの見出しの文字は M PLUS 1（© The M+ FONTS Project Authors、<a href="/fonts/MPLUS1-OFL.txt">SIL OFL 1.1</a>）です。',
    back: '入れ方のページへ',
  },
};

const en: typeof ja = {
  skip: 'Skip to the text',
  navLabel: 'Site',
  nav: { features: 'Features', start: 'Get started', help: 'Help' },
  more: { changes: 'Changes', design: 'How it works', sources: 'Source' },
  crumbs: 'You are here',
  notYet: 'Not out yet',
  updated: 'Last changed',
  begin: 'Get started',
  what: {
    title: 'Features',
    of: `KISEKI Drive Logger is a free app for the ${device} with ${os}. Its screens are in Japanese only.`,
    safety: ['Do not operate it while driving. ', 'Use it while parked, or leave it to your passenger. Signs and traffic rules always come first.'],
    groups: <Group[]>[
      {
        id: 'drive', name: 'See while you drive', line: 'Gauges, graphs, camera and heat warnings', text: 'The car gives its readings over OBD; speed, position and G come from the GPS receiver. One button takes you from one instrument to the next.',
        shots: [
          ['dash', 'Speed and engine speed', 'Road speed, engine speed, gear, coolant and voltage on one screen. It is the first one you see.', '45 km/h, a bar for the engine speed, fourth gear, coolant at 88°C and 14.1 V'],
          ['boost', 'Boost gauge', 'Boost pressure on a dial and as a number, beside manifold pressure, intake air and throttle.', 'A round boost gauge at +0.29 bar, with manifold and air pressure, intake temperature and throttle beside it'],
          ['shift', 'Shift light', 'Turns red at the engine speed you set, and tells the engine speed in the next gear. On the lap timer and the gear screen for circuits, both edges turn red.', 'The engine speed in red at 6062 rpm in first gear, with 3398 rpm shown for second'],
          ['gear', 'Gear', 'Works out the gear you are in from engine speed and road speed.', 'A large 4 for fourth gear, with the gear ratio, its error, road speed and engine speed'],
          ['g', 'G-forces', 'A moving dot shows speeding up, braking and cornering. At every stop it corrects for the tilt of the receiver.', 'A dot on a round scale, with sideways, lengthwise and total G beside it'],
          ['peak', 'Highest values', 'Press A to see the highest values so far for ten seconds; a yellow frame tells them from the live ones. X clears them.', 'The boost gauge in a yellow frame, at its highest value of +0.35 bar'],
          ['graph', 'Six graphs', 'See how six readings change, all at once, over 30 seconds to 15 minutes. The line shows a slowly rising coolant temperature that a number would hide.', 'The graphs: coolant, intake air and boost on the left; engine speed, road speed and voltage on the right'],
          ['camera', 'Speed cameras', 'From 2 km before a listed place, a sound and a flashing screen tell how far it is. You can turn off either. The list has only 375 places in Japan, not all of them: no warning does not mean no camera.', 'The speed, and below it a band: speed camera in 419 m, limit 60 km/h'],
          ['graph-heat', 'Heat warning', 'A red band and a sound tell you when coolant or oil passes the temperature you set. You can turn off the sound. Oil works only if the car reports it.', 'Graphs on a circuit: the coolant line has crossed the yellow warning line, and a red band says 104°C'],
          ['touge', 'Pass maps', 'The shape of 36 roads in Japan, mountain passes and Jingu Gaien in Tokyo, and about where you are, without a network. These are public roads, so no times are shown.', 'A list of mountain roads, and the shape of the chosen one with a dot for the car'],
        ],
      },
      {
        id: 'circuit', name: 'Time yourself on a circuit', line: 'Laps that start by themselves, sectors, ghost, 0-100 km/h', text: 'These screens are for closed courses. The times are for your own notes; they are not official.',
        shots: [
          ['lap', 'Lap timer', 'Starts by itself when you cross the timing line. As you drive you see this lap and how far you are ahead of or behind your best, with three sectors. For five seconds after the line, the lap just done is shown large. The best lap of the day stays for the next recording; X, another course, closing the app, or starting or ending a recording on a new day clears it. It gives no lap times for public roads.', 'The lap timer in lap 5: the time so far, the difference to the best lap, the last and best laps, the course and three sector times'],
          ['course', 'Choose a course', 'Circuits in Japan are built in. If yours is missing, make it from your own drive on KISEKI Web and hand it to the handheld.', 'A list of circuits, and the chosen one with its start line and sector marks'],
          ['ghost', 'Ghost', 'Compares you, place by place, with a lap chosen on KISEKI Web. Only for closed courses; it has not been tried on a real one yet.', 'The difference to the reference lap, -1.88 seconds, and both cars on the map of the course'],
          ['run-laps', 'Every lap afterwards', 'After the session you can go through the time of each lap and sector. The fastest time of each sector is violet, and together they make the theoretical best.', 'Details of a circuit session: distance and duration, then a table of laps with three sectors'],
          ['drag', 'Launch and braking', 'Starts by itself when you move off. It gives times such as 0-100 km/h and 400 m, and the distance to stop from 100 km/h.', 'Results of a launch: 0-60, 0-100, 400 m and braking, each beside the best of the day'],
        ],
      },
      {
        id: 'record', name: 'Record and look back', line: 'Two buttons record. Look back by day, week, month, year', text: 'Drives stay on the SD card of the handheld, as CSV and VBO files. You need no account and no network.',
        shots: [
          ['started', 'Start recording', 'Hold L2 and R2 together for a second. Marks at the top right always show the recording, the battery and the card.', 'A large green message: recording has started'],
          ['hold', 'Pause and end', 'While recording, one second and letting go pauses; three seconds end it. A bar shows which it will be. At the end you see how far and how long you went.', 'A bar at the bottom of the screen: let go to pause, keep holding to end'],
          ['paused', 'Taking a break', 'During a pause no position and no reading is written. When you go on, it is still the same drive.', 'A large violet message: recording is paused'],
          ['forgotten', 'If you forget', 'Drive off without recording, and a sound and large words tell you. You can silence that for the drive.', 'A large red message: not recording'],
          ['resumed', 'If the power goes', 'What was recorded is kept, except about the last five seconds. Start again within three hours and it goes on recording by itself.', 'A large green message: the recording goes on'],
          ['statistics', 'Statistics', 'Distance and time by day, week, month and year, with the drive you are recording now included.', 'Statistics of a month: 275.7 km, driving time, number of drives and of days with one'],
          ['history', 'Your drives', 'All drives by date, with distance and time or, on a circuit, the best lap, and whether you have sent them to KISEKI Web.', 'A list of drives: date and time, distance and duration or best lap, and whether it was sent'],
          ['run', 'One drive', 'Distance, time recorded, time in motion and the highest coolant temperature. Oil is there only if the car reports it.', 'Details of a drive: 34.45 km, its duration, driving time, how much of it has a speed, highest coolant temperature'],
          ['goal', 'A goal for next time', 'Choose one, such as “record the speed without gaps” or “check the highest coolant temperature”, and compare it with your next drive.', 'The goal of recording the speed for at least 90% of a drive, with the last value and this one'],
        ],
      },
      {
        id: 'send', name: 'Send, only if you want to', line: 'Only to see it on a map. You decide what goes', text: 'The handheld is enough on its own. To see drives on a map or a computer, you can send them to KISEKI Web. At first nothing is sent.',
        shots: [
          ['web-send', 'Choose what to send', 'A summary or the details; position and date are allowed one by one. It starts with the same contents as your automatic sending or, if that is off, with what you last sent by hand; the very first time, with the summary only. Who can see a drive is set on KISEKI Web, and the handheld shows it before you send.', 'The choice of what to send: details, with the position allowed and the date left out'],
          ['web-link', 'Link it with a phone', 'Scan the QR code and allow the link on your phone. There is nothing to type on the handheld.', 'A QR code and a made-up link code'],
          ['web-auto', 'Send by itself', 'Sends each drive in the form you chose, ten minutes after its end; circuit runs after one minute while you are parked. You can set those to ten minutes too. It can save the original files too. You can turn it off at any time.', 'The forms of automatic sending: off, summary only, details, and with position and date'],
        ],
      },
      {
        id: 'settings', name: 'Set up and check', line: 'From pairing to warning levels, all on the handheld', text: 'Everything works with the buttons of the handheld. Changes are saved by themselves.',
        shots: [
          ['menu', 'Menu', 'SELECT opens it. Choose the kind of driving or a place on the left, and an instrument on the right.', 'The menu: street, circuit, mountain pass, drag, drives, satellites and settings on the left; the circuit instruments on the right'],
          ['guide', 'Button guide', 'What each button does, on the handheld itself.', 'A list of buttons and what they do'],
          ['settings-devices', 'Connect devices', 'Find the GPS receiver and the OBD adapter once. After that they connect by themselves.', 'The OBD adapter and the GPS receiver, both receiving, and the zero point of the G sensor'],
          ['satellites', 'Satellites', 'Check before you drive whether the position is good enough to time laps.', '17 satellites, 0.4 m accuracy, and a green mark: good for lap timing'],
          ['car-data', 'Data of the car', 'A list of what the car reports over OBD. The app only reads: it changes nothing in the car, and does not read its identification number (VIN).', 'A list of readings: road speed, engine speed, engine load, ignition timing and more'],
          ['settings-vehicle', 'Car and display', 'Set the units, warning temperatures and their sound, camera sound and flashing, tyres and the shift light.', 'Settings for tyres, shift light and red line, with a table of gear ratios'],
          ['settings-recording', 'How it records', 'Choose the card, and how many times a second to record. It tells you how much an hour takes.', 'The card, and the recording rate for street, circuit, mountain pass and drag'],
          ['graph-pick', 'What the graphs show', 'Choose any reading that your car reports.', 'A list of readings for a graph: engine load, fuel trim, air flow and more, each with its value now'],
        ],
      },
    ],
  },
  install: {
    zip: `Download kiseki.zip (${appMB} MB)`,
    version: `Version ${version}, `,
    notYet: 'It cannot be downloaded yet. The first version will be here.',
    runtime: 'Download kiseki-runtime.squashfs',
    about: 'Python and pygame-ce, with their licences inside. <a href="/en/sources/">Source of the LGPL parts</a>.',
  },
  history: { title: 'Changes' },
  web: {
    title: 'KISEKI Web is something else',
    text: 'The app records, times and looks back on its own. To see your drives on a map, on a computer or a phone, you can send them to <a href="https://kiseki.teraren.com/">KISEKI Web</a>. That is your choice; at first nothing is sent.',
    apart: 'The app starts and updates even when KISEKI Web is down.',
    facts: [
      ['Original files', 'If it sends by itself with position and date, KISEKI Web can keep the original files of a drive too. Only you can see them. They do not go over a phone’s connection unless you allow it.'],
      ['What comes back', 'Your own courses and the lap for the ghost. Each comes only after you decide on KISEKI Web to hand it over.'],
      ['If you lose the handheld', 'Mark it as lost on KISEKI Web, and the link ends. You can ask for its drives to be deleted too, which happens when it next reaches the internet.'],
    ],
  },
  help: {
    title: 'Help',
    answer: `KISEKI Drive Logger is a free app for the ${targets[0].device} with ${targets[0].os}. It needs a RaceBox Micro for GPS. An OBD2 adapter and a network are optional. The app is in Japanese only.`,
    asked: 'Questions',
    questions: [
      ['Which handheld does it run on?', `Only the ${targets[0].device}, with ${targets[0].os} ${targets[0].os_from} or later. It does not start on an RG40XX V, an RG35XX or any other. See <a href="/en/start/#compatibility">the tables of what works</a>.`],
      ['Is it free?', 'Yes. The app costs nothing and has no account and no advertisements. You supply the handheld and the GPS receiver.'],
      ['Does it work without OBD?', 'Yes. With a RaceBox Micro alone you get speed, G, the lap timer, 0-100 km/h, recording and statistics. Engine speed, coolant, the boost gauge and so on need an OBDLink MX+.'],
      ['Does it work without a network?', 'Yes. Gauges, lap timing and recording all work where there is no signal. It uses a network only at the first start, for updates of the app and its data, and to send drives to KISEKI Web. You can <a href="/en/install/#offline">copy what the first start needs</a> by hand.'],
      ['Does it work with a RaceBox Mini or Mini S?', 'No. This version connects only to a RaceBox Micro.'],
      ['Does it run on Knulli or muOS?', 'No. For now it is ROCKNIX only. Knulli is in the works, without a date.'],
      ['Does it work in cars other than the Swift Sport (ZC33S)?', 'What rests on GPS should work in any car. Over OBD2 you get what the car reports in the standard form. The gear is worked out from the ratios of the ZC33S and will be wrong in others. It has been tried in a ZC33S only.'],
      ['How do I install it on ROCKNIX by hand?', 'Unpack the ZIP, put <code>KISEKI.sh</code> and the folder <code>kiseki</code> into <code>roms/ports</code>, and start it from PORTS. <a href="/en/install/">The installation page</a> has every step for Wi-Fi, microSD card and SSH.'],
      ['How does it differ from a phone app?', 'It runs on a handheld of its own, so your phone is free while you drive, and it has real buttons. Recordings stay on the microSD card as CSV and VBO, without an account. In return it needs a RaceBox Micro, cannot use the GPS of a phone, and takes no video.'],
      ['Can it time public roads?', 'No. Lap timing is for closed courses. On public roads it only shows where you are on the map.'],
    ],
    facts: [
      { id: 'report', title: 'Report a problem', text: [
        'Use the <a href="https://teraren.com/contact/">contact form</a> (in Japanese; choose <span lang="ja">「メディア事業・自社サービスについて」</span>) and name “KISEKI Drive Logger” and the version.',
        'Please leave out where you drove and your number plate.',
      ] },
      { id: 'start', title: 'It does not start', text: [
        'If you see <span lang="ja">「入れられませんでした」</span> (could not be installed), or the app no longer starts, copy the same ZIP again and start it from PORTS.',
        'That mends only what is damaged; settings and drives stay.',
        'More in <a href="/en/install/#trouble">the table of problems</a>.',
      ] },
      { id: 'terms', title: 'Terms', text: [
        '© 2026 @suisupokun. The licence is the <a href="https://www.gnu.org/licenses/gpl-3.0.html">GPL-3.0-or-later</a>. Anyone may use the app free of charge, change it and pass it on. Whoever passes it on gives the source too, under the same licence.',
        'If you pass on a modified version, say that you changed it and give it a name other than KISEKI or @suisupokun (details in <code>kiseki/licenses/NOTICE.txt</code> in the ZIP).',
        `The licence, and the terms of the parts by others, are in <code>kiseki/licenses</code> in the ZIP. ${repository ? `The code is on <a href="${repository}">GitHub</a>.` : 'The public repository is being prepared.'}`,
        'It comes without any warranty: to the extent permitted by law, we are not liable for damage, lost recordings or wrong times. Its times are not official ones.',
      ] },
      { id: 'credits', title: 'Built with', text: [
        'Python (PSF), pygame-ce (LGPL 2.1), bleak and dbus-fast (MIT), Barlow (SIL OFL 1.1), Material Design Icons (Apache 2.0).',
        'OBD formulas from <a href="https://github.com/OBDb/SAEJ1979">OBDb</a> (CC BY-SA 4.0).',
        'Speed camera positions and course shapes © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> (ODbL 1.0).',
        'Positions of 196 speed cameras, made from the <a href="https://www.npa.go.jp/publications/statistics/koutsuu/opendata/index_opendata.html">accident open data</a> of the National Police Agency and the <a href="https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N13-2024.html">road data</a> of the Ministry of Land, Infrastructure, Transport and Tourism, both edited (CC BY 4.0). About 20 of them, most on ordinary roads in Hyogo, are pins that drivers set on the maps of their own pages (torishimari.sub.jp, gogo.gs, Minkara), moved onto the line of the road. The expected error is 60 to 500 m along the road. Some speed limits are made from the <a href="https://www.jartic.or.jp/service/opendata/">traffic regulation data</a> of the Japan Road Traffic Information Center, edited.',
        'Timing lines made from the <a href="https://maps.gsi.go.jp/development/ichiran.html">tiles</a> “Seamless photo” of the Geospatial Information Authority of Japan (GSI).',
      ] },
    ],
    ask: {
      title: 'If this did not help',
      text: (url) => [
        `Ask in the <a href="${url}/issues">issues on GitHub</a>, in English or Japanese. Without an account there, use the <a href="#report">contact form</a>.`,
        '<b>Tell</b>: the version of the app (<span lang="ja">設定 → 情報</span>), your handheld and the version of its OS, what you did, what happened and what you expected. If it may matter, also your GPS and OBD devices, your car, and a picture or log.',
        '<b>Leave out</b>: positions, recordings of real drives, number plates, vehicle or device numbers, and keys. Anybody can read the issues. Look at your pictures for them too.',
        `Do not write about a security problem in the issues. Report it privately, as <a href="${url}/blob/main/SECURITY.md">SECURITY.md</a> says.`,
      ],
    },
  },
  footer: [
    `KISEKI Drive Logger ${version}　<span class="whole">© <a href="https://x.com/suisupokun">@suisupokun</a></span>`,
    'The app screens on this site are real ones, with made-up numbers, drives and courses.',
    "This site uses no cookies and no analytics. It is served from the author's own server through Cloudflare. When you load a page or a file, both may keep ordinary connection records: your IP address, the time, the page, the kind of browser and the page you came from. The server's records are overwritten, the oldest first. The handheld sends no ID, no version and no drive.",
    'RaceBox, OBDLink, Swift Sport and other names are trademarks of their owners, with whom we are not affiliated.',
  ],
  sources: {
    title: 'Source of the LGPL parts',
    text: `pygame-ce, fluidsynth, mpg123 and libsndfile, in what version ${version} runs on (<code>kiseki-runtime.squashfs</code>), are free software under the LGPL 2.1. This is their source, and how they were built. The licence texts are in <code>licenses</code> inside that file.`,
    font: 'The headings of this site are set in M PLUS 1 (© The M+ FONTS Project Authors, <a href="/fonts/MPLUS1-OFL.txt">SIL OFL 1.1</a>).',
    back: 'To the installation page',
  },
};

export const text = { ja, en };
export type Lang = keyof typeof text;
export const home = { ja: '/', en: '/en/' };
/** Both languages of a page under src/pages/[...lang]. */
export const languages = () => [
  { params: { lang: undefined }, props: { lang: 'ja' as Lang } },
  { params: { lang: 'en' }, props: { lang: 'en' as Lang } },
];
