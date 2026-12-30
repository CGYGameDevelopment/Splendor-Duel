/** A Web Worker holding its own copy of the network, searching its share of the worlds. */
import type { Action } from '@splendor-duel/game-engine';
import { loadNetwork } from './network';
import type { NetworkCode } from './network';
import { LocalSearcher } from './searcher';
import type { Budget, Progress, SearchJob } from './searcher';

export type WorkerCall =
  | { type: 'load'; code: NetworkCode; model: ArrayBuffer; maxWorlds: number }
  | { type: 'start'; job: SearchJob }
  | { type: 'run'; budget: Budget };

export type WorkerRequest = WorkerCall & { id: number };

export type WorkerReply =
  | { id: number; ok: true; result: readonly Action[] | Progress | null }
  | { id: number; ok: false; message: string };

/** The part of the worker's global scope used here; the DOM types describe a window's. */
const scope = self as unknown as {
  onmessage: ((event: MessageEvent<WorkerRequest>) => void) | null;
  postMessage(reply: WorkerReply): void;
};

let searcher: LocalSearcher | null = null;

async function handle(call: WorkerCall): Promise<readonly Action[] | Progress | null> {
  if (call.type === 'load') {
    searcher = new LocalSearcher(await loadNetwork(call.code, call.model, call.maxWorlds));
    return null;
  }
  if (!searcher) throw new Error('The network is not loaded');
  return call.type === 'start' ? searcher.start(call.job) : searcher.run(call.budget);
}

scope.onmessage = ({ data }) => {
  handle(data).then(
    result => scope.postMessage({ id: data.id, ok: true, result }),
    (error: unknown) => scope.postMessage({
      id: data.id, ok: false, message: error instanceof Error ? error.message : String(error),
    }),
  );
};
