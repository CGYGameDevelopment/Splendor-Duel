import { applyAction, legalMoves } from '@splendor-duel/game-engine';
import type { GameState } from '@splendor-duel/game-engine';
import { toClientState } from '@splendor-duel/protocol';
import { chooseAction } from '../chooseAction';
import type { Effort } from '../chooseAction';
import { isSettled } from '../search';
import type { Situation } from '../search';
import { LocalSearcher } from '../searcher';
import type { SearchJob } from '../searcher';
import { blankNetwork, randomGame } from './fixtures';

const EFFORT: Effort = { worlds: 4, rounds: 8, ms: Infinity };

function situation(state: GameState): Situation {
  return { view: toClientState(state, state.currentPlayer), known: [], shown: [] };
}

describe('chooseAction', () => {
  it('plays legal moves through whole games', async () => {
    const searcher = new LocalSearcher(blankNetwork(EFFORT.worlds));
    for (const state of [1, 2].flatMap(randomGame).filter((_, i) => i % 5 === 0)) {
      if (state.phase === 'game_over') continue;
      const action = await chooseAction([searcher], situation(state), EFFORT, 1);
      expect(applyAction(state, action).ok).toBe(true);
    }
  });

  it('gives each searcher its share of the worlds, dealt differently', async () => {
    // Arrange
    const jobs: SearchJob[] = [];
    const searchers = [0, 1, 2].map(() => {
      const searcher = new LocalSearcher(blankNetwork(EFFORT.worlds));
      return {
        start: (job: SearchJob) => { jobs.push(job); return searcher.start(job); },
        run: searcher.run.bind(searcher),
      };
    });
    // Act
    await chooseAction(searchers, situation(randomGame(1)[0]), EFFORT, 1);
    // Assert
    expect(jobs.reduce((sum, job) => sum + job.worlds, 0)).toBe(EFFORT.worlds);
    expect(new Set(jobs.map(job => job.seed)).size).toBe(3);
  });

  it('adds up the visits of all searchers', async () => {
    const moves = legalMoves(randomGame(1)[0]).slice(0, 3);
    const searcher = (visits: number[]) => ({
      start: () => Promise.resolve(moves),
      run: () => Promise.resolve({ visits, rounds: EFFORT.rounds }),
    });
    const team = [searcher([9, 8, 0]), searcher([0, 8, 9])];
    expect(await chooseAction(team, situation(randomGame(1)[0]), EFFORT, 1)).toBe(moves[1]);
  });

  it('stops when the time is up', async () => {
    const searcher = new LocalSearcher(blankNetwork(EFFORT.worlds));
    const began = performance.now();
    await chooseAction([searcher], situation(randomGame(1)[0]), { worlds: 4, rounds: 1e6, ms: 300 }, 1);
    expect(performance.now() - began).toBeLessThan(1000);
  });

  it('can be called off', async () => {
    const searcher = new LocalSearcher(blankNetwork(EFFORT.worlds));
    const aborter = new AbortController();
    const choice = chooseAction([searcher], situation(randomGame(1)[0]), EFFORT, 1, aborter.signal);
    aborter.abort();
    await expect(choice).rejects.toBe(aborter.signal.reason);
  });

  it('takes a winning purchase without searching', async () => {
    // Arrange: one point short of victory, and every card on the table is worth one.
    const [start] = randomGame(1);
    const tokens = { white: 4, blue: 4, green: 4, red: 4, black: 4, pearl: 2, gold: 0 };
    const state: GameState = {
      ...start,
      players: [{ ...start.players[0], tokens, prestige: 19 }, start.players[1]],
      pyramid: { ...start.pyramid, level1: start.pyramid.level1.map(card => ({ ...card, points: 1 })) },
    };
    // Act: with nobody to search, a search would fail.
    const action = await chooseAction([], situation(state), EFFORT, 1);
    // Assert
    expect(action?.type).toBe('PURCHASE_CARD');
    expect(applyAction(state, action)).toMatchObject({ ok: true, state: { winner: 0 } });
  });
});

describe('isSettled', () => {
  it('waits while the runner-up could still catch up', () => {
    expect(isSettled([10, 4], 6)).toBe(false);
    expect(isSettled([10, 4], 5)).toBe(true);
  });
});
