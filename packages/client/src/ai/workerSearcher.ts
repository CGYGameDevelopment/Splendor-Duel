import type { Action } from '@splendor-duel/game-engine';
import type { NetworkCode } from './network';
import type { Budget, Progress, SearchJob, Searcher } from './searcher';
import type { WorkerCall, WorkerReply, WorkerRequest } from './worker';

/** The part of a Web Worker used here. */
export type WorkerPort = Pick<Worker, 'onmessage' | 'onerror' | 'postMessage' | 'terminate'>;

/**
 * How long a worker may be silent before it counts as dead, in seconds. No call
 * takes a slow phone more than a fraction of this.
 */
export const PATIENCE = 8;

interface PendingCall {
  resolve: (result: never) => void;
  reject: (error: Error) => void;
  watchdog: ReturnType<typeof setInterval>;
}

/**
 * Searches in a worker. Once the worker has failed, by an error or by silence,
 * every call is refused: a new one has to be started in its place.
 */
export class WorkerSearcher implements Searcher {
  private readonly pending = new Map<number, PendingCall>();
  private lastId = 0;
  private failure: Error | null = null;

  constructor(private readonly worker: WorkerPort) {
    worker.onmessage = ({ data }: MessageEvent<WorkerReply>) => {
      const call = this.pending.get(data.id);
      if (!call) return;
      this.pending.delete(data.id);
      clearInterval(call.watchdog);
      if (data.ok) call.resolve(data.result as never);
      else call.reject(new Error(data.message));
    };
    // May come before the first call, when the worker's file is missing.
    worker.onerror = event => this.fail(new Error(event.message || 'a worker could not start'));
  }

  load(code: NetworkCode, model: ArrayBuffer, maxWorlds: number): Promise<null> {
    return this.call<null>({ type: 'load', code, model, maxWorlds });
  }

  start(job: SearchJob): Promise<readonly Action[]> {
    return this.call<readonly Action[]>({ type: 'start', job });
  }

  run(budget: Budget): Promise<Progress> {
    return this.call<Progress>({ type: 'run', budget });
  }

  terminate(): void {
    this.fail(new Error('the worker was closed'));
  }

  private fail(error: Error): void {
    this.failure ??= error;
    this.worker.terminate();
    this.pending.forEach(call => {
      clearInterval(call.watchdog);
      call.reject(error);
    });
    this.pending.clear();
  }

  private call<T>(call: WorkerCall): Promise<T> {
    if (this.failure) return Promise.reject(this.failure);
    const id = ++this.lastId;
    return new Promise<T>((resolve, reject) => {
      // Counted in ticks, not by the clock: while the phone has the page paused
      // the worker is paused too, and that must not count against it.
      let ticks = 0;
      const watchdog = setInterval(() => {
        if (++ticks >= PATIENCE) this.fail(new Error('a worker stopped answering'));
      }, 1000);
      this.pending.set(id, { resolve, reject, watchdog });
      this.worker.postMessage({ ...call, id } satisfies WorkerRequest);
    });
  }
}
