// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// The words and drawings of the design page, in both languages. Each statement stands in the files that it names.
import type { Lang } from './text';

/** x, y, width, height, look, title, lines: in a drawing 360 wide, so that a phone shows its letters as large as other text. */
type Box = [x: number, y: number, w: number, h: number, look: '' | 'frame', title: string, ...lines: string[]];
type Arrow = [x1: number, y1: number, x2: number, y2: number, dashed?: boolean];
export type Drawing = { about: string; height: number; boxes: Box[]; arrows: Arrow[]; notes?: [x: number, y: number, line: string][] };

const L = 8, R = 188, W = 164, ALL = 344, LM = L + W / 2, RM = R + W / 2, M = 180;

const ja = {
  title: 'しくみ',
  intro: 'アプリの中がどうなっているかを、手を入れたい人のために書きます。GPS と OBD の値が画面とファイルに届くまで、電源が切れた時、更新、そして足す時に触る所です。',
  closed: 'ライセンスは GPL-3.0-or-later です。改造版の名前については、<a href="/help/#terms">使う条件</a>を見てください。公開のリポジトリは準備中です。ここに出てくるアプリのファイルは、配っている ZIP の中にそのまま入っています。',
  open: (url: string) => `コードは <a href="${url}">GitHub</a> にあります。ここに出てくるファイルは、その中のものです。`,
  whole: {
    title: '何がどこで動くか',
    text: ['すべて本体の中で動きます。サーバーは要りません。', 'アプリは Python です。画面は SDL2 で描き、Bluetooth は OS の BlueZ を使います。KISEKI Web は別のもので、送ると決めた時だけ、公開された API でつなぎます。', 'アプリは <code>rocknix/</code>、描く部品の一部は <code>src/glt/</code> にあります。'],
    drawing: <Drawing>{
      about: 'RaceBox は BLE、OBDLink は RFCOMM で本体につながる。本体の中では、ROCKNIX の上で起動役とアプリが動く。記録は SD カードに書き、KISEKI Web と配布サイトには必要な時だけつなぐ',
      height: 366,
      boxes: [
        [L, 6, W, 52, '', 'RaceBox Micro', '位置、速度、G'], [R, 6, W, 52, '', 'OBDLink MX+', '車の値'],
        [L, 98, ALL, 164, 'frame', 'RG40XX H（ROCKNIX）'],
        [22, 130, 316, 56, '', 'アプリ', 'rocknix/ と src/glt/'],
        [22, 198, 152, 52, '', 'start.sh', '版を選ぶ起動役'], [186, 198, 152, 52, '', 'OS', 'BlueZ、SDL2、音'],
        [L, 304, W, 52, '', 'SD カード', '記録、設定、版'], [R, 304, W, 52, '', 'Web、配布サイト', '送る、更新する時'],
      ],
      arrows: [[LM, 58, LM, 98], [RM, 58, RM, 98], [LM, 262, LM, 304], [RM, 262, RM, 304, true]],
      notes: [[LM + 10, 82, 'BLE'], [RM + 10, 82, 'RFCOMM']],
    },
  },
  flow: {
    title: '値が届くまで',
    text: [
      '<b>RaceBox</b>（<code>dm_racebox.py</code>）は、BLE で 1 秒に 25 回、80 バイトのデータを送ってきます。検査の数が合うものだけを使います。',
      '<b>OBDLink</b>（<code>dm_obd.py</code>）には、<code>/dev/rfcomm0</code> を通して値をたずねます。送れる要求は、読むだけのものに限っています。回転数、吸気圧、車速、スロットルは、できればまとめて読みます。それ以外の値は、計器を遅らせない範囲で足します（<code>dm_extras.py</code>）。',
      'どちらの値も <code>SensorHub.emit</code>（<code>dm_live.py</code>）に入り、まず記録に、次に画面に渡ります。だから記録に残るのは、画面用に補正したり平均したりする前の値です。',
      '画面のスレッドは、1 コマごとに <code>SensorHub.apply</code> でたまった値を受け取ります。<code>Telemetry</code> を書き換えるのは、このスレッドだけです。',
    ],
    drawing: <Drawing>{
      about: 'dm_racebox.py と dm_obd.py の値が SensorHub.emit に集まり、一方は SessionLog を通って SD カードへ、もう一方は列を通って SensorHub.apply、計算、Display.draw へ進む',
      height: 508,
      boxes: [
        [L, 6, W, 52, '', 'dm_racebox.py', '1 秒に 25 回'], [R, 6, W, 52, '', 'dm_obd.py', '読むだけ'],
        [L, 92, ALL, 52, '', 'SensorHub.emit', '受けた所で、すぐ二つに分ける'],
        [L, 178, W, 52, '', 'SessionLog', '書くための列'], [R, 178, W, 52, '', 'samples', '画面のための列'],
        [L, 264, W, 68, '', 'SD カード', '.csv  .obd.csv', '.vbo  .car.csv'], [R, 264, W, 52, '', 'SensorHub.apply', '1 コマごと'],
        [R, 350, W, 68, '', 'Telemetry', 'ギア、平均、線', 'ラップ、ドラッグ'],
        [R, 452, W, 50, '', 'Display.draw', '640×480'],
      ],
      arrows: [[LM, 58, LM, 92], [RM, 58, RM, 92], [LM, 144, LM, 178], [RM, 144, RM, 178], [LM, 230, LM, 264], [RM, 230, RM, 264], [RM, 316, RM, 350], [RM, 418, RM, 452]],
      notes: [[L, 372, '画面が遅れても、'], [L, 390, '記録は別のスレッドで'], [L, 408, '続きます。']],
    },
  },
  threads: {
    title: 'スレッド',
    text: ['時間のかかることは、画面のスレッドでは行いません。受信、記録、送信、集計は、それぞれ別に動きます。'],
    facts: [
      ['画面', '<code>drive_mode_ui.py</code> の <code>run</code>。ボタン、計算、描画。1 秒に 30 コマまで。'],
      ['receiver-racebox<br>receiver-obd', '<code>dm_live.py</code>。機器ごとに 1 つ。切れたら、自分でつなぎ直します。'],
      ['drive-log', '<code>dm_recording.py</code>。記録のファイルに書くのは、これだけです。列には約 1 分ためられます。'],
      ['kiseki-autosend', '<code>dm_web_auto.py</code>。途中で終わった記録の復元と、自動送信。優先度は低め。詳細なデータは、別のプロセスで作ります（<code>dm_web_v2.py</code>）。'],
      ['kiseki-stats', '<code>dm_stats.py</code>。統計の集計。計算は別のプロセスで、記録と送信がない時だけ。'],
      ['kiseki-card<br>kiseki-update<br>kiseki-web', 'カードの見張り（<code>dm_card.py</code>）、更新とデータ（<code>dm_update.py</code>、<code>dm_data.py</code>）、手で始めた送信と連携（<code>dm_web.py</code>）。'],
    ],
  },
  recording: {
    title: '記録と、電源が切れた時',
    text: [
      '記録は、ただの CSV です。5 秒ごとに <code>fsync</code> でカードに確定します（電池が 5% 以下なら 1 秒ごと）。急に切れても、失うのは最後の約 5 秒です。',
      '終えた記録には <code>.closed</code> を置きます。ないものは、次の起動で <code>dm_recovery.py</code> が直します。最後の切れた行を除き、<code>.closed</code> を付けます。書かれて 2 分たっていないものには触りません。',
      '「記録中」という印は <code>recording.json</code>（<code>dm_open.py</code>）に残ります。自分で終えない限り消えないので、3 時間以内の起動なら、新しいファイルで同じ走行を続けます。',
    ],
    drawing: <Drawing>{
      about: '値を列にため、5 秒ごとにカードに確定する。電源が切れると、次の起動で、前のファイルは直して閉じ、3 時間以内なら新しいファイルで記録を続ける',
      height: 380,
      boxes: [
        [L, 6, ALL, 52, '', '列から CSV に書く', 'drive-log だけがカードに触る'],
        [L, 92, ALL, 52, '', '5 秒ごとに確定（fsync）', 'ここまでは、切れても残る'],
        [L, 178, ALL, 52, '', '電源が切れる', '最後の約 5 秒だけを失う'],
        [L, 290, W, 84, '', '前のファイル', '切れた行を除き、', '.closed を付ける'],
        [R, 290, W, 84, '', '続きの記録', '3 時間以内なら、', '新しいファイルで'],
      ],
      arrows: [[M, 58, M, 92], [M, 144, M, 178], [LM, 230, LM, 290], [RM, 230, RM, 290]],
      notes: [[M - 34, 264, '次の起動']],
    },
  },
  screens: {
    title: 'モードとパネル',
    text: [
      '画面は <code>drive_mode_ui.py</code> の 2 つの表で決まります。<code>DRIVES</code> は走行モード（ストリート、サーキット、峠、ドラッグ）、<code>MODES</code> はそれに走行履歴、衛星状態、設定を足したものです。',
      'モードは <code>Panel</code> を順に持つだけです。L2／R2 での移動、メニュー、下の丸は、この表から作られます。描くのは <code>dm_display.py</code> の <code>Display</code> で、パネルの <code>key</code> と同じ名前のメソッドが呼ばれます。',
      '数字の平均は <code>dm_smooth.py</code>、グラフのための 15 分の値は <code>dm_graph.py</code>、色と字と単位は <code>dm_core.py</code> にあります。',
    ],
  },
  add: {
    title: '足す時に触る所',
    text: ['後から読み込む拡張のしくみはありません。表に 1 行足し、必要ならメソッドを 1 つ書きます。'],
    facts: [
      ['パネル', '<code>drive_mode_ui.py</code> の <code>DRIVES</code> に <code>Panel(key, 名前, 見出し, アイコン)</code> を足し、<code>dm_display.py</code> の <code>Display</code> に <code>key</code> と同じ名前のメソッドを書きます。ボタンを使うなら <code>act</code> に、下の説明は <code>footer</code> に。<code>test_layout.py</code> はすべてのモードを順に開くので、はみ出しと重なりは自動で調べられます。'],
      ['車の値', '<code>dm_pids.py</code> に <code>_pid(…)</code> を 1 行。番号、読む間隔、分け方、単位、名前です。数の値なら、<code>.car.csv</code> の列、「車のデータ」、グラフの項目に、それだけで出ます。計器として速く読む値は <code>dm_obd.py</code> の <code>_PIDS</code> と <code>Telemetry</code>、グラフには <code>dm_graph.py</code> の <code>CHANNELS</code>。'],
      ['コース', 'サーキットは <code>courses.json</code>、公道の地図は <code>passes.json</code>（KISEKI Web にある元のデータのコピー）。点は計測線から走る向きに並べます。長さと区間の位置、もとの地図の出どころも書きます。<code>test_circuits.py</code> と <code>test_passes.py</code> が確かめます。自分だけのコースなら、KISEKI Web で作れるので、コードは要りません。'],
      ['設定', '<code>settings_items</code> に <code>Item</code> を 1 つ、値を変える処理を <code>_change</code> に。<code>_save</code> で書き、<code>_load</code> で読みます。読む時は、おかしな値を捨てて最初の値に戻します。'],
      ['別の本体', '本体と OS に固有のことは <code>dm_device.py</code>、<code>dm_storage.py</code>、<code>KISEKI.sh</code> にあります。今は RG40XX H と ROCKNIX だけです。'],
    ],
  },
  update: {
    title: '更新',
    text: [
      '配布サイトには、新しい版の説明 <code>v1/stable.json</code> と、その Ed25519 の署名があります。本体は、アプリに入っている公開鍵で確かめます。古い番号の版は受け付けません（<code>dm_update.py</code>）。',
      '版は、中身の SHA-256 を名前にしたフォルダーに置きます。今の版は上書きしません（<code>dm_release.py</code>）。',
      '切り替えるのは、版の外にある <code>start.sh</code> です。新しい版を試し、画面が出たら今の版にします。出なければ前の版に戻します。どの版かは、2 つのファイルに交互に書くので、書いている途中で切れても片方が残ります。',
      'オービスと公道のデータは、同じ時に KISEKI Web から受け取ります（<code>dm_data.py</code>）。署名はなく、大きさ、SHA-256、形、件数を確かめます。通知する場所が大きく減るものは受け取りません。使うのは次の起動からで、壊れていたら 1 つ前のものか、アプリに入っているものに戻ります。',
    ],
    drawing: <Drawing>{
      about: '説明と署名を受け取り、確かめ、ファイルを受け取って SHA-256 を確かめ、新しいフォルダーに置く。start.sh が試し、画面が出れば今の版にし、出なければ前の版に戻す',
      height: 440,
      boxes: [
        [L, 6, ALL, 52, '', 'stable.json と署名', '1 日 1 回と、押した時に見る'],
        [L, 92, ALL, 52, '', '確かめる', '署名、番号、本体の種類'],
        [L, 178, ALL, 52, '', 'A を押したら、受け取る', '続きから、大きさと SHA-256'],
        [L, 264, ALL, 52, '', 'start.sh が試す', '起動は 2 回まで、90 秒待つ'],
        [L, 350, W, 84, '', '画面が出た', '今の版にする。', '前の版も残す'],
        [R, 350, W, 84, '', '出ない', '前の版に戻し、', '画面で知らせる'],
      ],
      arrows: [[M, 58, M, 92], [M, 144, M, 178], [M, 230, M, 264], [LM, 316, LM, 350], [RM, 316, RM, 350]],
    },
  },
  runtime: {
    title: '動かす部品',
    text: [
      'Python 3.14、pygame-ce、bleak、dbus-fast を 1 つの squashfs にまとめて配ります。<code>KISEKI.sh</code> が、読むだけの場所としてつなぎます。OS の Python には頼りません。',
      'SDL2 は OS のものを使います。本体の画面の出し方を知っているのは、そちらだからです。',
      '部品はすべて、版と SHA-256 を決めてあります（<code>deploy/rocknix/runtime.py</code>）。アプリの版は、どの部品で動くかを名指しします。大きい部品を受け取り直すのは、それが変わった時だけです。',
    ],
  },
  pc: {
    title: 'PC で確かめる',
    text: ['本体も車も要りません。<a href="https://docs.astral.sh/uv/">uv</a> があれば、次の命令で動きます。テストは外のネットワークにつなぎません。'],
    commands: [
      ['早いテスト', 'uv run --no-project --python 3.14 --with pygame-ce \\\n  python -B tests/quick.py'],
      ['画面を窓で開く（矢印、Enter が A、Backspace が B、Tab が SELECT、W と E が L2 と R2）', 'KISEKI_CONFIG_DIR=$(mktemp -d) PYTHONPATH=rocknix:src \\\n  uv run --no-project --python 3.14 --with pygame-ce \\\n  --with bleak --with dbus-fast \\\n  python -B rocknix/drive_mode_ui.py --window'],
      ['このサイトの画面を、作った走行で作り直す', 'uv run --script site/shots.py'],
    ],
    after: '窓で開いた時は、センサーがないので値は出ません。値の入った画面は、3 つ目の命令で見られます。',
  },
  state: {
    title: '今の状態',
    text: ['作者の車で、実際に使いながら作っています。まだ荒削りです。', '動く本体は 1 機種、試した車は 1 台です。画面の処理は <code>drive_mode_ui.py</code> と <code>dm_display.py</code> に大きく集まっていて、きれいに分かれてはいません。ゴーストは、実際のコースではまだ確かめていません。'],
  },
  contribute: {
    title: '機能を足したい人へ',
    text: (url: string) => [
      `KISEKI Drive Logger はオープンソースです。欲しい機能があれば、自分で足せます。コードは <a href="${url}">GitHub</a> にあります。`,
      `<b>提案する</b>：<a href="${url}/issues">Issues</a> に、何をしたい時に困るのかを書いてください。大きな変更は、作る前に相談してください。`,
      `<b>変更を送る</b>：フォークしてブランチを作り、早いテストを通して、Pull Request を送ってください。画面を変えたら、その画像も付けてください。くわしくは <a href="${url}/blob/main/CONTRIBUTING.md">CONTRIBUTING.md</a>（英語）にあります。`,
      '<b>入れないもの</b>：実際の走行の記録、位置、車のナンバー、機器の番号、鍵。テストには、作ったデータを使ってください。公道のタイムや順位を出す機能は受け付けません。',
    ],
  },
};

const en: typeof ja = {
  title: 'How it works',
  intro: 'For people who want to work on the app: how readings from GPS and OBD reach the screen and the files, what happens when the power goes, how it updates, and what to touch when you add something.',
  closed: 'The licence is the GPL-3.0-or-later. For the name of a modified version, see the <a href="/en/help/#terms">terms</a>. The public repository is being prepared. The files of the app that are named here are in the ZIP as they are.',
  open: (url) => `The code is on <a href="${url}">GitHub</a>. The files named here are in it.`,
  whole: {
    title: 'What runs where',
    text: ['Everything runs on the handheld. It needs no server.', 'The app is written in Python. It draws with SDL2 and uses BlueZ of the system for Bluetooth. KISEKI Web is something else: the app talks to its public API, and only if you choose to send.', 'The app is in <code>rocknix/</code>, and some of its drawing in <code>src/glt/</code>.'],
    drawing: {
      about: 'RaceBox connects over BLE and OBDLink over RFCOMM. On the handheld, the starter and the app run on ROCKNIX. Recordings go to the SD card; KISEKI Web and the download site are reached only when needed',
      height: 366,
      boxes: [
        [L, 6, W, 52, '', 'RaceBox Micro', 'position, speed, G'], [R, 6, W, 52, '', 'OBDLink MX+', 'the car'],
        [L, 98, ALL, 164, 'frame', 'RG40XX H (ROCKNIX)'],
        [22, 130, 316, 56, '', 'The app', 'rocknix/ and src/glt/'],
        [22, 198, 152, 52, '', 'start.sh', 'picks the version'], [186, 198, 152, 52, '', 'System', 'BlueZ, SDL2, sound'],
        [L, 304, W, 52, '', 'SD card', 'drives, settings'], [R, 304, W, 52, '', 'Web, this site', 'to send, to update'],
      ],
      arrows: ja.whole.drawing.arrows,
      notes: [[LM + 10, 82, 'BLE'], [RM + 10, 82, 'RFCOMM']],
    },
  },
  flow: {
    title: 'The way of a reading',
    text: [
      '<b>RaceBox</b> (<code>dm_racebox.py</code>) sends 80 bytes over BLE, 25 times a second. Only packets with a correct checksum are used.',
      '<b>OBDLink</b> (<code>dm_obd.py</code>) is asked through <code>/dev/rfcomm0</code>. Only requests that read are allowed out. Engine speed, manifold pressure, road speed and throttle are read together where the car can do that; everything else is added as long as it does not slow the gauges (<code>dm_extras.py</code>).',
      'Both arrive in <code>SensorHub.emit</code> (<code>dm_live.py</code>), which hands them first to the recording, then to the screen. So a recording holds the readings from before any correction or averaging for the display.',
      'Once a frame, the screen thread takes what has queued up in <code>SensorHub.apply</code>. It is the only thread that changes <code>Telemetry</code>.',
    ],
    drawing: {
      about: 'Readings from dm_racebox.py and dm_obd.py meet in SensorHub.emit. One way leads through SessionLog to the SD card, the other through a queue to SensorHub.apply, the calculations and Display.draw',
      height: 508,
      boxes: [
        [L, 6, W, 52, '', 'dm_racebox.py', '25 times a second'], [R, 6, W, 52, '', 'dm_obd.py', 'only reads'],
        [L, 92, ALL, 52, '', 'SensorHub.emit', 'splits them as they arrive'],
        [L, 178, W, 52, '', 'SessionLog', 'queue for the card'], [R, 178, W, 52, '', 'samples', 'queue for the screen'],
        [L, 264, W, 68, '', 'SD card', '.csv  .obd.csv', '.vbo  .car.csv'], [R, 264, W, 52, '', 'SensorHub.apply', 'once a frame'],
        [R, 350, W, 68, '', 'Telemetry', 'gear, averages,', 'graphs, laps, drag'],
        [R, 452, W, 50, '', 'Display.draw', '640×480'],
      ],
      arrows: ja.flow.drawing.arrows,
      notes: [[L, 372, 'If the screen is late,'], [L, 390, 'the recording goes on'], [L, 408, 'in its own thread.']],
    },
  },
  threads: {
    title: 'Threads',
    text: ['Nothing slow happens on the screen thread. Receiving, recording, sending and adding up each have their own.'],
    facts: [
      ['Screen', '<code>run</code> in <code>drive_mode_ui.py</code>: buttons, calculations, drawing. Up to 30 frames a second.'],
      ['receiver-racebox<br>receiver-obd', '<code>dm_live.py</code>. One for each device; it reconnects by itself.'],
      ['drive-log', '<code>dm_recording.py</code>. The only one that writes the files of a recording. Its queue holds about a minute.'],
      ['kiseki-autosend', '<code>dm_web_auto.py</code>. Mends recordings that were cut off, and sends by itself. Low priority; the detailed data is made in a process of its own (<code>dm_web_v2.py</code>).'],
      ['kiseki-stats', '<code>dm_stats.py</code>. The statistics, worked out in a process of their own, only while nothing is recorded or sent.'],
      ['kiseki-card<br>kiseki-update<br>kiseki-web', 'Watching the card (<code>dm_card.py</code>), updates and data (<code>dm_update.py</code>, <code>dm_data.py</code>), linking and sending by hand (<code>dm_web.py</code>).'],
    ],
  },
  recording: {
    title: 'Recording, and when the power goes',
    text: [
      'A recording is plain CSV. Every five seconds it is committed to the card with <code>fsync</code> (every second at 5% battery or less). A sudden cut costs about the last five seconds.',
      'A finished recording gets a file <code>.closed</code>. One without it is mended at the next start by <code>dm_recovery.py</code>, which drops the torn last line and adds <code>.closed</code>. It leaves alone what was written in the last two minutes.',
      'That a recording is on is noted in <code>recording.json</code> (<code>dm_open.py</code>). Only you end it, so a start within three hours goes on with the same drive in a new file.',
    ],
    drawing: {
      about: 'Readings queue up and are committed to the card every five seconds. After a power cut, the next start mends and closes the old file, and within three hours goes on recording in a new one',
      height: 380,
      boxes: [
        [L, 6, ALL, 52, '', 'From the queue into CSV', 'only drive-log touches the files'],
        [L, 92, ALL, 52, '', 'Committed every 5 s (fsync)', 'up to here it survives a cut'],
        [L, 178, ALL, 52, '', 'The power goes', 'about the last 5 s are lost'],
        [L, 290, W, 84, '', 'The old file', 'torn line dropped,', '.closed added'],
        [R, 290, W, 84, '', 'The drive goes on', 'within 3 hours,', 'in a new file'],
      ],
      arrows: ja.recording.drawing.arrows,
      notes: [[M - 34, 264, 'Next start']],
    },
  },
  screens: {
    title: 'Modes and panels',
    text: [
      'Two tables in <code>drive_mode_ui.py</code> define the screens. <code>DRIVES</code> holds the driving modes (street, circuit, mountain pass, drag); <code>MODES</code> adds drives, satellites and settings.',
      'A mode is little more than a list of <code>Panel</code>. Moving with L2 and R2, the menu and the dots at the bottom all come from it. <code>Display</code> in <code>dm_display.py</code> draws: it calls the method with the same name as the <code>key</code> of the panel.',
      'Averages for the numbers are in <code>dm_smooth.py</code>, the last 15 minutes for the graphs in <code>dm_graph.py</code>, and colours, type and units in <code>dm_core.py</code>.',
    ],
  },
  add: {
    title: 'Where to add something',
    text: ['There is no plug-in system. You add a line to a table and, where needed, write one method.'],
    facts: [
      ['A panel', 'Add <code>Panel(key, label, title, icon)</code> to <code>DRIVES</code> in <code>drive_mode_ui.py</code>, and a method named like the <code>key</code> to <code>Display</code> in <code>dm_display.py</code>. Buttons go into <code>act</code>, their hints into <code>footer</code>. <code>test_layout.py</code> opens every mode, so text that overlaps or leaves the screen is found for you.'],
      ['A reading of the car', 'One line <code>_pid(…)</code> in <code>dm_pids.py</code>: number, interval, how to split the bytes, unit and name. A numeric value then appears as a column of <code>.car.csv</code>, in the list of car data and among the graphs. A gauge that must be read fast goes into <code>_PIDS</code> in <code>dm_obd.py</code> and into <code>Telemetry</code>, and for the graphs into <code>CHANNELS</code> in <code>dm_graph.py</code>.'],
      ['A course', 'Circuits are in <code>courses.json</code>, maps of public roads in <code>passes.json</code>, a copy of the data at KISEKI Web. Points run from the timing line in the driving direction, with the length, the sector marks and the source of the map. <code>test_circuits.py</code> and <code>test_passes.py</code> check them. A course for yourself needs no code: make it on KISEKI Web.'],
      ['A setting', 'One <code>Item</code> in <code>settings_items</code>, and what changes it in <code>_change</code>. <code>_save</code> writes it and <code>_load</code> reads it; a value that makes no sense is dropped for the default.'],
      ['Another handheld', 'What belongs to one handheld and its system is in <code>dm_device.py</code>, <code>dm_storage.py</code> and <code>KISEKI.sh</code>. For now that is the RG40XX H with ROCKNIX.'],
    ],
  },
  update: {
    title: 'Updates',
    text: [
      'The download site holds a description of the newest version, <code>v1/stable.json</code>, and its Ed25519 signature. The handheld checks it with the public keys inside the app, and takes no version with a lower number (<code>dm_update.py</code>).',
      'Each version lies in a folder named by the SHA-256 of its contents. The one in use is never written over (<code>dm_release.py</code>).',
      '<code>start.sh</code>, which belongs to no version, makes the switch. It tries the new one, keeps it once it draws, and goes back if it does not. Which version is in use is written to two files in turn, so a cut while writing leaves the other.',
      'Data on speed cameras and public roads comes from KISEKI Web at the same moment (<code>dm_data.py</code>). It has no signature; size, SHA-256, form and counts are checked, and data by which clearly fewer places would warn is refused. It is used from the next start. If it breaks, the one before it serves, or the one inside the app.',
    ],
    drawing: {
      about: 'Description and signature are received and checked, the files are received and their SHA-256 checked, and put into a new folder. start.sh tries it: if it draws it becomes the version in use, if not the one before comes back',
      height: 440,
      boxes: [
        [L, 6, ALL, 52, '', 'stable.json and signature', 'once a day, and when you ask'],
        [L, 92, ALL, 52, '', 'Check', 'signature, number, handheld'],
        [L, 178, ALL, 52, '', 'Receive, once you press A', 'resumes; size and SHA-256'],
        [L, 264, ALL, 52, '', 'start.sh tries it', 'at most 2 starts, 90 s each'],
        [L, 350, W, 84, '', 'It draws', 'now in use; the old', 'one is kept'],
        [R, 350, W, 84, '', 'It does not', 'back to the old one,', 'and a word about it'],
      ],
      arrows: ja.update.drawing.arrows,
    },
  },
  runtime: {
    title: 'What it runs on',
    text: [
      'Python 3.14, pygame-ce, bleak and dbus-fast come as one squashfs image, which <code>KISEKI.sh</code> mounts read-only. The app does not depend on the Python of the system.',
      'SDL2 is the one of the system, because that one knows the display of the handheld.',
      'Every part is pinned by version and SHA-256 (<code>deploy/rocknix/runtime.py</code>). A version of the app names the image it runs on, so the large download comes again only when that changes.',
    ],
  },
  pc: {
    title: 'Try it on a computer',
    text: ['You need neither the handheld nor a car. With <a href="https://docs.astral.sh/uv/">uv</a> these commands run. The tests reach no network.'],
    commands: [
      ['The quick tests', ja.pc.commands[0][1]],
      ['The app in a window (arrows; Enter is A, Backspace is B, Tab is SELECT, W and E are L2 and R2)', ja.pc.commands[1][1]],
      ['The screens of this site, made again from invented drives', ja.pc.commands[2][1]],
    ],
    after: 'Without sensors the window shows no readings. For screens with values, use the third command.',
  },
  state: {
    title: 'Where it stands',
    text: ['It is built while being used in the author’s own car, and it is still rough.', 'It runs on one handheld and has been tried in one car. Most of the screen code sits in <code>drive_mode_ui.py</code> and <code>dm_display.py</code>, not neatly divided. The ghost has not been tried on a real circuit.'],
  },
  contribute: {
    title: 'Adding a function',
    text: (url) => [
      `KISEKI Drive Logger is open source. If you miss a function, you can add it. The code is on <a href="${url}">GitHub</a>.`,
      `<b>Propose it</b>: write in the <a href="${url}/issues">issues</a> what you want to do and what is in your way. For something large, talk about it before you build it.`,
      `<b>Send a change</b>: fork, make a branch, let the quick tests pass and open a pull request. If a screen changes, add a picture of it. More in <a href="${url}/blob/main/CONTRIBUTING.md">CONTRIBUTING.md</a>.`,
      '<b>Leave out</b>: real recordings, positions, number plates, device addresses and keys. Tests use made-up data. Functions that time or rank driving on public roads are not accepted.',
    ],
  },
};

export const design: Record<Lang, typeof ja> = { ja, en };
