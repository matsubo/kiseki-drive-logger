// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import { defineConfig, sharpImageService } from 'astro/config';
import { markdown } from './markdown';

export default defineConfig({
  site: 'https://kiseki-linux.teraren.com',
  trailingSlash: 'always',
  integrations: [markdown()],
  // The pictures are screens: thin letters on flat colours, which keep their edges, and are smaller, without loss.
  image: { service: sharpImageService({ webp: { lossless: true, effort: 6 } }) },
  // The Content-Security-Policy (deploy/site/nginx.conf) allows nothing inline, and files of this site alone, but for the pictures
  // of products (src/gear.ts).
  build: { inlineStylesheets: 'never' },
  vite: { build: { assetsInlineLimit: 0 } },
});
