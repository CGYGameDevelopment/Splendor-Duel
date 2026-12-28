import type { SearcherPool } from './searcher';
import { WorkerSearcher } from './workerSearcher';
import modelUrl from './wasm/network.bin?url';
import wasmUrl from './wasm/network.wasm?url';

/** Each worker holds the whole network, some 25 MB, and more rarely get a core each. */
export const MAX_WORKERS = 4;

/** How many workers to use on this device, leaving a core for the page. */
export function defaultPoolSize(): number {
  return Math.min(MAX_WORKERS, Math.max(1, (navigator.hardwareConcurrency || 2) - 1));
}

async function download(url: string): Promise<ArrayBuffer> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`download failed with status ${response.status}`);
  return response.arrayBuffer();
}

/** Starts the bot's workers. */
export function openWorkerPool(maxWorlds: number, size = defaultPoolSize()): SearcherPool {
  const workers = Array.from({ length: size }, () =>
    new WorkerSearcher(new Worker(new URL('./worker.ts', import.meta.url), { type: 'module' })));
  const load = async () => {
    // Downloaded once and copied, rather than by each worker.
    const [wasm, model] = await Promise.all([download(wasmUrl), download(modelUrl)]);
    await Promise.all(workers.map(worker => worker.load(wasm, model, maxWorlds)));
    return workers;
  };
  return { ready: load(), close: () => workers.forEach(worker => worker.terminate()) };
}
