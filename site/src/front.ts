// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// The words of the home page, in both languages. What its screens show for those who cannot see them comes from text.ts, the steps
// from start.ts, the newest version from release.ts. Headings hold their parts in spans, so that lines end between them.
import numbers from './assets/screens/numbers.json'; // Counted by shots.py.
import { targets } from './release';
import type { Lang } from './text';

const { device, os } = targets[0];

const ja = {
  head: 'ゲーム機が、<span>車の計器になる。</span>',
  lead: [
    `KISEKI Drive Logger は、携帯ゲーム機 ${device} を、車のメーター、ロガー、ラップタイマーにします。`,
    '無料です。アカウントも、走る時の電波も要りません。',
  ],
  choose: '本体の画面を選ぶ',
  /** The screens that a visitor can choose: picture, name of the choice, words. */
  views: [
    ['dash', '計器', '速度、回転数、ギア、水温、電圧を 1 つの画面に出します。'],
    ['boost', 'ブースト', '過給圧を針と数字で出します。吸気圧やスロットルも並びます。'],
    ['graph', 'グラフ', '6 つの値の変わり方を、同時に線で見られます。'],
    ['lap', 'ラップ', 'クローズドコースで計測線を通ると、自分で計り始めます。'],
    ['touge', '峠', '道の形と、今いる所の目安が出ます。タイムは出しません。'],
  ],
  real: {
    title: '作者の車で、<span>本当に使っています。</span>',
    text: 'スイフトスポーツ（ZC33S）の車内です。一人の車好きが、自分の車のために作りました。試したのは、この本体 1 台と、この車 1 台です。',
    old: '写真は前の版です。今は、線を 6 本出せます。',
    alt: '夜の車内。赤く光る 3 つの追加メーターの下で、ゲーム機が水温 88°C、吸気温、ブーストの線を出している',
  },
  watch: {
    title: '欲しかったメーターが、<span>1 台に入っている。</span>',
    text: `ボタン 1 つで切り替わります。GPS と G は 1 秒に ${numbers.hz} 回読みます。車の値は ${numbers.readings} 種類の読み方を知っていて、そのうち車が出すものを見られます。`,
    shots: [
      ['boost', 'ブースト計', '過給圧を針と数字で。'],
      ['shift', 'シフト灯', '決めた回転数で、赤く。'],
      ['graph', '6 つのグラフ', '水温がゆっくり上がるのも、線なら気づけます。長さは 30 秒から 15 分まで。'],
      ['gear', 'ギア', '回転数と車速から計算。'],
      ['g', 'G', '加速、ブレーキ、曲がる力。'],
    ],
  },
  warn: {
    title: '見ていない時は、<span>向こうから知らせる。</span>',
    heat: '水温が決めた温度を超えると、赤い帯と音で知らせます。音は、設定で切れます。',
    camera: 'オービスは 2 km 手前から、音と画面の点滅で距離を知らせます。音も点滅も、設定で切れます。',
    list: '登録は全国 234 か所（2026 年 12 月）で、すべてではありません。通知がなくても、オービスがないとは限りません。',
  },
  circuit: {
    title: '線を通れば、<span>計り始める。</span>',
    text: 'ラップを計るのに、ボタンは押しません。一番速い周との差と、3 つの区間のタイムが、走りながら分かります。',
    closed: '国内のサーキットを収録しています。クローズドコース専用です。',
    laps: '走った後に、すべての周と区間を見直せます。',
    ghost: 'ゴーストは、選んだ周と同じ地点で差を出します。実際のコースでは、まだ試していません。',
  },
  drag: {
    title: '0-100 km/h も、<span>止まる距離も。</span>',
    text: '停車から動き出すと、自分で計り始めます。400 m のタイムと、<span class="whole">100 km/h</span> から止まるまでの距離も出ます。',
    closed: 'これも、クローズドコース専用です。',
  },
  touge: {
    title: '峠の形と、<span>今いる所。</span>',
    text: '36 区間の形が、本体に入っています。電波のない山の中でも、今いる所の目安が分かります。',
    none: '公道なので、タイムは計りません。',
  },
  record: {
    title: '2 つのボタンで、<span>走りを残す。</span>',
    text: 'L2 と R2 を一緒に 1 秒押すと、記録が始まります。電源が切れても、そこまでの記録は残ります。失うのは、最後の約 5 秒だけです。',
    edge: '本体の上の縁。左の端の L2 と、右の端の R2 に、オレンジ色で印が付いている',
    month: '今月は、<span>何 km 走ったか。</span>',
    look: '日、週、月、年ごとに、距離と時間をまとめます。1 つずつの走行も見直せます。',
  },
  send: {
    title: '送るのは、<span>送りたい時だけ。</span>',
    text: 'はじめは、何も送りません。走行を地図やパソコンで見たい時に、KISEKI Web へ送れます。要約だけか、位置や日時も入れるかは、自分で選びます。',
  },
  needs: {
    title: '用意するもの',
    /** Name, words, and on a Japanese page the product of gear.ts to show. */
    list: <[name: string, words: string, product?: string][]>[
      [device, `携帯ゲーム機です。無料の OS、${os} を入れて使います。名前が RG40XX H かを、買う前に確かめてください。RG40XX V や RG35XX では動きません。`, 'handheld'],
      ['RaceBox Micro', '速度、位置、G を読む GPS の機器です。電池は別に要ります。'],
      ['OBDLink MX+', '回転数や水温も見たい時だけ、足します。', 'obd'],
    ],
    photo: '左上が、ケースに入れた RaceBox Micro。画面は前の版です。',
    alt: `机の上の ${device}。手に持った RaceBox Micro を傾けると、画面の G の点が動く`,
    how: '最初の記録まで',
    tried: 'RaceBox Micro と OBDLink MX+ は、前の版で使えています。今の版での接続は確認中です。買う前に、始め方のページを見てください。',
  },
  open: {
    title: '使うのも、<span>変えるのも、自由。</span>',
    text: 'GPL の自由なソフトウェアです。変えた版を配る時は、ソースも渡し、別の名前にしてください。',
    update: '新しい版は、本体の画面から入れられます。',
    now: (version: string) => `${version} で変わったこと`,
    links: { features: 'すべての機能を見る', design: 'しくみを読む', changes: '変わったことを見る', help: '困った時' },
    code: 'GitHub でコードを見る',
  },
};

const en: typeof ja = {
  head: 'Car gauges <span>on a gaming handheld.</span>',
  lead: [
    `KISEKI Drive Logger turns the ${device} into gauges, a data logger and a lap timer for your car.`,
    'It is free, and needs no account and no network on the road. The app is in Japanese only.',
  ],
  choose: 'Choose the screen of the handheld',
  views: [
    ['dash', 'Gauges', 'Road speed, engine speed, gear, coolant and voltage on one screen.'],
    ['boost', 'Boost', 'Boost on a dial and as a number, beside manifold pressure and throttle.'],
    ['graph', 'Graphs', 'See how six readings change, all at once.'],
    ['lap', 'Laps', 'On a closed course, it starts timing by itself at the line.'],
    ['touge', 'Passes', 'The shape of the road and about where you are. No times.'],
  ],
  real: {
    title: 'In real use, <span>in the author’s car.</span>',
    text: 'This is the inside of a Swift Sport (ZC33S). One car enthusiast made the app for his own car. It has been tried on this one handheld and in this one car.',
    old: 'The photo shows an earlier version. Now there are six graphs.',
    alt: 'A car at night: below three extra gauges glowing red, the handheld shows lines of coolant at 88°C, intake air and boost',
  },
  watch: {
    title: 'All the gauges you wanted, <span>in one device.</span>',
    text: `One button takes you from one to the next. GPS and G are read ${numbers.hz} times a second. The app knows how to read ${numbers.readings} kinds of values, and shows those that your car reports.`,
    shots: [
      ['boost', 'Boost gauge', 'On a dial and as a number.'],
      ['shift', 'Shift light', 'Red at the engine speed you set.'],
      ['graph', 'Six graphs', 'A line shows even a slowly rising coolant temperature. From 30 seconds to 15 minutes long.'],
      ['gear', 'Gear', 'From engine and road speed.'],
      ['g', 'G', 'Speeding up, braking, cornering.'],
    ],
  },
  warn: {
    title: 'When you are not looking, <span>it tells you.</span>',
    heat: 'A red band and a sound tell you when the coolant passes the temperature you set. You can turn off the sound.',
    camera: 'From 2 km before a speed camera, a sound and a flashing screen tell how far it is. You can turn off either.',
    list: 'The list has 234 places in Japan (December 2026), not all of them. No warning does not mean no camera.',
  },
  circuit: {
    title: 'Cross the line, <span>and it times you.</span>',
    text: 'You press no button to time a lap. As you drive you see how far you are from your best lap, and the times of three sectors.',
    closed: 'Circuits in Japan are built in. It is for closed courses only.',
    laps: 'Afterwards you can go through every lap and sector.',
    ghost: 'The ghost compares you, place by place, with a lap you chose. It has not been tried on a real course yet.',
  },
  drag: {
    title: '0-100 km/h, <span>and back to a stop.</span>',
    text: 'It starts timing by itself when you move off. You also get the time for 400 m, and the distance to stop from <span class="whole">100 km/h</span>.',
    closed: 'This too is for closed courses only.',
  },
  touge: {
    title: 'The shape of the pass, <span>and where you are.</span>',
    text: 'The shapes of 36 roads in Japan are built in. Even in mountains without a signal you see about where you are.',
    none: 'These are public roads, so it takes no times.',
  },
  record: {
    title: 'Two buttons <span>keep the drive.</span>',
    text: 'Hold L2 and R2 together for a second, and it records. If the power goes, what was recorded is kept. You lose only about the last five seconds.',
    edge: 'The top edge of the handheld, with L2 at the left end and R2 at the right end marked in orange',
    month: 'How far did you <span>drive this month?</span>',
    look: 'Distance and time, by day, week, month and year. You can look at each drive too.',
  },
  send: {
    title: 'It sends only <span>when you want to.</span>',
    text: 'At first nothing is sent. To see drives on a map or a computer, you can send them to KISEKI Web. You choose: only a summary, or position and date too.',
  },
  needs: {
    title: 'What you need',
    list: [
      [device, `The gaming handheld. You put a free system on it, ${os}. Before you buy, check that the name says RG40XX H; an RG40XX V or RG35XX does not work.`],
      ['RaceBox Micro', 'The GPS receiver, for speed, position and G. It needs a battery of its own.'],
      ['OBDLink MX+', 'Only if you want engine speed, coolant and the like too.'],
    ],
    photo: 'At the top left the RaceBox Micro, in a case. The screen is of an earlier version.',
    alt: `The ${device} on a desk. A hand tilts the RaceBox Micro, and the dot for G moves on the screen`,
    how: 'To your first recording',
    tried: 'RaceBox Micro and OBDLink MX+ work with earlier versions. The connection in this version is still being checked. Read how to start before you buy.',
  },
  open: {
    title: 'Free to use, <span>free to change.</span>',
    text: 'It is free software under the GPL. If you pass on a changed version, give its source too, and another name.',
    update: 'New versions are installed from the screen of the handheld.',
    now: (version) => `New in ${version}`,
    links: { features: 'See all features', design: 'Read how it works', changes: 'See what has changed', help: 'Get help' },
    code: 'See the code on GitHub',
  },
};

export const front: Record<Lang, typeof ja> = { ja, en };
