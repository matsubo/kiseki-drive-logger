// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// Where the things that the app was tried with are sold: all links to shops stand here.

/**
 * Links to Amazon.co.jp, on the Japanese pages alone. They earn the author money: a page with them says so above the first one and at
 * each, as his agreement with Amazon demands. Switched off, no page names Amazon. Never write a price, a rating, or Amazon's words
 * and pictures beside them, and no price of another shop.
 * The tag is the author's own: a copy of this site must put in its own or switch the links off.
 */
export const amazon = {
  on: true,
  tag: 'zc33s-22',
  notice: '「広告」の付いたリンクは、アフィリエイトリンクです。<br />Amazonのアソシエイトとして、@suisupokun は適格販売により収入を得ています。',
};

type Gear = {
  id: 'handheld' | 'gps' | 'obd'; name: string; ja: string; en: string;
  /** Only of exactly this product, looked up on its page at Amazon; words before the link, and which kind it is. */
  asin?: string; words?: string; kind?: string;
};
export const gear: Gear[] = [
  {
    id: 'handheld', name: 'Anbernic RG40XX H', ja: 'https://jp.anbernic.com/products/rg40xx-h', en: 'https://anbernic.com/products/rg40xx-h',
    asin: 'B0D9BLH3JK', words: '<b>作者が買ったのは、これです。</b>', kind: '（黒、64GB）',
  },
  { id: 'gps', name: 'RaceBox Micro', ja: 'https://www.racebox.pro/products/racebox-micro', en: 'https://www.racebox.pro/products/racebox-micro' },
  { id: 'obd', name: 'OBDLink MX+', ja: 'https://www.obdlink.com/products/obdlink-mxp/', en: 'https://www.obdlink.com/products/obdlink-mxp/', asin: 'B07JFRFJG6' }, // Model MX201, part 428101.
];

/** In a Japanese text: the link to a thing at Amazon with its label, as HTML; nothing if there is none. */
export const sold = (id: string) => {
  const one = gear.find((thing) => thing.id === id);
  return amazon.on && one?.asin
    ? `<span class="amazon">${one.words ?? ''}<a href="https://www.amazon.co.jp/dp/${one.asin}?tag=${amazon.tag}" rel="sponsored nofollow noopener">Amazon で見る${one.kind ?? ''}</a> <small class="ad">広告</small></span>`
    : '';
};

/** The author's own posts about them, in Japanese. */
export const posts = {
  gps: 'https://zc33s.teraren.com/posts/racebox-micro/',
  case: 'https://zc33s.teraren.com/posts/racebox-micro-boxing/',
  obd: 'https://zc33s.teraren.com/posts/obdlink-mx-plus/',
};
