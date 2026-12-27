// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// Reads the built site (dist) as a visitor, a search engine and the browser's policy would, and fails on what does not hold:
//   bun run build && bun run verify
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { parse, type HTMLElement } from 'node-html-parser';
import sharp from 'sharp';
import { amazon, gear } from './src/gear';
import { repository } from './src/open';
import { dateOf, pages } from './src/pages';
import products from './src/products.json';
import { home } from './src/text';

const site = 'https://kiseki-linux.teraren.com', dist = `${import.meta.dirname}/dist/`;
const wrong: string[] = [];
const must = (ok: unknown, what: string) => { if (!ok) wrong.push(what); };
const files = new Set(readdirSync(dist, { recursive: true, encoding: 'utf8' }).filter((name) => name.includes('.')));
const read = (name: string) => readFileSync(dist + name, 'utf8');
const text = (node: HTMLElement) => node.text.replace(/\s+/g, ' ').trim();
const same = (a: Iterable<unknown>, b: Iterable<unknown>) => JSON.stringify([...a].sort()) === JSON.stringify([...b].sort());

// The pages that are built are those of pages.ts, each in both languages.
const built = new Map<string, HTMLElement>();
for (const file of files) if (file.endsWith('.html')) built.set(`/${file.replace(/index\.html$/, '')}`, parse(read(file)));
const listed = pages.flatMap(({ path }) => Object.values(home).map((root) => root + path));
must(same([...listed, '/404.html'], built.keys()), 'Pages differ from pages.ts');

// Every file has a type in the web server, which otherwise serves it as something to download.
const types = readFileSync(`${import.meta.dirname}/../deploy/site/nginx.conf`, 'utf8').match(/types \{([^}]*)\}/)![1];
for (const file of files) must(new RegExp(`\\b${file.split('.').pop()};`).test(types), `No type for ${file} in nginx.conf`);

const needed: Record<string, string[]> = {
  BreadcrumbList: ['itemListElement'], FAQPage: ['mainEntity', 'inLanguage'],
  SoftwareApplication: ['name', 'url', 'description', 'applicationCategory', 'operatingSystem', 'offers', 'author', 'image'],
  SoftwareSourceCode: ['name', 'codeRepository', 'author'],
};
const heads = new Set<string>();
for (const [path, page] of built) {
  const at = (what: string) => `${path}: ${what}`;
  const ids = page.querySelectorAll('[id]').map((node) => node.id);
  must(new Set(ids).size === ids.length, at('an id twice'));
  must(page.querySelectorAll('h1').length === 1, at('not one h1'));
  must(!page.querySelector('[style], style, script:not([type="application/ld+json"])'), at('inline style or script, which the policy forbids'));
  must(page.querySelectorAll('img').every((image) => image.getAttribute('alt') && image.getAttribute('width') && image.getAttribute('height')), at('a picture without words or size'));
  must(page.querySelectorAll('img').every((image) => image.getAttribute('decoding') === 'sync'), at('a picture that WebKit may leave blank'));
  must(page.querySelectorAll('.amazon-card img').every((image) => image.getAttribute('loading') === 'lazy' && image.getAttribute('src')!.startsWith(amazon.pictures)), at("a product's picture"));
  for (const node of page.querySelectorAll('[href], [src], [srcset]')) {
    const { href, src, srcset } = node.attributes;
    for (const link of [href, src, ...(srcset ?? '').split(',').map((one) => one.trim().split(' ')[0])]) {
      if (!link || link.startsWith('/v1/')) continue;
      const url = new URL(link, site + path);
      if (url.origin !== site) { must(node.tagName === 'IMG' && node.closest('.amazon-card') || href && ['A', 'LINK'].includes(node.tagName) && !/\bstylesheet\b/.test(node.getAttribute('rel') ?? ''), at(`loads ${link}`)); continue; }
      const to = built.get(url.pathname);
      must(to ?? files.has(url.pathname.slice(1)), at(`broken link ${link}`));
      if (to && url.hash) must(to.getElementById(url.hash.slice(1)), at(`no such place ${link}`));
    }
  }
  if (path === '/404.html') continue;
  const meta = (name: string) => page.querySelector(`meta[property="${name}"], meta[name="${name}"]`)?.getAttribute('content') ?? '';
  const title = text(page.querySelector('title')!), description = meta('description');
  must(title.length <= 75 && description.length >= 50 && description.length <= 220, at(`title of ${title.length} or description of ${description.length} letters`));
  must(!heads.has(title) && !heads.has(description), at('title or description of another page'));
  heads.add(title).add(description);
  must(page.querySelector('link[rel="canonical"]')?.getAttribute('href') === site + path && meta('og:url') === site + path, at('canonical'));
  must(files.has(`${path.slice(1)}index.md`), at('no Markdown copy'));
  const card = dist + new URL(meta('og:image')).pathname.slice(1), { width, height } = await sharp(card).metadata();
  must(width === 1200 && height === 630 && statSync(card).size < 300_000 && meta('og:image:alt'), at('its picture for links'));
  must(meta('og:image:alt').endsWith(`: ${text(page.querySelector('h1')!)}`), at('its picture for links has another title'));
  must(!heads.has(card), at('picture of another page'));
  heads.add(card);
  const seen = text(page.querySelector('body')!);
  for (const data of page.querySelectorAll('script[type="application/ld+json"]').map((node) => JSON.parse(node.rawText))) {
    must(data['@context'] === 'https://schema.org' && needed[data['@type']]?.every((key) => data[key]), at(`data of ${data['@type']}`));
    if (data['@type'] === 'BreadcrumbList') {
      const names = data.itemListElement.map((one: { name: string }) => one.name);
      must(same(names, page.querySelectorAll('.crumbs li').map(text)) && data.itemListElement.at(-1).item === site + path, at('breadcrumbs differ from the visible ones'));
      for (const { item } of data.itemListElement) must(built.has(new URL(item).pathname), at(`breadcrumb to ${item}`));
    }
    if (data['@type'] === 'FAQPage') for (const { name, acceptedAnswer } of data.mainEntity)
      must(seen.includes(name) && seen.includes(text(parse(acceptedAnswer.text))), at(`question not on the page: ${name}`));
  }
}

// Each screen on the home page has its choice, one is chosen, and there are the five that home.css knows.
for (const root of Object.values(home)) {
  const page = built.get(root)!, choices = page.querySelectorAll('.choose input[type="radio"]');
  must(choices.length === 5 && page.querySelectorAll('.viewer figure').length === 5 && choices.filter((one) => one.hasAttribute('checked')).length === 1, `${root}: choices and screens`);
  must(choices.every((one) => page.getElementById(one.getAttribute('aria-describedby')!)), `${root}: a choice without words`);
}

// What is set in the font of the site, as fonts.py has it. Letters that it lacks come from the reader's system: no reason to stop, but fonts.py should run again.
const display = 'h1, h2, h3, strong, label, .name, .button';
const parts = [...readFileSync(`${import.meta.dirname}/src/fonts.css`, 'utf8').matchAll(/fonts\/(\w+)\.woff2.*?unicode-range: ([^;]+);/g)]
  .map(([, name, points]) => ({ name, points: [...points.matchAll(/U\+([\dA-F]+)(?:-([\dA-F]+))?/g)].map(([, from, to]) => [parseInt(from, 16), parseInt(to ?? from, 16)]) }));
const lacks = (page: HTMLElement, names: string[]) => [...new Set(page.querySelectorAll(display).flatMap((node) => [...node.text.replace(/\s/g, '')]))]
  .filter((letter) => !parts.some(({ name, points }) => names.includes(name) && points.some(([from, to]) => letter.codePointAt(0)! >= from && letter.codePointAt(0)! <= to)));
const missing = new Set([...built.values()].flatMap((page) => lacks(page, parts.map(({ name }) => name))));
if (missing.size) console.warn(`Not in the fonts: ${[...missing].join('')}`);
const late = Object.values(home).flatMap((root) => lacks(built.get(root)!, ['latin', 'home']));
if (late.length) console.warn(`The home page loads another file of letters for: ${late.join('')}`);

// The cards of products at Amazon stand on Japanese pages alone, one of each, with tag, rel and label, below the notice; no other link leads there.
for (const [path, page] of built) {
  const cards = page.querySelectorAll('.amazon-card'), html = page.toString(), at = (what: string) => `${path}: ${what}`;
  const wanted = amazon.on && [home.ja, `${home.ja}start/`].includes(path) ? gear.flatMap(({ asin }) => (asin ? [`https://www.amazon.co.jp/dp/${asin}?tag=${amazon.tag}`] : [])) : [];
  must(same(page.querySelectorAll('a[href*="amazon."]').map((link) => link.getAttribute('href')), wanted) && cards.length === wanted.length, at('other links to Amazon than one card of each product'));
  must(!cards.length || page.querySelectorAll('main .ads').length === 1 && html.indexOf(amazon.notice.split('<')[0]) < html.indexOf('amazon-card'), at('cards without the notice above'));
  for (const card of cards) {
    const rel = card.querySelector('a')?.getAttribute('rel')?.split(' ') ?? [];
    must(['sponsored', 'nofollow', 'noopener'].every((word) => rel.includes(word)) && card.querySelector('a .amazon-card__kicker-tag')?.text === '広告', at('a card without rel or label'));
    must(gear.some(({ name, kind = '' }) => [card.querySelector('.amazon-card__title')?.text, card.querySelector('img')?.getAttribute('alt') ?? name + kind].every((said) => said === name + kind)), at('a card with another name than ours'));
    must(!card.querySelector('.amazon-card__readout, .amazon-card__rating') && !/[¥￥★]/.test(card.text), at('a card with a price or a rating'));
  }
}
must(Object.values(products).every((one) => same(Object.keys(one), ['imageUrl', 'fetchedAt'])), 'products.json holds more than it may');
must(readFileSync(`${import.meta.dirname}/../deploy/site/nginx.conf`, 'utf8').includes(`img-src 'self' ${amazon.pictures.slice(0, -1)};`), 'The policy in nginx.conf and the pictures of products');

// Both languages say the same: the same places and pieces, and nothing left in Japanese.
const pieces = ['h1', 'h2', 'h3', 'p', 'li', 'tr', 'td', 'dt', 'dd', 'pre', 'img', 'figure', 'svg text', 'a'];
for (const { path } of pages) {
  const [ja, en] = [home.ja, home.en].map((root) => built.get(root + path)!);
  ja.querySelectorAll('.ads, .product').forEach((node) => node.remove()); // They stand on the Japanese page alone.
  must(same(ja.querySelectorAll('[id]').map((node) => node.id), en.querySelectorAll('[id]').map((node) => node.id)), `${path}: other places in English`);
  for (const piece of pieces) {
    const [mine, theirs] = [ja, en].map((page) => page.querySelectorAll(piece));
    if (piece !== 'a') must(mine.length === theirs.length, `${path}: ${mine.length} ${piece} in Japanese, ${theirs.length} in English`);
  }
  en.querySelectorAll('[lang="ja"]:not(html)').forEach((node) => node.remove()); // The labels of the app. (The changes are its own words.)
  for (const node of en.querySelectorAll('title, meta[content], h1, h2, h3, p, li, td, th, dt, dd, text, figcaption, [alt], [aria-label]'))
    for (const said of [text(node), node.getAttribute('content'), node.getAttribute('alt'), node.getAttribute('aria-label')])
      must(path === 'changes/' || !/[ぁ-んァ-ヶ一-龥]/.test(said ?? ''), `${path}: not in English: ${said?.slice(0, 80)}`);
}

// The sitemap: exactly the pages, each naming both languages, as the pages themselves do.
const urls = [...read('sitemap.xml').matchAll(/<url><loc>([^<]+)<\/loc>(.*?)<lastmod>([\d-]+)<\/lastmod><\/url>/g)];
must(same(urls.map(([, loc]) => loc), listed.map((path) => site + path)), 'sitemap.xml: other pages');
const today = new Date().toLocaleDateString('sv', { timeZone: 'Asia/Tokyo' }); // The days in CHANGES are Japan's.
for (const [, loc, links, date] of urls) {
  const alternates = [...links.matchAll(/hreflang="([^"]+)" href="([^"]+)"/g)].map(([, lang, href]) => `${lang} ${href}`);
  const page = built.get(new URL(loc).pathname)!;
  must(same(alternates, page.querySelectorAll('link[hreflang]').map((link) => `${link.getAttribute('hreflang')} ${link.getAttribute('href')}`)) && alternates.length === 3
    && alternates.some((one) => one.endsWith(` ${loc}`)), `sitemap.xml: languages of ${loc}`);
  must(date <= today && page.querySelector('.updated time')?.getAttribute('datetime') === date, `sitemap.xml: date of ${loc}`);
}
must(read('robots.txt').includes(`Sitemap: ${site}/sitemap.xml`), 'robots.txt: no sitemap');
for (const [, link] of read('llms.txt').matchAll(/\]\(([^)]+)\)/g)) must(files.has(new URL(link).pathname.slice(1)), `llms.txt: ${link}`);
must(pages.every((page) => dateOf(page) >= page.updated), 'pages.ts: dates');

// What is switched off is nowhere, and no link leads to a single post on X.
const all = [...built.values()].map((page) => page.toString()).join('\n');
if (repository) {
  for (const path of listed) must(built.get(path)?.querySelector(`.bottom a[href="${repository}"]`), `${path}: no link to the repository`);
  for (const root of Object.values(home)) for (const [place, ends] of [['', ['']], ['help/', ['/issues', '/blob/main/SECURITY.md']], ['design/', ['', '/issues', '/blob/main/CONTRIBUTING.md']]] as const)
    for (const end of ends) must(built.get(root + place)!.querySelector(`main a[href="${repository}${end}"]`), `${root}${place}: no link to ${repository}${end}`);
  must(read('llms.txt').includes(repository), 'llms.txt: no repository');
} else must(!/オープンソース|open[- ]source|SoftwareSourceCode|id="(ask|contribute)"/i.test(all), 'It leads to the repository while open.ts is off');
must(amazon.on || !/amazon|アフィリエイト/i.test(all), 'It names Amazon while gear.ts is off');
must(!/\/status\//.test(all), 'A link to a single post');

if (wrong.length) { console.error(wrong.join('\n')); process.exit(1); }
console.log(`${built.size} pages, ${files.size} files: all well`);
