import { randomInt } from '@splendor-duel/game-engine';
import type { Action, Seed } from '@splendor-duel/game-engine';
import { CARD_BY_ID } from './clientState';
import { purchaseWins } from './observation';
import { isSettled, searchableMoves } from './search';
import type { Situation } from './search';
import type { Progress, Searcher } from './searcher';

export interface Effort {
  /** Guesses at the hidden cards, shared out over the searchers. */
  worlds: number;
  /** Most look-ahead steps per guess. */
  rounds: number;
  /** Most time per decision. */
  ms: number;
}

/** How often to compare notes. Short enough to stop on time, long enough to cost nothing. */
export const SLICE_MS = 100;

/** Splits `total` as evenly as possible. */
export function shares(total: number, parts: number): number[] {
  return Array.from({ length: parts }, (_, i) => Math.floor((total + i) / parts));
}

/**
 * The bot's move, or null if it has none: a port of choose_action in
 * ai_trainer/bot_client.py.
 *
 * Each searcher explores its own worlds, and the move tried most often over all
 * of them is played. Rejects with the signal's reason once it is aborted.
 */
export async function chooseAction(
  searchers: readonly Searcher[],
  situation: Situation,
  effort: Effort,
  seed: Seed,
  signal?: AbortSignal,
): Promise<Action | null> {
  const legal = searchableMoves(situation.view);
  if (legal.length <= 1) return legal[0] ?? null;
  // A purchase that wins on the spot needs no thought, and missing one is the
  // most obviously wrong thing a bot can do.
  const me = situation.view.players[situation.view.currentPlayer];
  const winning = legal.find(move =>
    move.type === 'PURCHASE_CARD' && purchaseWins(me, CARD_BY_ID.get(move.cardId)!));
  if (winning) return winning;

  const began = performance.now();
  const worlds = shares(effort.worlds, searchers.length).filter(count => count > 0);
  const team = searchers.slice(0, worlds.length);
  let nextSeed = seed;
  const [actions] = await Promise.all(team.map((searcher, i) => {
    nextSeed = randomInt(nextSeed, 1).seed;
    return searcher.start({ ...situation, worlds: worlds[i], seed: Math.imul(nextSeed, 0x9e3779b1) });
  }));

  let progress: Progress[] = team.map(() => ({ visits: actions.map(() => 0), rounds: 0 }));
  for (;;) {
    signal?.throwIfAborted();
    const visits = actions.map((_, k) => progress.reduce((sum, p) => sum + p.visits[k], 0));
    const elapsed = performance.now() - began;
    const done = visits.reduce((sum, n) => sum + n, 0);
    const planned = progress.reduce((sum, p, i) => sum + (effort.rounds - p.rounds) * worlds[i], 0);
    const affordable = done > 0 ? (done / elapsed) * Math.max(0, effort.ms - elapsed) : Infinity;
    // Stop when time or rounds run out, or when they could no longer matter.
    // The first slice always runs, however late a slow phone gets here.
    if (planned === 0 || (done > 0 && isSettled(visits, Math.min(planned, affordable))) || affordable === 0) {
      return actions[visits.indexOf(Math.max(...visits))];
    }
    const ms = done > 0 ? Math.min(SLICE_MS, effort.ms - elapsed) : SLICE_MS;
    progress = await Promise.all(team.map((searcher, i) =>
      searcher.run({ rounds: effort.rounds - progress[i].rounds, ms })));
  }
}
