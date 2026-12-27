/** Prints how closely the browser bot's port agrees with a file from make_parity.py. */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { compareWithPython, readCases } from '../src/ai/__tests__/parity';
import { readNetwork } from '../src/ai/__tests__/readNetwork';

const BATCH = 16;

readNetwork(fileURLToPath(new URL('../src/ai/wasm', import.meta.url)), BATCH)
  .then(network => console.log(compareWithPython(network, readCases(readFileSync(process.argv[2])), BATCH)))
  .catch((error: unknown) => {
    console.error(error);
    process.exit(1);
  });
