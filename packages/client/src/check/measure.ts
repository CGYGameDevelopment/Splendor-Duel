import { SLICE_MS, shares } from '../ai/chooseAction';
import type { Situation } from '../ai/search';
import type { SearcherPool, Searcher } from '../ai/searcher';

/** As in a real game. */
export const WORLDS = 16;
export const THINK_MS = 1500;

/** An amount of searching and the time it took. */
export interface Work {
  positions: number;
  ms: number;
}

export interface SpeedResult {
  workers: number;
  /** From asking for the workers until they could think. */
  loadMs: number;
  work: Work;
}

export interface Plan {
  /** Worker counts to compare. */
  sizes: readonly number[];
  /** Decisions per worker count, in each of two passes. */
  thinks: number;
  /** The worker count for the long run, and how long it takes. */
  longRunSize: number;
  longRunMinutes: number;
}

/** What the measurements need from the device. */
export interface Bench {
  openPool: (size: number) => SearcherPool;
  positions: readonly Situation[];
  signal: AbortSignal;
  onSpeed: (result: SpeedResult) => void;
  /** Hears the work of each minute of the long run, once it is over. */
  onMinute: (work: Work) => void;
  onStage: (stage: string) => void;
}

export const add = (a: Work, b: Work): Work => ({ positions: a.positions + b.positions, ms: a.ms + b.ms });
export const NO_WORK: Work = { positions: 0, ms: 0 };
export const perSecond = ({ positions, ms }: Work) => ms > 0 ? (positions / ms) * 1000 : 0;

/**
 * Searches one position the way the bot does, but for the whole time: the bot
 * may stop early, when its choice is clear.
 */
export async function think(
  searchers: readonly Searcher[],
  situation: Situation,
  ms: number,
  signal: AbortSignal,
): Promise<Work> {
  const worlds = shares(WORLDS, searchers.length);
  const began = performance.now();
  await Promise.all(searchers.map((searcher, i) =>
    searcher.start({ ...situation, worlds: worlds[i], seed: i + 1 })));
  let positions = 0;
  let elapsed = 0;
  do {
    signal.throwIfAborted();
    const slice = Math.max(1, Math.min(SLICE_MS, ms - elapsed));
    const progress = await Promise.all(searchers.map(searcher =>
      searcher.run({ rounds: Infinity, ms: slice })));
    positions = progress.reduce((sum, { rounds }, i) => sum + rounds * worlds[i], 0);
    elapsed = performance.now() - began;
  } while (elapsed < ms);
  return { positions, ms: elapsed };
}

/** Runs `body` with a pool that is closed afterwards, whatever happens. */
async function withPool(
  bench: Bench,
  size: number,
  body: (searchers: readonly Searcher[], loadMs: number) => Promise<void>,
): Promise<void> {
  const began = performance.now();
  const pool = bench.openPool(size);
  try {
    const searchers = await pool.ready;
    const loadMs = performance.now() - began;
    // The first moments are slower, while the browser is still compiling.
    await think(searchers, bench.positions[0], THINK_MS / 3, bench.signal);
    await body(searchers, loadMs);
  } finally {
    pool.close();
  }
}

export async function measure(bench: Bench, plan: Plan): Promise<void> {
  const { positions, signal } = bench;
  // There and back, so that a phone slowing down does not count against the
  // sizes that come last.
  for (const workers of [...plan.sizes, ...[...plan.sizes].reverse()]) {
    bench.onStage(`Speed with ${workers} worker${workers === 1 ? '' : 's'}`);
    await withPool(bench, workers, async (searchers, loadMs) => {
      let work = NO_WORK;
      for (let i = 0; i < plan.thinks; i++) {
        work = add(work, await think(searchers, positions[i % positions.length], THINK_MS, signal));
      }
      bench.onSpeed({ workers, loadMs, work });
    });
  }
  if (plan.longRunMinutes === 0) return;
  await withPool(bench, plan.longRunSize, async searchers => {
    for (let minute = 1; minute <= plan.longRunMinutes; minute++) {
      bench.onStage(`Long run, minute ${minute} of ${plan.longRunMinutes}`);
      let work = NO_WORK;
      // The same positions in the same order each minute.
      for (let i = 0; work.ms < 60_000; i++) {
        work = add(work, await think(searchers, positions[i % positions.length], THINK_MS, signal));
      }
      bench.onMinute(work);
    }
  });
}
