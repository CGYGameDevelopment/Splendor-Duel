import type { LocalGame } from './game';

/**
 * The game against the AI and its settings, kept in localStorage: a phone may
 * drop a background tab at any time, and sessionStorage can go with it.
 */

const GAME_KEY = 'splendor-duel:ai-game';
const SETTINGS_KEY = 'splendor-duel:ai-settings';
/** Raise when a saved game of the old shape can no longer be continued. */
const VERSION = 1;

/** The thinking times on offer, in milliseconds per decision. */
export const THINK_TIMES = [500, 1500, 3000, 5000, 10_000] as const;

export interface AiSettings {
  thinkMs: number;
  humanFirst: boolean;
}

const DEFAULT_SETTINGS: AiSettings = { thinkMs: 1500, humanFirst: true };

function read<T>(key: string): T | null {
  try {
    return JSON.parse(localStorage.getItem(key) ?? 'null') as T | null;
  } catch {
    return null; // blocked storage, or not ours
  }
}

function write(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch { /* storage unavailable: the game goes on, but will not survive a reload */ }
}

export function readGame(): LocalGame | null {
  const saved = read<{ version: number; game: LocalGame }>(GAME_KEY);
  return saved?.version === VERSION ? saved.game : null;
}

export function writeGame(game: LocalGame | null): void {
  if (game) {
    write(GAME_KEY, { version: VERSION, game });
  } else {
    try {
      localStorage.removeItem(GAME_KEY);
    } catch { /* as above */ }
  }
}

export function readSettings(): AiSettings {
  const saved = { ...DEFAULT_SETTINGS, ...read<Partial<AiSettings>>(SETTINGS_KEY) };
  const known = (THINK_TIMES as readonly number[]).includes(saved.thinkMs);
  return known ? saved : { ...saved, thinkMs: DEFAULT_SETTINGS.thinkMs };
}

export function writeSettings(settings: AiSettings): void {
  write(SETTINGS_KEY, settings);
}
