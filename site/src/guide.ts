// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// The words of the installation page, in both languages. The folders and what is refused come from the app (deploy/rocknix/port/KISEKI.sh,
// rocknix/dm_install.py, dm_update.py); the menus, shares and passwords from ROCKNIX 20261202 (its documentation, EmulationStation, smb.conf).
import { keys, labels, type Block, type Section } from './blocks';
import { published, targets } from './release';
import { text, type Lang } from './text';

const { device, os, os_from: from } = targets[0];
const sha = published ? published.app.sha256 : '<SHA-256>';
const MB = published ? Math.round(published.runtime.size / 1e6) : 24;
const tree = `roms/
└── ports/
    ├── KISEKI.sh
    └── kiseki/
        ├── files.sha256
        ├── rocknix/
        ├── src/
        └── …`;
const wrong = `roms/
└── ports/
    └── kiseki/
        ├── KISEKI.sh
        └── kiseki/`;
const copy = 'scp kiseki.zip root@192.168.1.23:/storage/roms/ports/';
const unpack = `ssh root@192.168.1.23
cd /storage/roms/ports
echo "${sha}  kiseki.zip" | sha256sum -c
unzip -o kiseki.zip && rm kiseki.zip
exit`;
const remove = `ssh root@192.168.1.23
rm -r /storage/roms/ports/KISEKI.sh /storage/roms/ports/kiseki
rm -r /storage/kiseki
exit`;
const macSum = 'shasum -a 256 ~/Downloads/kiseki.zip', winSum = 'Get-FileHash $HOME\\Downloads\\kiseki.zip', linuxSum = 'sha256sum ~/Downloads/kiseki.zip';

/** The download that only a handheld without Wi-Fi needs. */
const runtime = (lang: Lang): Block[] => published
  ? [`<a href="/v1/${published.runtime.url}" download="kiseki-runtime.squashfs">${text[lang].install.runtime}</a><br />${text[lang].install.about}`, `<code>SHA-256 ${published.runtime.sha256}</code>`]
  : [];

type Guide = { title: string; answer: string; before: string; sections: Section[] };

const ja: Guide = {
  title: '入れ方と更新',
  answer: `パソコンで ZIP を 1 つ受け取り、中の 2 つを ${device} にコピーして、起動します。無料で、アカウントは要りません。`,
  before: `先に、${os} をゲーム機に入れておきます。まだの人は、<a href="/start/#steps">始め方の手順 1</a> からどうぞ。`,
  sections: [
    {
      id: 'prepare', title: '手順 1：準備する',
      blocks: [
        'ゲーム機の画面で確かめます。',
        {
          steps: [
            [`${keys('START')} を押し、${keys('SYSTEM SETTINGS', 'INFORMATION')} を開きます。`],
            [`${keys('VERSION')} を見ます。`, `${from} 以降が要ります。古ければ、同じ ${keys('SYSTEM SETTINGS')} の ${keys('START UPDATE')} で更新します。`],
            [`${keys('DISK SPACE')} を見ます。`, '空きが 200 MB あれば足ります。後の更新にも、このくらいの空きが要ります。'],
            [`${keys('START', 'NETWORK SETTINGS')} を開き、${keys('ENABLE WI-FI')} をオンにします。`],
            [`${keys('WI-FI NETWORKS')} から、自分の Wi-Fi を選びます。`],
            [`上に出た ${keys('IP ADDRESS')} を書き留めます。`, '192.168.1.23 のような番号です。手順 3 の「Wi-Fi でコピーする」で使います。'],
            ['電池を充電しておきます。', '途中で切れないようにするためです。'],
          ],
        },
        {
          more: '本体の画面が日本語の時', id: 'words',
          blocks: [
            `${os} のメニューは、はじめは英語です。日本語にしている時は、次のように読み替えてください。`,
            {
              head: ['英語', '日本語', 'どこ'],
              rows: [
                ['NETWORK SETTINGS', 'ネットワーク設定', 'START のメニュー'], ['SYSTEM SETTINGS', 'システム 設定', 'START のメニュー'],
                ['GAME SETTINGS', 'ゲーム(エミュレータ)設定', 'START のメニュー'], ['UPDATE GAMELISTS', 'ゲームリストを更新', 'GAME SETTINGS の中'],
                ['INFORMATION', '情報', 'SYSTEM SETTINGS の中'], ['SECURITY、ROOT PASSWORD', 'セキュリティ、ルートパスワード', 'SYSTEM SETTINGS の中'],
              ],
            },
          ],
        },
        {
          more: 'カードが 1 枚の時と 2 枚の時', id: 'cards',
          blocks: [
            'Wi-Fi と SSH で入れる時は、気にしなくてかまいません。',
            `${os} がゲームを探す場所は、いつも <code>/storage/roms</code> です。2 枚目のカード（TF2）があれば TF2 の <code>roms</code>、なければ TF1 の <code>roms</code> が、そこに見えます。`,
            {
              head: ['カード', 'KISEKI を入れる所'],
              rows: [
                ['TF1 だけ', '<code>/storage/roms/ports</code>（実体は <code>/storage/games-internal/roms/ports</code>）'],
                ['TF1 と TF2', '<code>/storage/roms/ports</code>（実体は <code>/storage/games-external/roms/ports</code>、カードでは <code>roms/ports</code>）'],
              ],
            },
            '後から TF2 を足すと、TF1 の PORTS は見えなくなります。その時は、TF2 の <code>roms/ports</code> にも同じものを入れてください。設定と走行の記録は残ります。',
          ],
        },
      ],
    },
    {
      id: 'unzip', title: '手順 2：ZIP を展開する',
      blocks: [
        'パソコンで行います。SSH か PortMaster で入れる時は、展開しません。',
        { heading: 'Windows' },
        {
          steps: [
            ['<code>kiseki.zip</code> を右クリックして、「すべて展開」を選びます。'],
            ['できた <code>kiseki</code> フォルダーを開きます。', '中に <code>KISEKI.sh</code> と、もう 1 つの <code>kiseki</code> があります。使うのは、この中の 2 つです。'],
          ],
        },
        { heading: 'macOS' },
        'Safari は、受け取った ZIP を自動で展開することがあります。「ダウンロード」に <code>kiseki</code> フォルダーだけがあれば、もう展開されています。その中の 2 つを使います。',
        `Mac がコピーの時に作る <code>._</code> で始まるファイルは、アプリは使いません。本体の TOOLS の ${keys('Remove ._ Files')} で消せます。`,
        { heading: 'Linux' },
        { code: 'unzip kiseki.zip -d kiseki-app\nls kiseki-app' },
        { heading: '本体に入れた後の形', id: 'tree' },
        { about: '正しい形です。', code: tree },
        { about: '間違った形です。外側のフォルダーごと入れると、動きません。', code: wrong },
        '実行の許可（<code>chmod +x</code>）は要りません。ROCKNIX が起動の時に付けます。',
      ],
    },
    {
      id: 'samba', title: '手順 3：Wi-Fi でコピーする',
      blocks: [
        '本体の共有フォルダーを使います。はじめての人に向いた方法です。パソコンと本体を、同じ Wi-Fi につないでおきます。microSD や SSH を使う方法は、<a href="#which">ほかの入れ方</a>にあります。',
        {
          steps: [
            [`本体で ${keys('START', 'NETWORK SETTINGS')} を開き、${keys('ENABLE SAMBA')} をオンにします。`],
            [`${keys('B')} で設定を閉じます。`, '閉じた時に有効になります。'],
            ['パソコンで、本体の共有フォルダーを開きます。192.168.1.23 は、書き留めた番号に変えてください。', 'Windows：エクスプローラーの上の欄に <code>\\\\192.168.1.23</code><br />macOS：Finder で ⌘K を押し、<code>smb://192.168.1.23</code><br />Linux：ファイルの画面の場所の欄に <code>smb://192.168.1.23</code>'],
            ['名前とパスワードを聞かれたら、入れます。', `名前は <code>root</code>、パスワードは本体の ${keys('SYSTEM SETTINGS', 'SECURITY', 'ROOT PASSWORD')} にあります。`],
            ['<code>games-roms</code> の中の <code>ports</code> を開きます。', 'なければ、小文字で <code>ports</code> を作ります。'],
            ['展開した中の <code>KISEKI.sh</code> と <code>kiseki</code> フォルダーを、両方コピーします。'],
            [`コピーが終わったら、${keys('ENABLE SAMBA')} をオフに戻します。`],
          ],
        },
        { note: 'パスワードは、<a href="https://rocknix.org/play/add-games/">ROCKNIX の説明</a>では、はじめは <code>rocknix</code> です。だれでも知っている言葉なので、使い終わったら Samba と SSH をオフにし、家の外の Wi-Fi ではオンにしないでください。' },
        'Windows のネットワークの一覧に本体が出なくても、番号を直接入れれば開けます。',
      ],
    },
    {
      id: 'first', title: '手順 4：起動する',
      blocks: [
        {
          steps: [
            [`${keys('START', 'GAME SETTINGS', 'UPDATE GAMELISTS')} を選びます。`, '本体を再起動してもかまいません。'],
            [`${os} の一覧で PORTS を開き、KISEKI を選んで ${keys('A')} を押します。`],
            ['「部品を受け取っています」と出たら、電源を切らずに待ちます。', `約 ${MB} MB を 1 回だけ受け取ります。時間は Wi-Fi の速さしだいです。`, 'start-install', '「アプリを動かすための部品を受け取っています。約 25 MB・1 回だけです」と出た画面'],
            ['計器の画面が出たら、終わりです。', '機器をつなぐまで、数字は出ません。次からは、すぐに起動します。', 'dash', '速度、回転数、ギア、水温、電圧の計器の画面'],
          ],
        },
        'この後は、<a href="/start/#pair">GPS と OBD の機器を登録</a>します。',
        { heading: '「ネットワークにつながりません」と出た時' },
        { screen: 'start-network', alt: '「ネットワークにつながりません。Wi-Fi につないでから、もう一度起動してください」と出た画面', text: 'Wi-Fi がない時の画面です。20 秒で閉じます。Wi-Fi につないで、もう一度起動します。' },
        { heading: 'もっと知りたい時' },
        `入った版は、アプリの ${keys('設定', '情報', 'バージョン')} で確かめられます。`,
        {
          more: '電源を入れたら、すぐに KISEKI を出す', id: 'boot',
          blocks: [
            `これは ${os} の機能です。`,
            {
              steps: [
                [`PORTS で KISEKI を選んだまま、${keys('X')} を押します。`],
                [`${keys('ADVANCED GAME OPTIONS')} の ${keys('LAUNCH THIS GAME AT STARTUP')}（起動時にこのゲームを開始する）をオンにします。`, 'アプリを消す前に、オフに戻してください。'],
              ],
            },
          ],
        },
      ],
    },
    {
      id: 'which', title: 'ほかの入れ方',
      blocks: [
        'どの方法でも、入る場所は同じです。',
        {
          more: 'microSD をパソコンに差して入れる', id: 'card',
          blocks: [
            'ゲーム用の 2 枚目のカード（TF2）がある時だけ使えます。カードリーダーが要ります。',
            { note: 'Windows が TF1 を「フォーマットしますか」と聞いてきたら、必ず「キャンセル」を選んでください。フォーマットすると、OS も記録も消えます。' },
            {
              steps: [
                ['本体に TF2 を入れて、1 回起動します。', '<code>roms</code> フォルダーが自動でできます。'],
                ['本体の電源を切ってから、TF2 を抜きます。'],
                ['パソコンに差し、<code>roms</code> の中の <code>ports</code> を開きます。', 'なければ、小文字で <code>ports</code> を作ります。'],
                ['展開した中の <code>KISEKI.sh</code> と <code>kiseki</code> フォルダーを、両方コピーします。'],
                ['パソコンで「取り出し」をしてから、カードを抜きます。'],
                ['本体に戻して、電源を入れます。'],
              ],
            },
            '次は、<a href="#first">PORTS に出して、起動する</a>。',
            { heading: 'パソコンで読めるカード' },
            {
              head: ['カード', 'Windows と macOS', 'Linux'],
              rows: [
                ['TF1（OS のカード）', '読めません。OS の部分は Ext4 という形式です', '読めます。<code>games-internal/roms/ports</code>'],
                ['TF2（exFAT、FAT32）', '読めます。<code>roms/ports</code>', '読めます。<code>roms/ports</code>'],
                ['TF2（Ext4）', '読めません', '読めます。<code>roms/ports</code>'],
              ],
            },
          ],
        },
        {
          more: 'SSH と scp で入れる', id: 'ssh',
          blocks: [
            'ターミナルに慣れた人に向いています。パソコンと本体を、同じ Wi-Fi につないでおきます。Windows 10 以降の PowerShell、macOS のターミナル、Linux で同じに使えます。',
            '下の命令の <code>192.168.1.23</code> は、自分の本体の番号に変えてください。',
            {
              steps: [
                [`本体で ${keys('START', 'NETWORK SETTINGS')} を開き、${keys('ENABLE SSH')} をオンにします。`],
                [`${keys('IP ADDRESS')} を書き留めて、設定を閉じます。`],
                ['ZIP を受け取ったフォルダーで、ZIP を本体に送ります。', `パスワードは ${keys('SYSTEM SETTINGS', 'SECURITY', 'ROOT PASSWORD')} にあります。<pre tabindex="0"><code>${copy}</code></pre>`],
                ['本体に入り、壊れていないか確かめて、展開します。', `3 行目で <code>OK</code> と出なければ、受け取り直してください。<pre tabindex="0"><code>${unpack.replaceAll('&', '&amp;')}</code></pre>`],
                [`${keys('ENABLE SSH')} をオフに戻します。`],
              ],
            },
            '次は、<a href="#first">PORTS に出して、起動する</a>。',
          ],
        },
        {
          more: 'PortMaster で入れる', id: 'portmaster',
          blocks: [
            'もう PortMaster を使っている人に向いています。PortMaster の一覧には、まだありません。決まったフォルダーに ZIP を置くと、PortMaster が入れてくれます。',
            {
              steps: [
                ['<code>ports</code> の中の <code>autoinstall</code> を開きます。', 'Wi-Fi の共有フォルダーか microSD を使います。なければ作ります。'],
                ['<code>kiseki.zip</code> を、展開せずにそのまま置きます。', 'Safari が展開してしまった時は、右クリックの「圧縮」で作り直さず、別のブラウザーで受け取ってください。'],
                ['本体の TOOLS から PortMaster を開きます。', '自動で入ります。'],
              ],
            },
            '次は、PORTS から <a href="#first">起動する</a>。',
          ],
        },
        {
          more: '本体を Wi-Fi につなげない時', id: 'offline',
          blocks: [
            `アプリを動かす部品（約 ${MB} MB）も、パソコンで受け取ります。`,
            ...runtime('ja'),
            {
              head: ['入れ方', '部品を置く所'],
              rows: [['手で入れる', '<code>ports/kiseki</code> の中'], ['PortMaster', 'ZIP と同じ <code>autoinstall</code>']],
            },
            '名前は変えてもかまいません。初めて起動した時に、アプリが中身を確かめて使います。',
          ],
        },
      ],
    },
    {
      id: 'problems', title: 'うまくいかない時',
      blocks: [
        '画面に見えるものから、直し方を探せます。',
        {
          more: '見えるものから探す', id: 'trouble',
          blocks: [
            {
              head: ['見えるもの', '理由', 'すること'],
              rows: [
                ['PORTS に KISEKI がない', '一覧が古い、または場所が違う', `${keys('UPDATE GAMELISTS')} を選ぶ。だめなら <a href="#tree">正しい形</a>と比べる。TF2 がある時は、TF2 に入れる`],
                ['KISEKI を選んでも、すぐ一覧に戻る', '<code>KISEKI.sh</code> の横に <code>kiseki</code> フォルダーがない', '2 つとも、同じ <code>ports</code> の中に入れる'],
                ['「ネットワークにつながりません」', '部品を受け取れない', 'Wi-Fi につないで、もう一度起動する。または <a href="#offline">部品を手で置く</a>'],
                ['「入れられませんでした」。install.log に「この版は、この本体では使えません」', `${device} か ${os} ではない`, `<a href="/start/#compatibility">動くもの</a>を確かめる`],
                ['同じ画面。install.log に「本体の OS を更新してから入れてください」', `${os} が ${from} より古い`, `${keys('SYSTEM SETTINGS', 'START UPDATE')}`],
                ['同じ画面。install.log に「本体の空きが足りません」', 'カードがいっぱい', '空きを 200 MB 作り、もう一度起動する'],
                ['同じ画面。install.log に「受け取ったファイルが壊れています」や <code>Broken</code>', 'コピーが途中で切れた、ZIP が壊れた', 'ZIP を受け取り直し、2 つとも上書きでコピーする'],
                ['「起動できませんでした」', '起動の途中の問題。理由が画面に出ます', '同じ ZIP をもう一度コピーして起動する。壊れた所だけを直します'],
                ['黒い画面のまま、または文字が出ない', '起動の途中で止まった', `1〜2 分待つ。戻らなければ ${keys('L1')}＋${keys('SELECT')}＋${keys('START')} で終わらせ、app.log を見る`],
              ],
            },
            { heading: '記録の場所' },
            {
              head: ['記録', '本体の中', '共有フォルダーでは'],
              rows: [
                ['install.log（入れる時）', '<code>ports/kiseki/install.log</code>', '<code>games-roms</code> の中'],
                ['app.log（起動した後）', '<code>/storage/.config/kiseki/logs/app.log</code>', '<code>config</code> の中'],
              ],
            },
          ],
        },
        {
          more: 'ZIP が壊れていないか確かめる', id: 'checksum',
          blocks: [
            '下の命令の答えが、この SHA-256 と同じ文字になれば、正しいファイルです。Windows では大文字で出ますが、同じです。',
            { code: sha },
            { about: 'Windows（PowerShell）', code: winSum }, { about: 'macOS', code: macSum }, { about: 'Linux', code: linuxSum },
          ],
        },
        '直らない時は、<a href="/help/#report">知らせ方</a>を見てください。',
      ],
    },
    {
      id: 'update', title: '更新する',
      blocks: [
        '本体の画面からできます。走行の記録と設定は、そのまま残ります。',
        {
          steps: [
            ['車を止め、記録を終えます。'],
            [`${keys('設定', '情報', 'アプリの更新')} を開きます。`, '', 'update', 'アプリの更新の画面。今の版、新しい版と、変わったこと'],
            [`${keys('A')} を押して、新しい版を確かめます。`],
            [`もう一度 ${keys('A')} を押して、入れます。`, `${keys('X')} で 1 つ前の版に戻せます。`],
          ],
        },
        '新しい版が勝手に入ることはありません。入れるのは、署名を確かめられた版だけです。新しい版を確かめる時に、本体は自分の番号も、版も、走行も送りません。同じ時に、オービスと公道の新しいデータがあれば KISEKI Web から受け取り、次の起動から使います。',
        {
          more: '新しい ZIP で、手で更新する', id: 'again',
          blocks: [
            '本体を Wi-Fi につなげない時は、新しい ZIP を同じ方法で上書きして、PORTS から起動します。',
            '今の版より新しい時だけ、入れ替わります。古い ZIP を置いても、古い版には戻りません。設定と走行の記録は、そのままです。',
          ],
        },
      ],
    },
    {
      id: 'remove', title: 'アプリを消す',
      blocks: [
        '走行の記録と設定は残ります。',
        {
          steps: [
            ['<a href="#boot">電源を入れたらすぐに出す設定</a>をオンにしていたら、オフに戻します。'],
            [`${keys('START')} でアプリを終わります。`],
            ['<code>ports</code> の <code>KISEKI.sh</code> と <code>kiseki</code> を消します。'],
            [`${keys('UPDATE GAMELISTS')} を選びます。`, 'これでメニューから消えます。'],
          ],
        },
        { heading: 'アプリの本体も消す' },
        { about: '<code>/storage/kiseki</code> は共有フォルダーからは見えないので、SSH を使います。次の命令は、<code>ports</code> の中の 2 つと、アプリの本体を消します。走行の記録と設定は消えません。', code: remove },
        { heading: '残るもの' },
        { note: '走行の記録は、消すと元に戻せません。先にパソコンにコピーしてください。' },
        {
          head: ['残るもの', '場所', '消すと'],
          rows: [
            ['走行の記録', 'カードの <code>drive-logs</code>（TF2 は <code>/storage/games-external/drive-logs</code>、TF1 は <code>/storage/drive-logs</code>）', '元に戻せません'],
            ['設定と、KISEKI Web とのつながり', '<code>/storage/.config/kiseki</code>', '機器の登録からやり直しになります'],
          ],
        },
      ],
    },
  ],
};

const en: Guide = {
  title: 'Install and update',
  answer: `Download one ZIP on a computer, copy the two things in it to the ${device}, and start it. It is free and needs no account.`,
  before: `The handheld needs ${os} first. If yours does not have it yet, begin with <a href="/en/start/#steps">step 1 of getting started</a>.`,
  sections: [
    {
      id: 'prepare', title: 'Step 1: Get ready',
      blocks: [
        'You check this on the screen of the handheld.',
        {
          steps: [
            [`Press ${keys('START')} and open ${keys('SYSTEM SETTINGS', 'INFORMATION')}.`],
            [`Read ${keys('VERSION')}.`, `It must be ${from} or later. If it is older, use ${keys('START UPDATE')} in the same ${keys('SYSTEM SETTINGS')}.`],
            [`Read ${keys('DISK SPACE')}.`, '200 MB is enough. Later updates want about that much too.'],
            [`Open ${keys('START', 'NETWORK SETTINGS')} and turn on ${keys('ENABLE WI-FI')}.`],
            [`Choose your Wi-Fi under ${keys('WI-FI NETWORKS')}.`],
            [`Write down the ${keys('IP ADDRESS')} at the top.`, 'It is a number such as 192.168.1.23. You need it in step 3, to copy over Wi-Fi.'],
            ['Charge the battery.', 'So that it does not run out half-way.'],
          ],
        },
        {
          more: 'Japanese labels on this page', id: 'words',
          blocks: [
            `The menus of ${os} are in English at first; this page names them as you see them there. The app itself is in Japanese only. These are its labels that you meet on this page.`,
            {
              head: ['Japanese', 'Meaning', 'Where'],
              rows: [
                ['<span lang="ja">設定</span>', 'Settings', 'Press Y in the app'], ['<span lang="ja">情報</span>', 'Info', 'The last group of the settings'],
                ['<span lang="ja">アプリの更新</span>', 'App update', 'Under Info'], ['<span lang="ja">バージョン</span>', 'Version', 'Under Info'],
                ['<span lang="ja">接続機器</span>', 'Devices', 'The second group of the settings'], ['<span lang="ja">入れられませんでした</span>', 'It could not be installed', 'When the first start fails'],
              ],
            },
          ],
        },
        {
          more: 'With one card and with two', id: 'cards',
          blocks: [
            'Over Wi-Fi and SSH you need not care about this.',
            `${os} always looks for games in <code>/storage/roms</code>. With a second card (TF2) that is the <code>roms</code> of TF2, without one the <code>roms</code> of TF1.`,
            {
              head: ['Cards', 'Where KISEKI goes'],
              rows: [
                ['TF1 alone', '<code>/storage/roms/ports</code> (really <code>/storage/games-internal/roms/ports</code>)'],
                ['TF1 and TF2', '<code>/storage/roms/ports</code> (really <code>/storage/games-external/roms/ports</code>; on the card itself <code>roms/ports</code>)'],
              ],
            },
            'If you add a TF2 later, the PORTS of TF1 disappear from the menu. Put the same two things into <code>roms/ports</code> on TF2. Settings and drives stay.',
          ],
        },
      ],
    },
    {
      id: 'unzip', title: 'Step 2: Unpack the ZIP',
      blocks: [
        'You do this on the computer. For SSH and PortMaster, do not unpack it.',
        { heading: 'Windows' },
        {
          steps: [
            ['Right-click <code>kiseki.zip</code> and choose “Extract All”.'],
            ['Open the folder <code>kiseki</code> that you get.', 'In it are <code>KISEKI.sh</code> and another <code>kiseki</code>. Those two are what you need.'],
          ],
        },
        { heading: 'macOS' },
        'Safari may unpack a ZIP by itself. If Downloads holds only a folder <code>kiseki</code>, that has happened: use the two things inside it.',
        `The app ignores the files beginning with <code>._</code> that a Mac adds while copying. ${keys('Remove ._ Files')} under TOOLS on the handheld deletes them.`,
        { heading: 'Linux' },
        { code: 'unzip kiseki.zip -d kiseki-app\nls kiseki-app' },
        { heading: 'How it should look on the handheld', id: 'tree' },
        { about: 'Right.', code: tree },
        { about: 'Wrong: the outer folder was copied too, and the app does not start.', code: wrong },
        'You need not make anything executable (<code>chmod +x</code>). ROCKNIX does that when it starts a port.',
      ],
    },
    {
      id: 'samba', title: 'Step 3: Copy it over Wi-Fi',
      blocks: [
        'This uses the shared folder of the handheld, and is the way for your first time. Computer and handheld must be on the same Wi-Fi. For a microSD card or SSH see <a href="#which">other ways to install</a>.',
        {
          steps: [
            [`On the handheld open ${keys('START', 'NETWORK SETTINGS')} and turn on ${keys('ENABLE SAMBA')}.`],
            [`Close the settings with ${keys('B')}.`, 'That is when it takes effect.'],
            ['On the computer open the shared folders of the handheld. Put the number you wrote down in place of 192.168.1.23.', 'Windows: type <code>\\\\192.168.1.23</code> into the address bar of Explorer<br />macOS: press ⌘K in Finder and type <code>smb://192.168.1.23</code><br />Linux: type <code>smb://192.168.1.23</code> into the location bar of your file manager'],
            ['If it asks who you are, enter name and password.', `The name is <code>root</code>. The password is on the handheld under ${keys('SYSTEM SETTINGS', 'SECURITY', 'ROOT PASSWORD')}.`],
            ['Open <code>games-roms</code> and in it <code>ports</code>.', 'If there is no <code>ports</code>, make it, in small letters.'],
            ['Copy both <code>KISEKI.sh</code> and the folder <code>kiseki</code> out of what you unpacked.'],
            [`When the copy is done, turn ${keys('ENABLE SAMBA')} off again.`],
          ],
        },
        { note: 'According to <a href="https://rocknix.org/play/add-games/">the ROCKNIX documentation</a> the password is <code>rocknix</code> at first. Everybody can know that, so turn Samba and SSH off after use, and never turn them on in a Wi-Fi that is not your own.' },
        'If Windows does not list the handheld under Network, typing its number still opens it.',
      ],
    },
    {
      id: 'first', title: 'Step 4: Start it',
      blocks: [
        {
          steps: [
            [`Choose ${keys('START', 'GAME SETTINGS', 'UPDATE GAMELISTS')}.`, 'Restarting the handheld does the same.'],
            [`In ${os} open PORTS, choose KISEKI and press ${keys('A')}.`],
            ['When it says in Japanese that it is downloading, wait and leave it switched on.', `It fetches about ${MB} MB, this one time. How long it takes depends on your Wi-Fi.`, 'start-install', 'The logo of KISEKI and a Japanese message: downloading, about 25 MB, please wait'],
            ['When you see the gauges, you are done.', 'The numbers stay empty until your devices are paired. From now on it starts at once.', 'dash', 'The gauges: speed, engine speed, gear, coolant and voltage'],
          ],
        },
        'Next you <a href="/en/start/#pair">pair the GPS and OBD devices</a>.',
        { heading: 'If it says that there is no network' },
        { screen: 'start-network', alt: 'The logo of KISEKI and a Japanese message: no network, connect to Wi-Fi and start again', text: 'You see this screen without Wi-Fi. It closes after 20 seconds. Connect to Wi-Fi and start it again.' },
        { heading: 'More to know' },
        `You find the version of the app under ${labels('設定', '情報', 'バージョン')} (Settings, Info, Version).`,
        {
          more: 'KISEKI as soon as you switch on', id: 'boot',
          blocks: [
            `This is a function of ${os}.`,
            {
              steps: [
                [`With KISEKI chosen in PORTS press ${keys('X')}.`],
                [`Open ${keys('ADVANCED GAME OPTIONS')} and turn on ${keys('LAUNCH THIS GAME AT STARTUP')}.`, 'Turn it off again before you remove the app.'],
              ],
            },
          ],
        },
      ],
    },
    {
      id: 'which', title: 'Other ways to install',
      blocks: [
        'All of them put the app in the same place.',
        {
          more: 'microSD card in a computer', id: 'card',
          blocks: [
            'This works only if you have a second card for games (TF2). You need a card reader.',
            { note: 'If Windows offers to format the TF1, always choose Cancel. Formatting would erase the system and your drives.' },
            {
              steps: [
                ['Put the TF2 into the handheld and start it once.', 'That makes the folder <code>roms</code>.'],
                ['Switch the handheld off, then take the TF2 out.'],
                ['In the computer open <code>roms</code>, then <code>ports</code>.', 'If there is no <code>ports</code>, make it, in small letters.'],
                ['Copy both <code>KISEKI.sh</code> and the folder <code>kiseki</code> out of what you unpacked.'],
                ['Eject the card on the computer, then pull it out.'],
                ['Put it back into the handheld and switch it on.'],
              ],
            },
            'Next: <a href="#first">find it in PORTS and start it</a>.',
            { heading: 'Which cards a computer can read' },
            {
              head: ['Card', 'Windows, macOS', 'Linux'],
              rows: [
                ['TF1 (the system)', 'No: that part is in the Ext4 format', 'Yes: <code>games-internal/roms/ports</code>'],
                ['TF2 (exFAT, FAT32)', 'Yes: <code>roms/ports</code>', 'Yes: <code>roms/ports</code>'],
                ['TF2 (Ext4)', 'No', 'Yes: <code>roms/ports</code>'],
              ],
            },
          ],
        },
        {
          more: 'SSH and scp', id: 'ssh',
          blocks: [
            'For you if you are at home in a terminal. Computer and handheld must be on the same Wi-Fi. The commands are the same in PowerShell on Windows 10 or later, in Terminal on macOS, and on Linux.',
            'Put the address of your handheld in place of <code>192.168.1.23</code>.',
            {
              steps: [
                [`On the handheld open ${keys('START', 'NETWORK SETTINGS')} and turn on ${keys('ENABLE SSH')}.`],
                [`Write down the ${keys('IP ADDRESS')} and close the settings.`],
                ['In the folder with the ZIP, send it to the handheld.', `The password is under ${keys('SYSTEM SETTINGS', 'SECURITY', 'ROOT PASSWORD')}.<pre tabindex="0"><code>${copy}</code></pre>`],
                ['Log in, check that the file is whole, and unpack it.', `If the third line does not answer <code>OK</code>, download the ZIP again.<pre tabindex="0"><code>${unpack.replaceAll('&', '&amp;')}</code></pre>`],
                [`Turn ${keys('ENABLE SSH')} off again.`],
              ],
            },
            'Next: <a href="#first">find it in PORTS and start it</a>.',
          ],
        },
        {
          more: 'PortMaster', id: 'portmaster',
          blocks: [
            'For you if you use PortMaster already. The app is not in the list of PortMaster yet. But PortMaster installs any ZIP it finds in a certain folder.',
            {
              steps: [
                ['Open <code>autoinstall</code> in <code>ports</code>.', 'Use the shared folder or the microSD card. If there is no <code>autoinstall</code>, make it.'],
                ['Put <code>kiseki.zip</code> there without unpacking it.', 'If Safari has unpacked it, do not compress it again; download it with another browser.'],
                ['Open PortMaster under TOOLS on the handheld.', 'It installs the ZIP by itself.'],
              ],
            },
            'Next: <a href="#first">start it</a> from PORTS.',
          ],
        },
        {
          more: 'If the handheld has no Wi-Fi', id: 'offline',
          blocks: [
            `Download what the app runs on (about ${MB} MB) with the computer as well.`,
            ...runtime('en'),
            {
              head: ['Way', 'Where that file goes'],
              rows: [['By hand', 'Into <code>ports/kiseki</code>'], ['PortMaster', 'Into <code>autoinstall</code>, beside the ZIP']],
            },
            'Its name does not matter. At the first start the app checks it and uses it.',
          ],
        },
      ],
    },
    {
      id: 'problems', title: 'If something goes wrong',
      blocks: [
        'Go by what you see on the screen.',
        {
          more: 'Find it by what you see', id: 'trouble',
          blocks: [
            {
              head: ['You see', 'Reason', 'What to do'],
              rows: [
                ['No KISEKI in PORTS', 'The list is old, or the files are in the wrong place', `Choose ${keys('UPDATE GAMELISTS')}. If that does not help, compare with <a href="#tree">how it should look</a>. If you have a TF2, they belong there`],
                ['KISEKI falls back to the list at once', 'The folder <code>kiseki</code> is not beside <code>KISEKI.sh</code>', 'Put both into the same <code>ports</code>'],
                ['<span lang="ja">「ネットワークにつながりません」</span> (no network)', 'The download failed', 'Connect to Wi-Fi and start it again, or <a href="#offline">put the file there by hand</a>'],
                ['<span lang="ja">「入れられませんでした」</span> (could not be installed); install.log says <span lang="ja">「この版は、この本体では使えません」</span>', `Not an ${device}, or not ${os}`, 'See <a href="/en/start/#compatibility">what works</a>'],
                ['The same screen; install.log says <span lang="ja">「本体の OS を更新してから入れてください」</span>', `${os} is older than ${from}`, `${keys('SYSTEM SETTINGS', 'START UPDATE')}`],
                ['The same screen; install.log says <span lang="ja">「本体の空きが足りません」</span>', 'The card is full', 'Free 200 MB and start it again'],
                ['The same screen; install.log says <span lang="ja">「受け取ったファイルが壊れています」</span> or <code>Broken</code>', 'The copy was cut off, or the ZIP is damaged', 'Download the ZIP again and copy both things over the old ones'],
                ['<span lang="ja">「起動できませんでした」</span> (could not start)', 'Something failed while starting; the screen gives the reason', 'Copy the same ZIP again and start it. Only what is damaged is replaced'],
                ['The screen stays black or empty', 'It stopped while starting', `Wait a minute or two. If nothing happens, end it with ${keys('L1')} + ${keys('SELECT')} + ${keys('START')} and read app.log`],
              ],
            },
            { heading: 'Where the logs are' },
            {
              head: ['Log, in Japanese', 'On the handheld', 'In the shared folders'],
              rows: [
                ['install.log (the installation)', '<code>ports/kiseki/install.log</code>', 'In <code>games-roms</code>'],
                ['app.log (the running app)', '<code>/storage/.config/kiseki/logs/app.log</code>', 'In <code>config</code>'],
              ],
            },
          ],
        },
        {
          more: 'Check that the ZIP is whole', id: 'checksum',
          blocks: [
            'The commands below must answer with this SHA-256. Windows prints it in capitals, which is the same.',
            { code: sha },
            { about: 'Windows (PowerShell)', code: winSum }, { about: 'macOS', code: macSum }, { about: 'Linux', code: linuxSum },
          ],
        },
        'If it still does not work, see <a href="/en/help/#report">how to report it</a>.',
      ],
    },
    {
      id: 'update', title: 'Update it',
      blocks: [
        'You do this on the handheld. Drives and settings stay as they are.',
        {
          steps: [
            ['Park the car and end the recording.'],
            [`Open ${labels('設定', '情報', 'アプリの更新')} (Settings, Info, Update).`, '', 'update', 'The update screen: the version in use, the new one and what it changes'],
            [`Press ${keys('A')} to check for a new version.`],
            [`Press ${keys('A')} again to install it.`, `${keys('X')} goes back to the version before.`],
          ],
        },
        'Nothing is installed without your press, and only versions with a valid signature. When it checks for one, the handheld sends no ID, no version and no drive. At the same time it receives new data on speed cameras and public roads from KISEKI Web, if there is any, and uses it from the next start.',
        {
          more: 'Update by hand with a newer ZIP', id: 'again',
          blocks: [
            'If the handheld has no Wi-Fi, copy a newer ZIP over the old files in the same way and start it from PORTS.',
            'It is taken only if it is newer than the version in use; an old ZIP never brings an old version back. Settings and drives stay as they are.',
          ],
        },
      ],
    },
    {
      id: 'remove', title: 'Remove the app',
      blocks: [
        'Drives and settings stay.',
        {
          steps: [
            ['If you turned on <a href="#boot">starting it at power-on</a>, turn that off.'],
            [`Quit the app with ${keys('START')}.`],
            ['Delete <code>KISEKI.sh</code> and <code>kiseki</code> in <code>ports</code>.'],
            [`Choose ${keys('UPDATE GAMELISTS')}.`, 'It is gone from the menu.'],
          ],
        },
        { heading: 'Delete the app itself as well' },
        { about: 'The shared folders do not show <code>/storage/kiseki</code>, so use SSH. These commands delete the two things in <code>ports</code> and the app itself. Drives and settings are not deleted.', code: remove },
        { heading: 'What stays' },
        { note: 'Drives that you delete cannot be brought back. Copy them to a computer first.' },
        {
          head: ['What stays', 'Where', 'If you delete it'],
          rows: [
            ['Your drives', '<code>drive-logs</code> on the card (<code>/storage/games-external/drive-logs</code> on TF2, <code>/storage/drive-logs</code> on TF1)', 'They cannot be brought back'],
            ['Settings and the link to KISEKI Web', '<code>/storage/.config/kiseki</code>', 'You start again with pairing the devices'],
          ],
        },
      ],
    },
  ],
};

export const guide: Record<Lang, Guide> = { ja, en };
