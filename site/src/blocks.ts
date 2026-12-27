// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
/** One thing to do, what to know about it, and the screen that it leads to with its description. */
export type Step = [action: string, about?: string, screen?: string, alt?: string];
/** What the long pages are made of, one below the other. A plain string is a paragraph; it, steps, cells and facts may hold tags. */
export type Block =
  | string
  | { steps: Step[] }
  | { list: string[] }
  | { facts: string[][] }
  | { note: string }
  | { heading: string; id?: string }
  | { head: string[]; rows: string[][] }
  | { code: string; about?: string }
  /** A screen beside its words. */
  | { screen: string; alt: string; text: string }
  /** Side by side, for a look at a glance: a sign, what it means, and what belongs to it. */
  | { groups: [sign: string, name: string, items: string[]][] }
  /** Closed at first; a link to its id opens it. */
  | { more: string; id: string; blocks: Block[] };
export type Section = { id: string; title: string; blocks: Block[] };

/** Buttons and menu entries, always in this form: one, or the way through several. */
export const keys = (...names: string[]) => names.map((name) => `<kbd>${name}</kbd>`).join(' → ');
/** The same in an English text, for the labels of the app. */
export const labels = (...names: string[]) => names.map((name) => `<kbd lang="ja">${name}</kbd>`).join(' → ');
