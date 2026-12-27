// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// Where the things that the app was tried with are sold: all links to shops stand here.

/**
 * Cards of products at Amazon.co.jp, on the Japanese pages alone, one of each product on a page (components/Product.astro). They earn
 * the author money: a page with them says so above the first one and at each, as his agreement with Amazon demands. Switched off, no
 * page names Amazon. The pictures come from Amazon by products.ts, the names are our own. Never write a price, a rating or a text of
 * Amazon beside them: it wants none older than a day. No price of another shop either.
 * The tag is the author's own: a copy of this site must put in its own or switch the cards off.
 */
export const amazon = {
  on: true,
  tag: 'zc33s-22',
  notice: '「広告」の付いたリンクは、アフィリエイトリンクです。<br />Amazonのアソシエイトとして、@suisupokun は適格販売により収入を得ています。',
  /** Where its pictures lie: the one other place that the policy in deploy/site/nginx.conf lets a page load from. */
  pictures: 'https://m.media-amazon.com/',
};

type Gear = {
  id: 'handheld' | 'gps' | 'obd'; name: string; ja: string; en: string;
  /** Only of exactly this product, looked up on its page at Amazon; words above the card, and which kind it is. */
  asin?: string; words?: string; kind?: string;
};
export const gear: Gear[] = [
  {
    id: 'handheld', name: 'Anbernic RG40XX H', ja: 'https://jp.anbernic.com/products/rg40xx-h', en: 'https://anbernic.com/products/rg40xx-h',
    asin: 'B0D9BLH3JK', words: '作者が買ったのは、これです。', kind: '（黒、64GB）',
  },
  { id: 'gps', name: 'RaceBox Micro', ja: 'https://www.racebox.pro/products/racebox-micro', en: 'https://www.racebox.pro/products/racebox-micro' },
  { id: 'obd', name: 'OBDLink MX+', ja: 'https://www.obdlink.com/products/obdlink-mxp/', en: 'https://www.obdlink.com/products/obdlink-mxp/', asin: 'B07JFRFJG6' }, // Model MX201, part 428101.
];

/** The author's own posts about them, in Japanese. */
export const posts = {
  gps: 'https://zc33s.teraren.com/posts/racebox-micro/',
  case: 'https://zc33s.teraren.com/posts/racebox-micro-boxing/',
  obd: 'https://zc33s.teraren.com/posts/obdlink-mx-plus/',
};
