// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// Asks Amazon where the pictures of the things in src/gear.ts lie, and writes src/products.json. The keys for that are the author's
// own and stay outside the repository, in a file named on the command line:
//   bun --env-file=/path/to/.env products.ts
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { amazon, gear } from './src/gear';

const out = join(import.meta.dirname, 'src/products.json'), posts = mkdtempSync(join(tmpdir(), 'products-'));
const before = JSON.parse(readFileSync(out, 'utf8'));
try {
  // affiliate-card looks for the products in Markdown, of which this site has none.
  writeFileSync(join(posts, 'gear.md'), gear.flatMap(({ asin }) => (asin ? [`::amazon{asin="${asin}"}`] : [])).join('\n'));
  const { status } = spawnSync(process.execPath, ['x', '--bun', 'affiliate-card', 'fetch', '--force', '--posts', posts, '--out', out],
    { cwd: import.meta.dirname, stdio: 'inherit', env: { ...process.env, AMAZON_AFFILIATE_TAG: amazon.tag } });
  if (status) process.exit(status);
  // Prices, ratings and texts may not be shown when they are older than a day, so they are not even kept. For a product that Amazon does
  // not know, the command names a picture elsewhere, which the policy in nginx.conf forbids: then the one from before stays.
  const found = Object.entries(JSON.parse(readFileSync(out, 'utf8')) as Record<string, { imageUrl: string; fetchedAt?: number }>);
  const kept = found.flatMap(([asin, { imageUrl, fetchedAt }]) => (imageUrl.startsWith(amazon.pictures) ? [[asin, { imageUrl, fetchedAt }]] : before[asin] ? [[asin, before[asin]]] : []));
  writeFileSync(out, `${JSON.stringify(Object.fromEntries(kept), null, 2)}\n`);
} finally {
  rmSync(posts, { recursive: true });
}
