import type { Action } from '@splendor-duel/game-engine';
import { ACTION_SPACE_SIZE, actionIndex } from '../actionSpace';
import { randomGame } from './fixtures';
import { legalMoves } from '@splendor-duel/game-engine';

describe('actionIndex', () => {
  // The ranges documented in ai_trainer/action_space.py.
  it.each<[Action, number]>([
    [{ type: 'TAKE_TOKENS', indices: [0] }, 0],
    [{ type: 'TAKE_TOKENS', indices: [0, 1] }, 25],
    [{ type: 'TAKE_TOKENS', indices: [22, 23, 24] }, 144],
    [{ type: 'PURCHASE_CARD', cardId: 1, goldUsage: {} }, 145],
    [{ type: 'RESERVE_CARD_FROM_PYRAMID', cardId: 67 }, 278],
    [{ type: 'RESERVE_CARD_FROM_DECK', source: 'deck_3' }, 281],
    [{ type: 'ASSIGN_WILD_COLOR', wildCardId: 9, color: 'black' }, 286],
    [{ type: 'USE_PRIVILEGE', index: 24 }, 311],
    [{ type: 'REPLENISH_BOARD' }, 312],
    [{ type: 'END_OPTIONAL_PHASE' }, 313],
    [{ type: 'DISCARD_TOKENS', color: 'gold' }, 321],
    [{ type: 'TAKE_TOKEN_FROM_BOARD', index: 0 }, 322],
    [{ type: 'TAKE_TOKEN_FROM_OPPONENT', color: 'pearl' }, 352],
    [{ type: 'CHOOSE_ROYAL_CARD', cardId: 4 }, 356],
    [{ type: 'PASS_MANDATORY' }, 357],
  ])('places %j at %i', (action, index) => {
    expect(actionIndex(action)).toBe(index);
  });

  it('gives every legal move of a position its own index', () => {
    for (const state of randomGame(3)) {
      const indices = legalMoves(state).map(actionIndex);
      expect(new Set(indices).size).toBe(indices.length);
      expect(indices.every(i => i >= 0 && i < ACTION_SPACE_SIZE)).toBe(true);
    }
  });
});
