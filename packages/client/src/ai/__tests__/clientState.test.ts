import { reducer, totalCardCount, legalMoves } from '@splendor-duel/game-engine';
import type { Card, GameState } from '@splendor-duel/game-engine';
import { toClientState } from '@splendor-duel/protocol';
import { redeal, rememberReserves, withKnownReserves } from '../clientState';
import { encode, N_CARD_SLOTS, OBS_DIM } from '../observation';
import { randomGame, seededRandom } from './fixtures';

const UNIFORM = new Float32Array(67);
const ids = (cards: readonly Card[]) => cards.map(card => card.id);

/** Positions where the opponent of the player to move holds reserved cards. */
const positions: GameState[] = [1, 2, 3, 4].flatMap(randomGame).filter(state =>
  state.phase !== 'game_over' && state.players[1 - state.currentPlayer].reservedCards.length > 0);

const known = (state: GameState) => ids(state.players[1 - state.currentPlayer].reservedCards).slice(0, 1);

describe('redeal', () => {
  it('keeps everything in view, and every card in the game exactly once', () => {
    expect(positions.length).toBeGreaterThan(50);
    for (const state of positions) {
      const view = toClientState(state, state.currentPlayer);
      const dealt = redeal(withKnownReserves(view, known(state)), known(state), UNIFORM, seededRandom(1));
      expect(toClientState(dealt, state.currentPlayer)).toEqual(view);
      expect(totalCardCount(dealt)).toEqual(totalCardCount(state));
      const all = [
        ...Object.values(dealt.decks).flat(), ...Object.values(dealt.pyramid).flat(),
        ...dealt.players.flatMap(player => [...player.purchasedCards, ...player.reservedCards]),
      ] as Card[];
      expect(new Set(ids(all)).size).toBe(67);
      expect(ids(dealt.players[1 - state.currentPlayer].reservedCards)).toEqual(expect.arrayContaining(known(state)));
    }
  });

  it('deals cards the network believes in to the opponent', () => {
    // Arrange: a blind draw, and near certainty about what it was.
    const state = positions.find(s => s.players[1 - s.currentPlayer].reservedCards.length === 1)!;
    const [held] = ids(state.players[1 - state.currentPlayer].reservedCards);
    const belief = UNIFORM.slice();
    belief[held - 1] = 50;
    // Act
    const dealt = redeal(toClientState(state, state.currentPlayer), [], belief, seededRandom(1));
    // Assert
    expect(ids(dealt.players[1 - state.currentPlayer].reservedCards)).toEqual([held]);
  });
});

describe('encode', () => {
  it('sees the same whatever the hidden cards are', () => {
    const observe = (state: GameState, inSight: number[]) => {
      const obs = new Float32Array(OBS_DIM);
      const cardIds = new Int32Array(N_CARD_SLOTS);
      encode(state, inSight, obs, cardIds);
      return { obs, cardIds };
    };
    for (const state of positions) {
      const view = withKnownReserves(toClientState(state, state.currentPlayer), known(state));
      const dealt = redeal(view, known(state), UNIFORM, seededRandom(7));
      expect(observe(dealt, known(state))).toEqual(observe(state, known(state)));
    }
  });
});

describe('rememberReserves', () => {
  const start = randomGame(5)[0];
  const [shown] = start.pyramid.level1;
  const step = (state: GameState, action: Parameters<typeof reducer>[1], memory: readonly number[]) => {
    const next = reducer(state, action);
    expect(next).not.toBe(state);
    return rememberReserves(memory, 0, toClientState(state, 1), toClientState(next, 1));
  };

  it('remembers a card reserved from the pyramid', () => {
    expect(step(start, { type: 'RESERVE_CARD_FROM_PYRAMID', cardId: shown.id }, [])).toEqual([shown.id]);
  });

  it('learns nothing from a blind reserve', () => {
    expect(step(start, { type: 'RESERVE_CARD_FROM_DECK', source: 'deck_1' }, [])).toEqual([]);
  });

  it('forgets a card once it is bought', () => {
    // Arrange: player 0 holds the card and can pay for it.
    const tokens = { white: 4, blue: 4, green: 4, red: 4, black: 4, pearl: 2, gold: 0 };
    const rich: GameState = {
      ...start,
      players: [{ ...start.players[0], tokens, reservedCards: [shown] }, start.players[1]],
      pyramid: { ...start.pyramid, level1: start.pyramid.level1.slice(1) },
    };
    const buy = legalMoves(rich).find(move => move.type === 'PURCHASE_CARD' && move.cardId === shown.id)!;
    // Act and assert
    expect(step(rich, buy, [shown.id])).toEqual([]);
  });
});
