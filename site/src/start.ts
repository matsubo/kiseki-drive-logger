// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// The words of the page for somebody who owns nothing yet, in both languages. What is tried and what is refused stands in the app:
// targets.json (handheld, system), dm_live.py (names of the receivers it looks for), dm_vehicle.py (figures of the car).
import { keys, labels, type Section } from './blocks';
import { amazon, sold } from './gear';
import { targets } from './release';
import type { Lang } from './text';

const { device, os, os_from: from } = targets[0];
type Start = {
  title: string;
  /** What to buy and what to do, in one look, above all else. */
  short: { lead: string; buy: string; things: [name: string, words: string][]; also: string; how: string };
  /** With `short` a section is one of the numbered steps. */
  sections: (Section & { short?: string })[];
  own: { title: string; text: string; handheld: string; gps: string; obd: string; case: string; about: string; shop: string };
};

const jaState = { tried: '試した', expected: '動くはず（未確認）', planned: '準備中（今は動かない）', no: '動かない' };
const enState: typeof jaState = { tried: 'Tried', expected: 'Should work, not tried', planned: 'In the works, not yet', no: 'Does not work' };

const ja: Start = {
  title: '始める',
  short: {
    lead: '携帯ゲーム機に無料のアプリを入れて、車で使います。パソコンに慣れていなくても、手順のとおりに進めば始められます。',
    buy: '買うもの',
    things: [
      [`${device}`, 'アプリを動かす携帯ゲーム機'],
      ['RaceBox Micro', 'GPS の機器。電池は別に要ります'],
      ['microSD カード', '新しいものを 1 枚'],
    ],
    also: `エンジンの値も見たい時は、OBDLink MX+ を足します。アプリと、ゲーム機に入れる OS の ${os} は無料です。`,
    how: '手順は 6 つ',
  },
  sections: [
    {
      id: 'needs', title: '必要なもの',
      blocks: [
        {
          facts: [
            [`${device}`, 'アプリを動かす本体です。名前の最後が H の、横長の形を選んでください。RG40XX V や RG35XX は、中身が似ていても別の機種です。アプリは入りません。' + sold('handheld')],
            ['RaceBox Micro', '位置、速度、G を読みます。ラップも記録も、ここからです。電池もケースも付いていません。3.5〜16 V の電源を自分でつなぎます。RaceBox Mini と Mini S では動きません。'],
            ['microSD カード', `${os} とアプリを入れます。本体に付いてきたカードは使わず、別のカードを用意してください。いつでも元に戻せます。`],
            [`${os}`, `アプリを動かす無料の OS（ゲーム機の基本ソフト）です。版は ${from} 以降が要ります。買った時に入っている OS では動きません。自分で microSD に入れます。`],
            ['パソコンと Wi-Fi', '入れる時に使います。初めて起動した時に、アプリを動かす部品も Wi-Fi で受け取ります。つなげない時は、手でコピーできます。走る時は要りません。'],
          ],
        },
        'スマホ、アカウント、通信契約は要りません。KISEKI Web に送りたい時だけ、アカウントを作ります。',
      ],
    },
    {
      id: 'useful', title: 'あると良いもの',
      blocks: [
        {
          facts: [
            ['OBDLink MX+', '回転数、水温、ブースト、電圧などを車から読みます。なくても、GPS だけで記録とラップ計測ができます。OBDLink LX や ELM327 のアダプターでは動きません。' + sold('obd')],
            ['記録用の microSD カード', '走行の記録を、OS と別のカードに残せます。2 枚目の差し込み口（TF2）に入れます。ないなら、OS のカードに記録できます。'],
            ['車の USB 電源とケーブル', '長く走る時に充電します。本体の電池でも動きます。'],
            ['固定するもの', '走行中に動かないようにします。前の見通しとエアバッグのじゃまにならない所に付けてください。'],
          ],
        },
        {
          more: 'カードの大きさ', id: 'size',
          blocks: ['記録は小さいので、大きいカードは要りません。GPS と G は 1 時間に、1 秒 5 回で約 5 MB、25 回で約 26 MB です。車の値を足すと、約 8 MB と約 4 MB が加わります。空きが 100 MB を切ると、記録は止まります。'],
        },
      ],
    },
    {
      id: 'compatibility', title: '動くもの、動かないもの',
      blocks: [
        {
          groups: [
            ['○', '動く', [`${device}`, `${os} ${from}`, 'RaceBox Micro', 'OBDLink MX+', 'スイフトスポーツ（ZC33S、6 速 MT）']],
            ['△', 'たぶん動く', [`${from} より新しい ${os}`, 'OBD2 のある、ほかの車。ギアの表示は合いません', 'OBD2 のない車。GPS の機能だけ使えます']],
            ['×', '動かない', ['RG40XX V、RG35XX など、ほかのゲーム機', '買った時の OS、muOS、Knulli', 'RaceBox Mini、Mini S、スマホの GPS', 'OBDLink LX、ELM327']],
          ],
        },
        '「動く」は、作者が実際に使ったものだけです。RaceBox Micro と OBDLink MX+ は、前の版で使えています。0.9.0 での接続は確認中です。',
        {
          more: '理由と、くわしい表', id: 'reasons',
          blocks: [
            { heading: 'ゲーム機と OS' },
            {
              head: ['ゲーム機か OS', '状態', '説明'],
              rows: [
                [`${device}`, jaState.tried, '作者が車で使っている本体'],
                ['RG40XX V、RG35XX、RG34XX、RG CubeXX など', jaState.no, '起動の時に機種の名前を確かめ、ほかの機種では止まります'],
                [`${os} ${from}`, jaState.tried, '試した版'],
                [`${os} ${from} より新しい版`, jaState.expected, 'アプリは受け付けます'],
                [`${os} ${from} より古い版`, jaState.no, `先に ${os} を更新してください`],
                ['Knulli', jaState.planned, '時期は決まっていません'],
                ['muOS、はじめから入っている OS、ラズベリーパイ', jaState.no, 'インストールが止まります'],
              ],
            },
            { heading: 'GPS と OBD2 の機器' },
            {
              head: ['機器', '状態', '説明'],
              rows: [
                ['RaceBox Micro', jaState.tried, '前の版で使えています。0.9.0 での接続は確認中です'],
                ['RaceBox Mini、Mini S', jaState.no, 'アプリが探すのは「RaceBox Micro」という名前の機器だけです'],
                ['ほかの GPS、スマホの GPS', jaState.no, 'つなぐ機能がありません'],
                ['OBDLink MX+', jaState.tried, '前の版で使えています。0.9.0 での接続は確認中です'],
                ['OBDLink LX、ELM327 のアダプター', jaState.no, 'アプリが探すのは「OBDLink MX+」という名前の機器だけです'],
              ],
            },
            { heading: '車' },
            {
              head: ['車', '状態', '説明'],
              rows: [
                ['スズキ スイフトスポーツ（ZC33S、6 速 MT）', jaState.tried, '開発に使っている車'],
                ['OBD2 の差し込み口がある、ほかの車', jaState.expected, '回転数や水温などは、車が標準の値（SAE J1979）を出せば表示します。ギアの表示は ZC33S の変速比で計算するので、合いません'],
                ['OBD2 がない車', jaState.expected, 'GPS でできることは、車に関係なく使えます'],
              ],
            },
          ],
        },
        {
          more: 'どの機能に何が要るか', id: 'functions',
          blocks: [
            {
              facts: [
                ['RaceBox Micro だけ', '速度、G、ラップ、0-100 km/h、峠の地図、オービスの通知、記録、統計、送信'],
                ['＋ OBDLink MX+', '回転数、水温、吸気温、スロットル、電圧、ブースト（車が吸気圧を出す時）、そのグラフと温度の警告'],
                ['＋ ZC33S（6 速 MT）', 'ギアの表示、次のギアでの回転数'],
              ],
            },
          ],
        },
      ],
    },
    {
      id: 'before', title: '買う前に知ってほしいこと',
      blocks: [
        {
          list: [
            '一人で作っている、まだ荒削りなアプリです。作者の車では、実際に使えています。',
            `試した本体は ${device} だけ、試した車はスズキ スイフトスポーツ（ZC33S）だけです。`,
            'ゴースト（基準の周との比較）は、実際のコースではまだ確かめていません。',
            '無保証です。アプリのためだけに買うなら、動かないこともあると考えて決めてください。',
          ],
        },
      ],
    },
    {
      id: 'steps', title: `手順 1：${os} を microSD に入れる`, short: `${os} を microSD に入れる`,
      blocks: [
        'パソコンで行います。ここがいちばん手間のかかる所です。',
        {
          steps: [
            [`<a href="https://github.com/ROCKNIX/distribution/releases/latest">${os} の配布ページ</a>を開きます。`],
            ['名前に <code>H700</code> と <code>DDR4</code> が入った <code>.img.gz</code> を受け取ります。', `${device} のメモリーが <a href="https://rocknix.org/devices/anbernic/rg40xx-h">LPDDR4</a> だからです。`],
            ['新しい microSD に書き込みます。', '<a href="https://rocknix.org/play/install/">公式の手順</a>のとおりに進めます。Windows なら ROCKNIX Image Burner、ほかは Raspberry Pi Imager などが使えます。'],
            ['カードの <code>ROCKNIX</code> という場所を開き、<code>device_trees</code> の中の <code>sun50i-h700-anbernic-rg40xx-h.dtb</code> を、一番上にコピーします。', '忘れやすい所です。初めて起動する前に行います。'],
            ['コピーしたファイルの名前を <code>dtb.img</code> に変えます。', '<a href="https://rocknix.org/configure/h700-installation/">公式の説明</a>もあります。'],
            ['パソコンで「取り出し」をしてから、カードを抜きます。'],
            ['本体の電源を切り、カードを TF1 に差して、電源を入れます。', '自動で準備が進み、1 回再起動します。'],
          ],
        },
        { note: '本体に付いてきたカードは、書き換えずに取っておいてください。差し替えれば、元のゲーム機に戻ります。' },
      ],
    },
    {
      id: 'wifi', title: '手順 2：Wi-Fi につなぐ', short: 'Wi-Fi につなぐ',
      blocks: [
        {
          steps: [
            [`${os} の画面で ${keys('START')} を押し、${keys('NETWORK SETTINGS')} を開きます。`],
            [`${keys('ENABLE WI-FI')} をオンにします。`],
            [`${keys('WI-FI NETWORKS')} から、自分の Wi-Fi を選びます。`],
          ],
        },
      ],
    },
    {
      id: 'app', title: '手順 3：アプリを入れる', short: 'アプリを入れる',
      blocks: ['パソコンで ZIP を 1 つ受け取り、Wi-Fi で本体にコピーします。くわしい手順は、別のページにあります。', '<a class="button" href="/install/">入れ方を見る</a>'],
    },
    {
      id: 'pair', title: '手順 4：機器を登録する', short: 'GPS と OBD の機器を登録する',
      blocks: [
        '登録は 1 回だけです。次からは自動でつながります。',
        {
          steps: [
            ['RaceBox Micro に電源をつなぎます。'],
            ['スマホの RaceBox アプリを閉じます。', 'RaceBox Micro は、同時に 2 つの機器とはつながりません。'],
            ['OBDLink MX+ があれば、車の OBD2 の差し込み口に付けて、エンジンをかけます。'],
            [`KISEKI で ${keys('Y')} を押し、${keys('接続機器')} を開きます。`, '', 'settings-devices', '接続機器の設定。機器の検索・登録、OBDLink MX+、RaceBox Micro が並ぶ'],
            [`${keys('機器の検索・登録')} を選んで、${keys('A')} を押します。`, '約 9 秒で見つかります。'],
            [`RaceBox Micro を選んで、${keys('A')} を押します。`],
            ['OBDLink MX+ があれば、MX+ のボタンを短く押します。', '青いランプが速く点滅します。'],
            [`点滅している間に OBDLink MX+ を選んで、${keys('A')} を押します。`],
          ],
        },
      ],
    },
    {
      id: 'sky', title: '手順 5：衛星を確かめる', short: '衛星を確かめる',
      blocks: [
        {
          steps: [
            ['空がよく見える所に、RaceBox Micro を置きます。'],
            [`${keys('SELECT', '衛星状態')} を開きます。`, '「3D FIX」と出れば、位置が分かっています。', 'satellites', '衛星 17 個、3D FIX、ラップ計測は良好と示す画面'],
          ],
        },
      ],
    },
    {
      id: 'record', title: '手順 6：記録して、見返す', short: '記録して、見返す',
      blocks: [
        {
          steps: [
            [`車を止めたまま、${keys('L2')} と ${keys('R2')} を一緒に 1 秒押します。`, '右上の赤い丸が点滅すれば、記録中です。', 'started', '「記録を開始しました」と大きく出た画面'],
            ['走ります。', '運転中は操作しないでください。'],
            [`車を止めて、${keys('L2')} と ${keys('R2')} を 3 秒押します。`, 'これで記録が終わります。'],
            [`${keys('SELECT', '走行履歴')} で、今の走行を開きます。`, '', 'run', '走行の詳細。距離、時間、最高水温'],
          ],
        },
      ],
    },
    {
      id: 'words', title: 'ほかに知りたい時',
      blocks: [
        {
          more: 'ボタンと画面の言葉', id: 'labels',
          blocks: [
            {
              facts: [
                [keys('A'), '決定'], [keys('B'), '戻る'], [keys('X'), '消す、取り消す'], [keys('Y'), '設定を開く'], [keys('SELECT'), 'メニュー'], [keys('START'), 'アプリを終わる'],
                [`${keys('L1')} ${keys('R1')}`, '走り方を変える'], [`${keys('L2')} ${keys('R2')}`, '計器を変える'], [`${keys('L2')}＋${keys('R2')} を 1 秒`, '記録を始める、一時停止'], [`${keys('L2')}＋${keys('R2')} を 3 秒`, '記録を終える'],
                ['ストリート、サーキット、峠、ドラッグ', '4 つの走り方'], ['走行履歴、衛星状態、設定', '記録の一覧、GPS の受信、設定'],
                ['記録、接続機器、車両・表示、情報', '設定の中のグループ'], [keys('設定', '情報', 'アプリの更新'), '新しい版を入れる'],
              ],
            },
          ],
        },
        {
          more: 'アプリの配り方', id: 'distribution',
          blocks: [
            '今は、このサイトの ZIP から入れます。その後の更新は、アプリの画面からできます。',
            'PortMaster の一覧にはまだありません。載せてもらう予定ですが、時期は決まっておらず、申し込みもまだです。PortMaster のフォルダーに ZIP を置く方法は、今でも使えます。',
          ],
        },
      ],
    },
  ],
  own: {
    title: '作者が使っているもの', text: `下のリンクは、作った会社${amazon.on ? 'と Amazon ' : ''}のページです。`,
    handheld: '車で使っている本体です。横長で、画面は 4 インチ、640×480。名前が RG40XX H かを、買う前に確かめてください。RG40XX V や RG35XX では動きません。',
    gps: '1 秒に 25 回、位置と G を送ってくる、裸の基板です。流れる電気が少なすぎて、スマホ用のモバイルバッテリーは自動で切れました。作者は乾電池 3 本の箱を使っています。',
    obd: '車の OBD2 の差し込み口に付けて、エンジンの値を読みます。',
    case: '自作のケース。カメラ用の防水ケースと電池の箱から作りました。',
    about: '作者の記事', shop: '公式のページ',
  },
};

const en: Start = {
  title: 'Get started',
  short: {
    lead: 'You put a free app on a gaming handheld and use it in your car. You need not know much about computers: follow the steps one by one. The app is in Japanese only; <a href="#labels">a list of its words</a> helps.',
    buy: 'What to buy',
    things: [
      [`${device}`, 'The gaming handheld that the app runs on'],
      ['RaceBox Micro', 'The GPS receiver. It needs a battery of its own'],
      ['A microSD card', 'One, and a new one'],
    ],
    also: `To see readings of the engine too, add an OBDLink MX+. The app is free, and so is ${os}, the system that you put on the handheld.`,
    how: 'Six steps',
  },
  sections: [
    {
      id: 'needs', title: 'What you need',
      blocks: [
        {
          facts: [
            [`${device}`, 'The app runs on it. Take the wide one, with an H at the end of its name. An RG40XX V or RG35XX is a different model, even if much the same inside; the app refuses it.'],
            ['RaceBox Micro', 'Gives position, speed and G. Laps and recordings rest on it. It comes without a battery and without a mount. You supply 3.5 to 16 V. RaceBox Mini and Mini S do not work.'],
            ['A microSD card', `Holds ${os} and the app. Use a new one instead of the card that came with the handheld, and you can always go back.`],
            [`${os}`, `The free system (the basic software of the handheld) that the app runs on, version ${from} or later. The app does not run on the system the handheld is sold with. You put ${os} on the card yourself.`],
            ['A computer and Wi-Fi', 'For the installation. The first start also fetches what the app runs on over Wi-Fi; without it you can copy that part by hand. On the road you need none.'],
          ],
        },
        'You need no phone, no account and no data plan. An account is only for sending drives to KISEKI Web.',
      ],
    },
    {
      id: 'useful', title: 'Useful, not necessary',
      blocks: [
        {
          facts: [
            ['OBDLink MX+', 'Reads engine speed, coolant, boost, voltage and more from the car. GPS alone is enough to record and time laps. An OBDLink LX or an ELM327 adapter does not work.'],
            ['A microSD card for recordings', 'Keeps your drives apart from the system. It goes into the second slot (TF2). Without it the app can record on the system card.'],
            ['USB power in the car', 'Charges it on long drives. It runs on its own battery too.'],
            ['A mount', 'So that it stays put. Fix it where it blocks neither your view nor an airbag.'],
          ],
        },
        {
          more: 'How large a card', id: 'size',
          blocks: ['Recordings are small, so a large card is not needed. GPS and G take about 5 MB an hour at 5 times a second, and 26 MB at 25 times. The readings of the car add about 8 MB and 4 MB. Recording stops when less than 100 MB is free.'],
        },
      ],
    },
    {
      id: 'compatibility', title: 'What works and what does not',
      blocks: [
        {
          groups: [
            ['✓', 'Works', [`${device}`, `${os} ${from}`, 'RaceBox Micro', 'OBDLink MX+', 'Swift Sport (ZC33S, 6-speed manual)']],
            ['?', 'Probably works', [`${os} newer than ${from}`, 'Other cars with OBD2. The gear shown will be wrong', 'Cars without OBD2. You get what rests on GPS']],
            ['×', 'Does not work', ['RG40XX V, RG35XX and other handhelds', 'The original system, muOS, Knulli', 'RaceBox Mini, Mini S, the GPS of a phone', 'OBDLink LX, ELM327']],
          ],
        },
        '“Works” is only what the author has really used. RaceBox Micro and OBDLink MX+ work with earlier versions. The connection in 0.9.0 is still being checked.',
        {
          more: 'The reasons, in full tables', id: 'reasons',
          blocks: [
            { heading: 'Handhelds and systems' },
            {
              head: ['Handheld or system', 'State', 'Remarks'],
              rows: [
                [`${device}`, enState.tried, 'The one the author uses in his car'],
                ['RG40XX V, RG35XX, RG34XX, RG CubeXX and others', enState.no, 'At the start the app checks the name of the model and stops on any other'],
                [`${os} ${from}`, enState.tried, 'The version it was tried with'],
                [`${os} newer than ${from}`, enState.expected, 'The app accepts it'],
                [`${os} older than ${from}`, enState.no, `Update ${os} first`],
                ['Knulli', enState.planned, 'There is no date'],
                ['muOS, the original system, Raspberry Pi', enState.no, 'The installation stops'],
              ],
            },
            { heading: 'GPS receivers and OBD2 adapters' },
            {
              head: ['Device', 'State', 'Remarks'],
              rows: [
                ['RaceBox Micro', enState.tried, 'Works with earlier versions. The connection in 0.9.0 is still being checked'],
                ['RaceBox Mini, Mini S', enState.no, 'The app looks only for a device named “RaceBox Micro”'],
                ['Other GPS receivers, the GPS of a phone', enState.no, 'The app cannot connect to them'],
                ['OBDLink MX+', enState.tried, 'Works with earlier versions. The connection in 0.9.0 is still being checked'],
                ['OBDLink LX, ELM327 adapters', enState.no, 'The app looks only for a device named “OBDLink MX+”'],
              ],
            },
            { heading: 'Cars' },
            {
              head: ['Car', 'State', 'Remarks'],
              rows: [
                ['Suzuki Swift Sport (ZC33S, 6-speed manual)', enState.tried, 'The car it is developed in'],
                ['Other cars with an OBD2 port', enState.expected, 'Engine speed, coolant and so on appear if the car reports the standard values (SAE J1979). The gear will be wrong: it is worked out from the ratios of the ZC33S'],
                ['Cars without OBD2', enState.expected, 'All that rests on GPS works in any car'],
              ],
            },
          ],
        },
        {
          more: 'Which function needs what', id: 'functions',
          blocks: [
            {
              facts: [
                ['RaceBox Micro alone', 'Speed, G, laps, 0-100 km/h, maps of mountain roads and speed cameras in Japan, recording, statistics, sending'],
                ['+ OBDLink MX+', 'Engine speed, coolant, intake air, throttle, voltage, boost (if the car reports its manifold pressure), their graphs and heat warnings'],
                ['+ ZC33S (6-speed manual)', 'The gear, and the engine speed in the next gear'],
              ],
            },
          ],
        },
      ],
    },
    {
      id: 'before', title: 'Before you buy anything',
      blocks: [
        {
          list: [
            'One person builds this app and it is still rough, though in real use in his own car.',
            `It has been tried on one handheld, the ${device}, and in one car, a Suzuki Swift Sport (ZC33S). The ghost, a comparison with a reference lap, has not been tried on a real course yet.`,
            'The app is in Japanese only. Its circuits, mountain roads and speed cameras are in Japan only. Abroad you still get the gauges and graphs, G-forces, 0-100 km/h, recording, statistics and files.',
            'There is no warranty. If you would buy the hardware for this app alone, reckon with it not working for you.',
          ],
        },
      ],
    },
    {
      id: 'steps', title: `Step 1: Put ${os} on a microSD card`, short: `Put ${os} on a microSD card`,
      blocks: [
        'You do this on a computer. It is the part that takes the most care.',
        {
          steps: [
            [`Open <a href="https://github.com/ROCKNIX/distribution/releases/latest">the downloads of ${os}</a>.`],
            ['Download the <code>.img.gz</code> with <code>H700</code> and <code>DDR4</code> in its name.', `The memory of the ${device} is <a href="https://rocknix.org/devices/anbernic/rg40xx-h">LPDDR4</a>.`],
            ['Write it to the new microSD card.', 'Follow <a href="https://rocknix.org/play/install/">the official guide</a>: on Windows with the ROCKNIX Image Burner, elsewhere with Raspberry Pi Imager or a similar program.'],
            ['Open the part of the card called <code>ROCKNIX</code>, and copy <code>sun50i-h700-anbernic-rg40xx-h.dtb</code> from <code>device_trees</code> to the top.', 'This is easily forgotten. Do it before the first start.'],
            ['Rename the copy to <code>dtb.img</code>.', 'There is <a href="https://rocknix.org/configure/h700-installation/">an official explanation</a> too.'],
            ['Eject the card on the computer, then pull it out.'],
            ['Switch the handheld off, put the card into TF1 and switch it on.', 'It sets itself up and restarts once.'],
          ],
        },
        { note: 'Keep the card that came with the handheld as it is. Put it back in, and you have the original console again.' },
      ],
    },
    {
      id: 'wifi', title: 'Step 2: Connect to Wi-Fi', short: 'Connect to Wi-Fi',
      blocks: [
        {
          steps: [
            [`In ${os} press ${keys('START')} and open ${keys('NETWORK SETTINGS')}.`],
            [`Turn on ${keys('ENABLE WI-FI')}.`],
            [`Choose your Wi-Fi under ${keys('WI-FI NETWORKS')}.`],
          ],
        },
      ],
    },
    {
      id: 'app', title: 'Step 3: Install the app', short: 'Install the app',
      blocks: ['Download one ZIP on a computer and copy it to the handheld over Wi-Fi. A page of its own has every step.', '<a class="button" href="/en/install/">See how to install it</a>'],
    },
    {
      id: 'pair', title: 'Step 4: Pair your devices', short: 'Pair the GPS and OBD devices',
      blocks: [
        'You do this once. After that they connect by themselves.',
        {
          steps: [
            ['Give the RaceBox Micro power.'],
            ['Close the RaceBox app on your phone.', 'The RaceBox Micro talks to one device at a time.'],
            ['If you have an OBDLink MX+, plug it into the OBD2 port of the car and start the engine.'],
            [`In KISEKI press ${keys('Y')} and go to ${labels('接続機器')} (Devices).`, '', 'settings-devices', 'The device settings: find and pair, OBDLink MX+ and RaceBox Micro'],
            [`Choose ${labels('機器の検索・登録')} (Find and pair) and press ${keys('A')}.`, 'It takes about nine seconds.'],
            [`Choose RaceBox Micro and press ${keys('A')}.`],
            ['If you have an OBDLink MX+, press its own button briefly.', 'Its blue light flashes fast.'],
            [`While it flashes, choose OBDLink MX+ and press ${keys('A')}.`],
          ],
        },
      ],
    },
    {
      id: 'sky', title: 'Step 5: Check the satellites', short: 'Check the satellites',
      blocks: [
        {
          steps: [
            ['Put the RaceBox Micro where it sees the sky.'],
            [`Press ${keys('SELECT')} and open ${labels('衛星状態')} (Satellites).`, '“3D FIX” means that it knows where you are.', 'satellites', '17 satellites, 3D FIX, and a green mark: good for lap timing'],
          ],
        },
      ],
    },
    {
      id: 'record', title: 'Step 6: Record a drive and look at it', short: 'Record a drive and look at it',
      blocks: [
        {
          steps: [
            [`While parked, hold ${keys('L2')} and ${keys('R2')} together for a second.`, 'A blinking red dot at the top right means that it records.', 'started', 'A large green message: recording has started'],
            ['Drive.', 'Do not operate it on the way.'],
            [`Park, and hold ${keys('L2')} and ${keys('R2')} for three seconds.`, 'That ends the recording.'],
            [`Press ${keys('SELECT')} and open the drive under ${labels('走行履歴')} (Drives).`, '', 'run', 'Details of a drive: distance, duration, highest coolant temperature'],
          ],
        },
      ],
    },
    {
      id: 'words', title: 'More to look up',
      blocks: [
        {
          more: 'Buttons and Japanese labels', id: 'labels',
          blocks: [
            {
              facts: [
                [keys('A'), 'Confirm'], [keys('B'), 'Back'], [keys('X'), 'Clear or cancel'], [keys('Y'), 'Open the settings'], [keys('SELECT'), 'Menu'], [keys('START'), 'Quit the app'],
                [`${keys('L1')} ${keys('R1')}`, 'Change the kind of driving'], [`${keys('L2')} ${keys('R2')}`, 'Change the instrument'], [`${keys('L2')} + ${keys('R2')} for 1 s`, 'Start or pause recording'], [`${keys('L2')} + ${keys('R2')} for 3 s`, 'End the recording'],
                ['<span lang="ja">ストリート、サーキット、峠、ドラッグ</span>', 'Street, Circuit, Mountain pass, Drag: the four kinds of driving'], ['<span lang="ja">走行履歴、衛星状態、設定</span>', 'Drives, Satellites, Settings'],
                ['<span lang="ja">記録、接続機器、車両・表示、情報</span>', 'Groups of the settings: Recording, Devices, Car and display, Info'], [labels('設定', '情報', 'アプリの更新'), 'Settings → Info → App update: installs a new version'],
              ],
            },
          ],
        },
        {
          more: 'Where the app comes from', id: 'distribution',
          blocks: [
            'For now you install it from the ZIP on this site; after that it updates from its own screen.',
            'It is not in the list of PortMaster. That is planned, but there is no date and it has not been submitted. Putting the ZIP into the folder of PortMaster works today.',
          ],
        },
      ],
    },
  ],
  own: {
    title: 'What the author uses', text: 'The links lead to the pages of the makers.',
    handheld: 'The handheld in his car: the wide one, with a 4-inch screen of 640×480. Before you buy, check that the name says RG40XX H; an RG40XX V or RG35XX does not work.',
    gps: 'A bare board that sends position and G 25 times a second. It draws so little that a power bank for phones switched itself off; the author uses a holder with three dry cells.',
    obd: 'Plugs into the OBD2 port of the car and reads the engine.',
    case: 'A home-made case, from a waterproof case for a camera and a battery holder.',
    about: 'his post (in Japanese)', shop: 'Maker’s page',
  },
};

export const start: Record<Lang, Start> = { ja, en };
