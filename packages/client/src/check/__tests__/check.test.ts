import { blankNetwork } from '../../ai/__tests__/fixtures';
import { searchableMoves } from '../../ai/search';
import { LocalSearcher } from '../../ai/searcher';
import { WORLDS, measure, think } from '../measure';
import type { SpeedResult } from '../measure';
import { samplePositions } from '../positions';
import { report } from '../report';
import type { Results } from '../report';

const never = new AbortController().signal;

describe('samplePositions', () => {
  it('gives the same positions every time, each with a real choice', () => {
    const positions = samplePositions(12);
    expect(positions).toHaveLength(12);
    expect(samplePositions(12)).toEqual(positions);
    positions.forEach(({ view }) => expect(searchableMoves(view).length).toBeGreaterThanOrEqual(5));
  });
});

describe('think', () => {
  it('counts every world of every searcher and takes the time it was given', async () => {
    const team = [1, 2, 3].map(() => new LocalSearcher(blankNetwork(WORLDS)));
    const work = await think(team, samplePositions(1)[0], 50, never);
    expect(work.positions).toBeGreaterThanOrEqual(WORLDS);
    expect(work.ms).toBeGreaterThanOrEqual(50);
  });
});

describe('measure', () => {
  it('stops when told to, and closes the workers', async () => {
    // Arrange
    const stopper = new AbortController();
    const close = jest.fn();
    const speeds: SpeedResult[] = [];
    const bench = {
      openPool: () => ({ ready: Promise.resolve([new LocalSearcher(blankNetwork(WORLDS))]), close }),
      positions: samplePositions(1),
      signal: stopper.signal,
      onStage: () => stopper.abort(),
      onSpeed: (speed: SpeedResult) => { speeds.push(speed); },
      onMinute: jest.fn(),
    };
    // Act
    const measuring = measure(bench, { sizes: [1, 2], thinks: 1, longRunSize: 1, longRunMinutes: 1 });
    // Assert
    await expect(measuring).rejects.toBe(stopper.signal.reason);
    expect(speeds).toEqual([]);
    expect(close).toHaveBeenCalledTimes(1);
  });
});

describe('report', () => {
  const results: Results = {
    device: '8 cores',
    gameSize: 2,
    speeds: [
      { workers: 1, loadMs: 1200, work: { positions: 1000, ms: 1000 } },
      { workers: 2, loadMs: 300, work: { positions: 3000, ms: 1000 } },
      { workers: 2, loadMs: 300, work: { positions: 1000, ms: 1000 } },
    ],
    minutes: [{ positions: 120_000, ms: 60_000 }, { positions: 90_000, ms: 60_000 }],
    longestFreezeMs: 101.4,
    battery: { start: 0.8, now: 0.76, charging: false },
    wasHidden: false,
    problem: null,
  };

  it('sums up both passes and compares the last minute with the first', () => {
    const text = report(results);
    expect(text).toContain('1 worker: 1000\n');
    expect(text).toContain('2 workers: 2000 (used in games)');
    expect(text).toContain("In 1.5 s: 3000 positions, 37% of the desktop bot's 8192");
    expect(text).toContain('2000, 1500');
    expect(text).toContain('Last minute at 75% of the first');
    expect(text).toContain('Battery: 80% to 76%');
  });

  it('says when the numbers cannot be trusted', () => {
    const text = report({ ...results, speeds: [], minutes: [], wasHidden: true, problem: 'stopped by hand' });
    expect(text).toContain('was hidden');
    expect(text).toContain('Ended early: stopped by hand');
  });
});
