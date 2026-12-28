import { nextRandom } from '@splendor-duel/game-engine';
import type { Action, Seed } from '@splendor-duel/game-engine';
import type { Network } from './network';
import { Search } from './search';
import type { Situation } from './search';

/** One worker's share of a decision. */
export interface SearchJob extends Situation {
  worlds: number;
  seed: Seed;
}

export interface Budget {
  rounds: number;
  ms: number;
}

export interface Progress {
  /** Visits of each move so far, in the order `start` returned them. */
  visits: readonly number[];
  /** Rounds completed so far. */
  rounds: number;
}

/**
 * Searches one decision, in slices, so that whoever is in charge can stop when
 * the time is up or the answer is clear.
 */
export interface Searcher {
  /** Begins a search, dropping the last one. Returns the moves considered. */
  start(job: SearchJob): Promise<readonly Action[]>;
  /** Continues for up to `budget`, whichever part of it runs out first. */
  run(budget: Budget): Promise<Progress>;
}

/** Searchers that share a decision. */
export interface SearcherPool {
  /** Resolves once all of them are ready to search. */
  ready: Promise<readonly Searcher[]>;
  close(): void;
}

/** Does the work on the thread it is called from. */
export class LocalSearcher implements Searcher {
  private search: Search | null = null;
  private rounds = 0;

  constructor(private readonly network: Network) {}

  start({ worlds, seed: first, ...situation }: SearchJob): Promise<readonly Action[]> {
    let seed = first;
    const random = () => {
      const drawn = nextRandom(seed);
      seed = drawn.seed;
      return drawn.value;
    };
    this.search = new Search(this.network, situation, worlds, random);
    this.rounds = 0;
    return Promise.resolve(this.search.actions);
  }

  run(budget: Budget): Promise<Progress> {
    if (!this.search) return Promise.reject(new Error('No search was started'));
    const end = performance.now() + budget.ms;
    for (let i = 0; i < budget.rounds; i++) {
      this.search.round();
      this.rounds++;
      if (performance.now() >= end) break;
    }
    return Promise.resolve({ visits: Array.from(this.search.visits), rounds: this.rounds });
  }
}
