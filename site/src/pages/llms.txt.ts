// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import type { APIRoute } from 'astro';
import { repository } from '../open';
import { languagesOf, pages } from '../pages';
import { version } from '../release';
import { home, text } from '../text';

/** https://llmstxt.org: the site for language models. The Markdown pages are made from the built ones (astro.config.ts). */
export const GET: APIRoute = ({ site }) => new Response(`# KISEKI Drive Logger

> ${text.en.help.answer} Current version: ${version}.${repository ? ` Source code: ${repository}` : ''}

${(['en', 'ja'] as const).map((lang) => `## ${lang === 'en' ? 'English' : '日本語'}

${pages.map((page) => {
    const head = languagesOf(page).find(([of]) => of === lang)![1];
    return `- [${head.title}](${new URL(`${home[lang]}${page.path}index.md`, site)}): ${head.description}`;
  }).join('\n')}`).join('\n\n')}
`);
