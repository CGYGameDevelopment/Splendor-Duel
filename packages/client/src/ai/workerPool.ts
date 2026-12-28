import type { Action } from '@splendor-duel/game-engine';
import type { Budget, Progress, SearchJob, Searcher } from './searcher';
import type { WorkerCall, WorkerReply, WorkerRequest } from './worker';
import modelUrl from './wasm/network.bin?url';
import wasmUrl from './wasm/network.wasm?url';

/** Each worker holds the whole network, some 25 MB, and more rarely get a core each. */
const MAX_WORKERS = 4;

class WorkerSearcher implements Searcher {
  private readonly worker = new Worker(new URL('./worker.ts', import.meta.url), { type: 'module' });
  private readonly waiting = new Map<number, {
    resolve: (result: never) => void;
    reject: (error: Error) => void;
  }>();
  private lastId = 0;

  constructor() {
    this.worker.onmessage = ({ data }: MessageEvent<WorkerReply>) => {
      const call = this.waiting.get(data.id);
      this.waiting.delete(data.id);
      if (data.ok) call?.resolve(data.result as never);
      else call?.reject(new Error(data.message));
    };
    this.worker.onerror = event => {
      const error = new Error(event.message || 'A worker could not start');
      this.waiting.forEach(call => call.reject(error));
      this.waiting.clear();
    };
  }

  load(wasm: ArrayBuffer, model: ArrayBuffer, maxWorlds: number): Promise<null> {
    return this.call<null>({ type: 'load', wasm, model, maxWorlds });
  }

  start(job: SearchJob): Promise<readonly Action[]> {
    return this.call<readonly Action[]>({ type: 'start', job });
  }

  run(budget: Budget): Promise<Progress> {
    return this.call<Progress>({ type: 'run', budget });
  }

  terminate(): void {
    this.worker.terminate();
  }

  private call<T>(call: WorkerCall): Promise<T> {
    const id = ++this.lastId;
    return new Promise<T>((resolve, reject) => {
      this.waiting.set(id, { resolve, reject });
      this.worker.postMessage({ ...call, id } satisfies WorkerRequest);
    });
  }
}

async function download(url: string): Promise<ArrayBuffer> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`download failed with status ${response.status}`);
  return response.arrayBuffer();
}

export interface WorkerPool {
  /** Resolves once the network is downloaded and every worker is ready. */
  ready: Promise<readonly Searcher[]>;
  close(): void;
}

/** Starts the bot's workers, leaving a core for the page. */
export function openWorkerPool(maxWorlds: number): WorkerPool {
  const size = Math.min(MAX_WORKERS, Math.max(1, (navigator.hardwareConcurrency || 2) - 1));
  const workers = Array.from({ length: size }, () => new WorkerSearcher());
  const load = async () => {
    // Downloaded once and copied, rather than by each worker.
    const [wasm, model] = await Promise.all([download(wasmUrl), download(modelUrl)]);
    await Promise.all(workers.map(worker => worker.load(wasm, model, maxWorlds)));
    return workers;
  };
  return { ready: load(), close: () => workers.forEach(worker => worker.terminate()) };
}
