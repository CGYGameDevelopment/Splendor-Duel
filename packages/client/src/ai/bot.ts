import type { Action, Seed } from '@splendor-duel/game-engine';
import { chooseAction } from './chooseAction';
import type { Effort } from './chooseAction';
import type { Situation } from './search';
import type { SearcherPool } from './searcher';

/** Tries per decision before giving up. */
const ATTEMPTS = 3;
/** Before trying again, for a dropped connection to come back. */
const RETRY_MS = 1000;

/** The AI and the workers it thinks with, which it replaces if they fail. */
export class Bot {
  private pool: SearcherPool;

  /** `onLoaded` hears whether the workers are ready, each time that changes. */
  constructor(
    private readonly openPool: () => SearcherPool,
    private readonly onLoaded: (loaded: boolean) => void,
  ) {
    this.pool = this.open();
  }

  /** As chooseAction, starting the decision over with new workers if it fails. */
  async choose(situation: Situation, effort: Effort, seed: Seed, signal: AbortSignal): Promise<Action | null> {
    for (let attempt = 1; ; attempt++) {
      try {
        return await chooseAction(await this.pool.ready, situation, effort, seed, signal);
      } catch (error) {
        if (signal.aborted || attempt === ATTEMPTS) throw error;
        this.close();
        await new Promise(resolve => { setTimeout(resolve, RETRY_MS); });
        signal.throwIfAborted();
        this.pool = this.open();
      }
    }
  }

  close(): void {
    this.pool.close();
    this.onLoaded(false);
  }

  private open(): SearcherPool {
    const pool = this.openPool();
    pool.ready.then(
      () => { if (this.pool === pool) this.onLoaded(true); },
      () => { /* dealt with when there is a move to choose */ },
    );
    return pool;
  }
}
