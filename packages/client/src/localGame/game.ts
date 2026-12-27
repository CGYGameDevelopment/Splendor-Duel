import { applyAction, createInitialState } from '@splendor-duel/game-engine';
import type { Action, GameState, PlayerId, Seed } from '@splendor-duel/game-engine';
import { toClientState } from '@splendor-duel/protocol';
import { rememberReserves } from '../ai/clientState';
import type { Situation } from '../ai/search';

/**
 * A game against the AI, played on this device: what the server's session
 * manager does for an online game, without the network.
 */

/** The game at one moment, with what each side remembers of it. */
interface Moment {
  state: GameState;
  /** Per player: the cards in their hand the other saw them take from the pyramid. */
  taken: readonly [readonly number[], readonly number[]];
}

export interface LocalGame {
  human: PlayerId;
  now: Moment;
  /** How the current turn began, which is what undo goes back to. */
  turnStart: Moment;
  /** Whether anything was played since. */
  acted: boolean;
}

export const botOf = (game: LocalGame) => (1 - game.human) as PlayerId;

export function newLocalGame(human: PlayerId, seed?: Seed): LocalGame {
  const start: Moment = { state: createInitialState(true, seed), taken: [[], []] };
  return { human, now: start, turnStart: start, acted: false };
}

/** The game after the current player's `action`, or why it is not allowed. */
export function play(
  game: LocalGame,
  action: Action,
): { ok: true; game: LocalGame } | { ok: false; reason: string } {
  const { state, taken } = game.now;
  const result = applyAction(state, action);
  if (!result.ok) return { ok: false, reason: result.error.reason };
  // Remembered from the views, so that nothing hidden can slip in.
  const [before, after] = [state, result.state].map(s => toClientState(s, botOf(game)));
  const now: Moment = {
    state: result.state,
    taken: [
      rememberReserves(taken[0], 0, before, after),
      rememberReserves(taken[1], 1, before, after),
    ],
  };
  const turnOver = now.state.currentPlayer !== state.currentPlayer || now.state.phase === 'game_over';
  return {
    ok: true,
    game: { ...game, now, turnStart: turnOver ? now : game.turnStart, acted: !turnOver },
  };
}

export function canUndo(game: LocalGame): boolean {
  return game.acted && game.now.state.currentPlayer === game.human;
}

/** Back to the start of the human's turn, the bot's memory included. */
export function undo(game: LocalGame): LocalGame {
  return canUndo(game) ? { ...game, now: game.turnStart, acted: false } : game;
}

export function isBotsTurn(game: LocalGame): boolean {
  const { state } = game.now;
  return state.phase !== 'game_over' && state.currentPlayer === botOf(game);
}

/** All the bot is allowed to know, when it is its turn. */
export function botSituation(game: LocalGame): Situation {
  const { state, taken } = game.now;
  return {
    view: toClientState(state, botOf(game)),
    known: taken[game.human],
    shown: taken[botOf(game)],
  };
}
