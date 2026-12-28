import { legalMoves } from '@splendor-duel/game-engine';
import { toClientState } from '@splendor-duel/protocol';
import { Bot } from '../bot';
import type { Searcher, SearcherPool } from '../searcher';
import { randomGame } from './fixtures';

const EFFORT = { worlds: 1, rounds: 1, ms: Infinity };
const [state] = randomGame(1);
const situation = { view: toClientState(state, state.currentPlayer), known: [], shown: [] };
const moves = legalMoves(state).slice(0, 2);

const working: Searcher = {
  start: () => Promise.resolve(moves),
  run: () => Promise.resolve({ visits: [0, 1], rounds: 1 }),
};
const dying: Searcher = { ...working, run: () => Promise.reject(new Error('it died')) };

/** Hands out one pool after another, the last one for good. */
function pools(...ready: (() => Promise<Searcher[]>)[]) {
  const opened: { ready: SearcherPool['ready']; close: jest.Mock }[] = [];
  const open = () => {
    const pool = { ready: ready[Math.min(opened.length, ready.length - 1)](), close: jest.fn() };
    opened.push(pool);
    return pool;
  };
  return { open, opened };
}

describe('Bot', () => {
  beforeEach(() => { jest.useFakeTimers(); });
  afterEach(() => { jest.useRealTimers(); });

  it.each([
    ['cannot be loaded', () => Promise.reject(new Error('offline'))],
    ['die while thinking', () => Promise.resolve([dying])],
  ])('replaces workers that %s and still moves', async (_, broken) => {
    // Arrange
    const { open, opened } = pools(broken, () => Promise.resolve([working]));
    const onLoaded = jest.fn();
    // Act
    const choice = new Bot(open, onLoaded).choose(situation, EFFORT, 1, new AbortController().signal);
    await jest.runAllTimersAsync();
    // Assert
    expect(await choice).toBe(moves[1]);
    expect(opened).toHaveLength(2);
    expect(opened[0].close).toHaveBeenCalled();
    expect(onLoaded).toHaveBeenLastCalledWith(true);
  });

  it('gives up with the reason when new workers do not help', async () => {
    const { open, opened } = pools(() => Promise.resolve([dying]));
    const choice = new Bot(open, jest.fn()).choose(situation, EFFORT, 1, new AbortController().signal);
    const outcome = expect(choice).rejects.toThrow('it died');
    await jest.runAllTimersAsync();
    await outcome;
    expect(opened).toHaveLength(3);
  });

  it('starts no new workers for a decision that was called off', async () => {
    const { open, opened } = pools(() => Promise.resolve([dying]));
    const aborter = new AbortController();
    const choice = new Bot(open, jest.fn()).choose(situation, EFFORT, 1, aborter.signal);
    const outcome = expect(choice).rejects.toBeDefined();
    aborter.abort();
    await jest.runAllTimersAsync();
    await outcome;
    expect(opened).toHaveLength(1);
  });
});
