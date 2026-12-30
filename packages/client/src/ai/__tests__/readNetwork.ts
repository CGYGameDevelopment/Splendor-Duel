import { readFileSync } from 'node:fs';
import path from 'node:path';
import { loadNetwork } from '../network';
import type { Network } from '../network';

/** The shipped network, read from `folder` (src/ai/wasm) where the page would download it. */
export function readNetwork(folder: string, maxBatch: number): Promise<Network> {
  const read = (name: string) => new Uint8Array(readFileSync(path.join(folder, name))).buffer;
  const code = { relaxed: read('network.wasm'), plain: read('network-plain.wasm') };
  return loadNetwork(code, read('network.bin'), maxBatch);
}
