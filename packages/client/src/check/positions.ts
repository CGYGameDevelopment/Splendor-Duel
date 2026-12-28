import { legalMoves, randomInt } from '@splendor-duel/game-engine';
import { searchableMoves } from '../ai/search';
import type { Situation } from '../ai/search';
import { botSituation, isBotsTurn, newLocalGame, play } from '../localGame/game';

/** Positions with fewer moves than this are too easy to be typical. */
const MIN_MOVES = 5;
/** Moves played between two positions, so that they come from all stages of a game. */
const STRIDE = 7;

/**
 * Positions with the bot to move, from games played at random. Always the same
 * ones, so that results from different phones can be compared.
 */
export function samplePositions(count: number): Situation[] {
  const found: Situation[] = [];
  let seed = 1;
  for (let deal = 1; found.length < count; deal++) {
    let game = newLocalGame(0, deal);
    let next = STRIDE;
    for (let played = 0; game.now.state.phase !== 'game_over' && found.length < count; played++) {
      if (played >= next && isBotsTurn(game)) {
        const situation = botSituation(game);
        if (searchableMoves(situation.view).length >= MIN_MOVES) {
          found.push(situation);
          next = played + STRIDE;
        }
      }
      const moves = legalMoves(game.now.state);
      const drawn = randomInt(seed, moves.length);
      seed = drawn.seed;
      const result = play(game, moves[drawn.value]);
      if (!result.ok) throw new Error(result.reason);
      game = result.game;
    }
  }
  return found;
}
