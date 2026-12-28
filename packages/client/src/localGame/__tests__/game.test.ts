import { legalMoves } from '@splendor-duel/game-engine';
import type { Action } from '@splendor-duel/game-engine';
import { seededRandom } from '../../ai/__tests__/fixtures';
import { botSituation, canUndo, isBotsTurn, newLocalGame, play, undo } from '../game';
import type { LocalGame } from '../game';

function after(game: LocalGame, ...actions: Action[]): LocalGame {
  return actions.reduce((current, action) => {
    const result = play(current, action);
    if (!result.ok) throw new Error(result.reason);
    return result.game;
  }, game);
}

/** Plays random moves until `done`. */
function playUntil(game: LocalGame, done: (game: LocalGame) => boolean, seed = 1): LocalGame {
  const random = seededRandom(seed);
  let current = game;
  while (!done(current)) {
    const moves = legalMoves(current.now.state);
    current = after(current, moves[Math.floor(random() * moves.length)]);
  }
  return current;
}

const reserveFirst = (game: LocalGame): Action =>
  ({ type: 'RESERVE_CARD_FROM_PYRAMID', cardId: game.now.state.pyramid.level1[0].id });

describe('a game against the AI', () => {
  it('starts with whoever was chosen', () => {
    expect(isBotsTurn(newLocalGame(0, 1))).toBe(false);
    expect(isBotsTurn(newLocalGame(1, 1))).toBe(true);
  });

  it('refuses an illegal move and says why', () => {
    expect(play(newLocalGame(0, 1), { type: 'REPLENISH_BOARD' })).toMatchObject({ ok: false });
  });

  it('shows the bot the card I reserve from the pyramid, but not one from a deck', () => {
    const game = newLocalGame(0, 1);
    const open = after(game, reserveFirst(game));
    const blind = after(game, { type: 'RESERVE_CARD_FROM_DECK', source: 'deck_1' });
    expect(botSituation(open).known).toEqual([game.now.state.pyramid.level1[0].id]);
    expect(botSituation(blind).known).toEqual([]);
  });

  it('gives the bot nothing hidden: no decks, no seed, none of my cards', () => {
    const game = newLocalGame(0, 1);
    const { view } = botSituation(after(game, { type: 'RESERVE_CARD_FROM_DECK', source: 'deck_1' }));
    expect(view).not.toHaveProperty('decks');
    expect(view).not.toHaveProperty('rngSeed');
    expect(view.players[0].reservedCards).toEqual([]);
    expect(view.players[0].reservedCardCount).toBe(1);
  });
});

describe('undo', () => {
  /** My turn, with a card in hand the bot saw me take. */
  const holding = (() => {
    const game = newLocalGame(0, 1);
    const reserved = after(game, reserveFirst(game));
    return playUntil(reserved, g => !isBotsTurn(g) && g.now.state.phase === 'optional_replenish');
  })();

  it('is offered once I have done something this turn', () => {
    expect(canUndo(holding)).toBe(false);
    expect(undo(holding)).toBe(holding);
    expect(canUndo(after(holding, { type: 'REPLENISH_BOARD' }))).toBe(true);
  });

  it('is over when the turn is', () => {
    expect(canUndo(playUntil(holding, isBotsTurn))).toBe(false);
  });

  it('restores the table and what the bot remembers', () => {
    // Arrange: buy a card the bot saw me take, with an extra turn that leaves room to undo.
    const { state, taken } = holding.now;
    const card = state.players[0].reservedCards.find(c => taken[0].includes(c.id))!;
    const tokens = { white: 4, blue: 4, green: 4, red: 4, black: 4, pearl: 2, gold: 3 };
    const again = { ...card, ability: 'Turn' as const };
    const rich = {
      ...state,
      phase: 'mandatory' as const,
      players: [
        { ...state.players[0], tokens, reservedCards: [again] }, state.players[1],
      ] as typeof state.players,
    };
    const moment = { state: rich, taken };
    const start: LocalGame = { ...holding, now: moment, turnStart: moment };
    const buy = legalMoves(rich).find(m => m.type === 'PURCHASE_CARD' && m.cardId === card.id)!;
    const bought = after(start, buy);
    expect(bought.now.taken[0]).not.toContain(card.id);
    expect(canUndo(bought)).toBe(true);
    // Act
    const undone = undo(bought);
    // Assert
    expect(undone.now).toEqual(moment);
    expect(canUndo(undone)).toBe(false);
  });

  it('works on a game that was saved and read back', () => {
    const acted = after(holding, { type: 'REPLENISH_BOARD' });
    const reloaded = JSON.parse(JSON.stringify(acted)) as LocalGame;
    expect(undo(reloaded).now).toEqual(holding.now);
  });
});
