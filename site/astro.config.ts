// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import { defineConfig, sharpImageService } from 'astro/config';
import { markdown } from './markdown';

export default defineConfig({
  site: 'https://kiseki-linux.teraren.com',
  trailingSlash: 'always',
  integrations: [markdown()],
  // The pictures are screens: thin letters on flat colours, which keep their edges, and are smaller, without loss.
  image: { service: sharpImageService({ webp: { lossless: true, effort: 6 } }) },
  // The Content-Security-Policy (deploy/site/nginx.conf) allows files of this site alone, nothing inline.
  build: { inlineStylesheets: 'never' },
  vite: { build: { assetsInlineLimit: 0 } },
});
