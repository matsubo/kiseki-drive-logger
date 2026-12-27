// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// Every page of the site: what search engines and links to it show, and the day its words last changed. The sitemap
// and llms.txt are made from this list; check.ts compares it with the pages that are built.
import cards from './cards.json';
import { published } from './release';
import type { Lang } from './text';

type Head = { title: string; description: string };
type PageOf = { path: string; updated: string; ja: Head; en: Head };

export const pages: PageOf[] = [
  {
    path: '', updated: '2026-12-27',
    ja: { title: 'RG40XX H で動く車のデータロガー・ラップタイマー・追加メーター', description: 'KISEKI Drive Logger は、携帯ゲーム機 Anbernic RG40XX H（ROCKNIX）で動く無料のアプリ。RaceBox Micro と OBDLink MX+ につなぎ、計器、走行の記録、ラップ計測ができます。' },
    en: { title: 'RG40XX H drive logger, lap timer and car gauges', description: 'KISEKI Drive Logger is a free app for the Anbernic RG40XX H handheld with ROCKNIX. With a RaceBox Micro and an OBDLink MX+ it shows gauges, records drives and times laps.' },
  },
  {
    path: 'start/', updated: '2026-12-27',
    ja: { title: '始め方：必要なもの、対応機種、最初の記録まで', description: '何も持っていない人のための案内。RG40XX H、ROCKNIX、RaceBox Micro、OBDLink MX+ のどれが要るか、動く機種と動かない機種の表、買ってから最初に記録するまでの手順。' },
    en: { title: 'Get started: what to buy, compatibility, first drive', description: 'For somebody who owns nothing yet: which of RG40XX H, ROCKNIX, RaceBox Micro and OBDLink MX+ you need, tables of what works and what does not, and the way to your first recording.' },
  },
  {
    path: 'features/', updated: '2026-12-26',
    ja: { title: '全機能の一覧：計器、OBD2 グラフ、ラップタイマー、記録', description: 'KISEKI Drive Logger の全機能を短く並べた一覧。計器とグラフ、オービスの通知、サーキットのラップ計測、走行の記録と統計、KISEKI Web への送信、設定。' },
    en: { title: 'All functions: gauges, OBD2 graphs, lap timer, logbook', description: 'Every function of KISEKI Drive Logger in a few words: gauges and graphs, warnings, lap timing on circuits, recording and statistics, sending to KISEKI Web, and settings.' },
  },
  {
    path: 'features/drive/', updated: '2026-12-26',
    ja: { title: '追加メーターとブースト計：速度、回転数、水温のグラフ', description: 'ゲーム機を車の追加メーターに。速度、回転数、ギア、ブースト計、シフト灯、G、水温などの 6 つのグラフ、温度の警告、オービスの通知、峠の地図。実際の画面で説明します。' },
    en: { title: 'Car gauges: speed, rpm, boost gauge and OBD2 graphs', description: 'The handheld as extra gauges for your car: speed, engine speed, gear, boost gauge, shift light, G-forces, six live graphs, heat warnings and maps of roads in Japan, shown with real screens.' },
  },
  {
    path: 'features/circuit/', updated: '2026-12-26',
    ja: { title: 'サーキットの GPS ラップタイマー：区間、ゴースト、0-100', description: 'クローズドコース用の GPS ラップタイマー。計測線を通ると自動で始まり、一番速い周との差と 3 つの区間を表示。国内のサーキットを収録。ゴースト、0-100 km/h、ブレーキの距離も。' },
    en: { title: 'GPS lap timer for circuits: sectors, ghost, 0-100 km/h', description: 'A GPS lap timer for closed courses that starts by itself, shows the difference to your best lap and three sectors, and times 0-100 km/h and braking. Circuits in Japan are built in.' },
  },
  {
    path: 'features/record/', updated: '2026-12-26',
    ja: { title: '走行データロガー：CSV と VBO で記録し、統計で振り返る', description: '走行を SD カードに CSV と VBO で残すデータロガー。2 つのボタンで開始、電源が切れても失うのは最後の約 5 秒。日、週、月、年の統計と走行の一覧。アカウントは要りません。' },
    en: { title: 'Drive data logger: CSV and VBO files, statistics', description: 'A data logger that keeps drives on the SD card as CSV and VBO files. Two buttons start it, a power cut costs about five seconds, and statistics cover day, week, month and year. No account.' },
  },
  {
    path: 'features/send/', updated: '2026-12-26',
    ja: { title: 'KISEKI Web への送信：送る内容は自分で選ぶ', description: '走行を地図やパソコンで見たい時だけ、KISEKI Web に送れます。要約か詳細か、位置と日時を入れるかは自分で選びます。はじめは何も送りません。QR コードでつなぎます。' },
    en: { title: 'Sending drives to KISEKI Web: you choose what goes', description: 'Send drives to KISEKI Web only if you want to see them on a map or a computer. You choose a summary or details, with or without position and date. At first nothing is sent.' },
  },
  {
    path: 'features/settings/', updated: '2026-12-26',
    ja: { title: '設定：RaceBox と OBD2 の登録、衛星、警告の温度', description: 'RaceBox Micro と OBDLink MX+ の登録、衛星の受信状態、車が OBD2 で出す値の一覧、記録の頻度、警告の温度、シフト灯。すべて本体のボタンだけで設定できます。' },
    en: { title: 'Settings: pair RaceBox and OBD2, satellites, warnings', description: 'Pair a RaceBox Micro and an OBDLink MX+, check the satellites, read the list of what the car reports over OBD2, and set recording rate, warning temperatures and shift light.' },
  },
  {
    path: 'install/', updated: '2026-12-26',
    ja: { title: 'ROCKNIX への入れ方：Wi-Fi、microSD、SSH、PortMaster', description: 'KISEKI Drive Logger を RG40XX H の ROCKNIX に手で入れる手順。共有フォルダー、microSD、SSH、PortMaster の 4 つの方法、PORTS に出ない時の直し方、更新、消し方。' },
    en: { title: 'Install on ROCKNIX by hand: Wi-Fi, microSD, SSH', description: 'Step by step: put KISEKI Drive Logger on an RG40XX H with ROCKNIX by shared folder, microSD card, SSH or PortMaster. Also what to do if it is not in PORTS, updating and removing.' },
  },
  {
    path: 'changes/', updated: '2026-12-27',
    ja: { title: '変更履歴：版ごとに変わったこと', description: 'KISEKI Drive Logger の変更履歴。すべての版の番号、日付、変わったことを、新しい順に並べています。更新は本体の画面からできます。' },
    en: { title: 'Changes in every version', description: 'The history of KISEKI Drive Logger: the number, the date and the changes of every version, newest first. The app updates itself from its own screen when you ask it to.' },
  },
  {
    path: 'design/', updated: '2026-12-27',
    ja: { title: 'しくみ：Python と pygame のデータロガーの中身', description: 'RaceBox の BLE と OBD2 の値が、画面と CSV に届くまで。スレッド、電源が切れた時の復元、署名付きの更新、画面やコースを足す時に触る所を、図で説明します。' },
    en: { title: 'How it works: inside a Python and pygame data logger', description: 'How readings from RaceBox over BLE and from OBD2 reach the screen and the CSV files: threads, recovery after a power cut, signed updates, and where to add a panel or a course, with diagrams.' },
  },
  {
    path: 'help/', updated: '2026-12-27',
    ja: { title: 'よくある質問：対応機種、OBD なし、起動しない時', description: 'どのゲーム機で動くか、OBD やネットワークなしで使えるか、RaceBox Mini や Knulli で動くか、無料か、スマホのアプリとの違い。起動しない時と、使う条件も。' },
    en: { title: 'Questions: handhelds, use without OBD, problems', description: 'Which handheld it runs on, whether it works without OBD or a network, with RaceBox Mini or on Knulli, what it costs, how it differs from a phone app, and what to do if it does not start.' },
  },
  {
    path: 'sources/', updated: '2026-12-27',
    ja: { title: 'LGPL の部品のソース', description: 'KISEKI Drive Logger を動かす部品に入っている、LGPL 2.1 のソフトウェア（pygame-ce など）のソースと、その作り方です。' },
    en: { title: 'Source of the LGPL parts', description: 'The source of the LGPL 2.1 software (pygame-ce and others) inside what KISEKI Drive Logger runs on, and how it was built.' },
  },
];

export const pageOf = (path: string) => {
  const page = pages.find((one) => one.path === path);
  if (!page) throw new Error(`No page ${path || '/'} in pages.ts`);
  return page;
};
export const languagesOf = (page: PageOf): [Lang, Head][] => [['ja', page.ja], ['en', page.en]];
/** The day it last changed: these pages also name the version that is out. */
export const dateOf = ({ path, updated }: PageOf) =>
  published && ['', 'install/', 'changes/', 'sources/'].includes(path) && published.date > updated ? published.date : updated;
/** The picture that a link to it shows, drawn by cards.py, and the line on it. */
export const cardOf = ({ path }: PageOf, lang: Lang) =>
  ({ file: `/og/${lang}-${path.slice(0, -1).replaceAll('/', '-') || 'home'}.jpg`, line: `KISEKI: ${cards[path as keyof typeof cards][lang]}` });
