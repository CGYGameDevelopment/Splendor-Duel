import { legalMoves, nextRandom, createInitialState, reducer } from '@splendor-duel/game-engine';
import type { GameState } from '@splendor-duel/game-engine';
import { ACTION_SPACE_SIZE } from '../actionSpace';
import type { Random } from '../clientState';
import type { Network } from '../network';
import { N_CARD_SLOTS, OBS_DIM } from '../observation';

export function seededRandom(first: number): Random {
  let seed = first;
  return () => {
    const drawn = nextRandom(seed);
    seed = drawn.seed;
    return drawn.value;
  };
}

/** Every state of a game of random moves, the finished one last. */
export function randomGame(seed: number): GameState[] {
  const random = seededRandom(seed);
  const states = [createInitialState(true, seed)];
  for (;;) {
    const state = states[states.length - 1];
    if (state.phase === 'game_over') return states;
    const moves = legalMoves(state);
    states.push(reducer(state, moves[Math.floor(random() * moves.length)]));
  }
}

/** A network without opinions: every move is as good as another, every position even. */
export function blankNetwork(maxBatch: number): Network {
  return {
    obs: new Float32Array(maxBatch * OBS_DIM),
    cardIds: new Int32Array(maxBatch * N_CARD_SLOTS),
    logits: new Float32Array(maxBatch * ACTION_SPACE_SIZE),
    values: new Float32Array(maxBatch),
    beliefs: new Float32Array(maxBatch * 67),
    evaluate: () => undefined,
  };
}
