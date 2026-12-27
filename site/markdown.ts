// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import { readFile, writeFile } from 'node:fs/promises';
import type { AstroIntegration } from 'astro';
import { NodeHtmlMarkdown } from 'node-html-markdown';

/** After the build, beside each page a copy of its text as index.md, for AI and other readers of plain text (llms.txt lists them). Made
 * from the page itself, so the two cannot differ. */
export const markdown = (): AstroIntegration => {
  let site = '';
  const convert = new NodeHtmlMarkdown({ bulletMarker: '-' }, { nav: { ignore: true }, svg: { ignore: true }, picture: { ignore: true }, img: { ignore: true } });
  return {
    name: 'markdown',
    hooks: {
      'astro:config:done': ({ config }) => { site = config.site!; },
      'astro:build:done': async ({ dir, pages }) => {
        // A card is a link round a heading and a line; of names and texts (dl) Markdown knows nothing.
        const plain: [RegExp, string][] = [
          [/(<a [^>]*>)(?:(?!<\/a>)[\s\S])*?<h([23])[^>]*>([\s\S]*?)<\/h\2>([\s\S]*?)<\/a>/g, '$1$3</a>: $4'],
          [/<dt[^>]*>([\s\S]*?)<\/dt>\s*<dd[^>]*>([\s\S]*?)<\/dd>/g, '<p><b>$1</b>: $2</p>'],
          [/<img[^>]*>/g, ''], // Those within a link would come through.
          [/<\/(a|b|small|span)>(?=<)/g, '$& '], [/<(small|span)/g, ' $&'],
        ];
        await Promise.all(pages.filter(({ pathname }) => !pathname.startsWith('404')).map(async ({ pathname }) => {
          const html = await readFile(new URL(`${pathname}index.html`, dir), 'utf8');
          const address = new URL(pathname, site).href;
          const main = html.match(/<main[^>]*>([\s\S]*)<\/main>/)![1]
            .replace(/(href|src)="(#|\/)/g, (_, name, first) => `${name}="${first === '#' ? `${address}#` : `${site.replace(/\/$/, '')}/`}`);
          const text = plain.reduce((all, [from, to]) => all.replace(from, to), main);
          await writeFile(new URL(`${pathname}index.md`, dir), `<!-- ${address} -->\n${convert.translate(text)}\n`);
        }));
      },
    },
  };
};
