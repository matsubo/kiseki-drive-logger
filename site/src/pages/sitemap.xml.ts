// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import type { APIRoute } from 'astro';
import { dateOf, languagesOf, pages } from '../pages';
import { home } from '../text';

export const GET: APIRoute = ({ site }) => {
  const urls = pages.flatMap((page) => {
    const links = [...languagesOf(page).map(([lang]) => [lang, lang] as const), ['x-default', 'en'] as const]
      .map(([code, lang]) => `<xhtml:link rel="alternate" hreflang="${code}" href="${new URL(home[lang] + page.path, site)}"/>`).join('');
    return languagesOf(page).map(([lang]) => `<url><loc>${new URL(home[lang] + page.path, site)}</loc>${links}<lastmod>${dateOf(page)}</lastmod></url>`);
  });
  return new Response(`<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">
${urls.join('\n')}
</urlset>
`);
};
