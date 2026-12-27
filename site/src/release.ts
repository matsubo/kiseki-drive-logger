// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// What the pages tell about the app, each from its one source: the history and the handhelds from the app's own files,
// the downloads from the description that is published (release.yml brings it as stable.json; without it nothing is out yet).
import sources from '../../deploy/rocknix/sources.json';
import targets from '../../deploy/rocknix/targets.json';
import python from '../../rocknix/dm_version.py?raw';

type Change = [version: string, date: string, ja: string[], en: string[]];
type Part = { url: string; sha256: string; size: number };
type Stable = { version: string; date: string; targets: { parts: { app: Part; runtime: Part } }[] };

/** CHANGES of dm_version.py: tuples of plain strings, so JSON but for brackets, quotes, comments and last commas. */
function changesOf(text: string): Change[] {
  const tuple = text.match(/^CHANGES = (\([\s\S]*?^\))/m)?.[1];
  if (!tuple) throw new Error('No CHANGES in dm_version.py');
  return JSON.parse(
    tuple.replace(/#.*|'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)"|[()]|,(?=\s*\))/g, (token, single, double) => {
      if (token === '(') return '[';
      if (token === ')') return ']';
      if (token === ',' || token.startsWith('#')) return '';
      return JSON.stringify((single ?? double).replace(/\\(['"\\])/g, '$1'));
    }),
  );
}

const stable = Object.values(import.meta.glob<Stable>('../stable.json', { eager: true, import: 'default' }))[0];
const all = changesOf(python);

export const published = stable && { date: stable.date, ...stable.targets[0].parts };
export const version = stable?.version ?? all[0][0];
/** Newest first, from the published version on: a higher one in the repository is not out yet. */
export const changes = all.slice(Math.max(0, all.findIndex((change) => change[0] === version)));
export { sources, targets };
