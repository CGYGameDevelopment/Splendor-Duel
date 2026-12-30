import { ACTION_SPACE_SIZE } from './actionSpace';
import { N_CARD_SLOTS, OBS_DIM } from './observation';

/**
 * The trained network, run by wasm/network.c compiled to WebAssembly.
 *
 * Usage: write positions into `obs` and `cardIds` (see observation.ts), call
 * `evaluate`, and read `logits`, `values` and `beliefs`. All of them are windows
 * onto the module's memory and are overwritten by the next call.
 */
export interface Network {
  readonly obs: Float32Array;
  readonly cardIds: Int32Array;
  /** Per position, a score for each action index; meaningless for illegal ones. */
  readonly logits: Float32Array;
  /** Per position, the expected result for the player to move, before tanh. */
  readonly values: Float32Array;
  /** Per position and card id minus one: log-odds that the opponent holds it. */
  readonly beliefs: Float32Array;
  evaluate(positions: number, wantBeliefs?: boolean): void;
}

interface Exports {
  memory: WebAssembly.Memory;
  inner_width_at(): number;
  init(width: number, depth: number, maxBatch: number): void;
  obs_dim(): number;
  tensors_expected(): number;
  /** In bytes. */
  tensor_size(index: number): number;
  staging_at(): number;
  load_tensor(index: number): void;
  obs_at(): number;
  card_ids_at(): number;
  logits_at(): number;
  values_at(): number;
  beliefs_at(): number;
  evaluate(positions: number, wantBeliefs: number): void;
}

const MAGIC = 0x4e4e4453; // "SDNN"
const FORMAT = 2;
const HEADER_WORDS = 5;
const N_CARDS = 67;

/** network.c compiled twice: with relaxed SIMD, and without for browsers that lack it. */
export interface NetworkCode {
  relaxed: ArrayBuffer;
  plain: ArrayBuffer;
}

/** `model` is the file written by scripts/export_network.py. */
export async function loadNetwork(
  code: NetworkCode,
  model: ArrayBuffer,
  maxBatch: number,
): Promise<Network> {
  const [magic, format, width, depth, obsDim] = new Uint32Array(model, 0, HEADER_WORDS);
  if (magic !== MAGIC || format !== FORMAT) throw new Error('Not a network file this version can read');

  const wasm = WebAssembly.validate(code.relaxed) ? code.relaxed : code.plain;
  const { instance } = await WebAssembly.instantiate(wasm);
  const net = instance.exports as unknown as Exports;
  if (obsDim !== OBS_DIM || net.obs_dim() !== OBS_DIM) {
    throw new Error('The network was trained on a different view of the game');
  }
  const innerWidths = new Uint32Array(model, HEADER_WORDS * 4, depth);
  new Uint32Array(net.memory.buffer, net.inner_width_at(), depth).set(innerWidths);
  net.init(width, depth, maxBatch);

  // Memory does not grow after init, so views onto it stay valid.
  const { buffer } = net.memory;
  let at = (HEADER_WORDS + depth) * 4;
  for (let i = 0; i < net.tensors_expected(); i++) {
    const size = net.tensor_size(i);
    new Uint8Array(buffer, net.staging_at(), size).set(new Uint8Array(model, at, size));
    net.load_tensor(i);
    at += size;
  }
  if (at !== model.byteLength) throw new Error('The network file has the wrong size');

  return {
    obs: new Float32Array(buffer, net.obs_at(), maxBatch * OBS_DIM),
    cardIds: new Int32Array(buffer, net.card_ids_at(), maxBatch * N_CARD_SLOTS),
    logits: new Float32Array(buffer, net.logits_at(), maxBatch * ACTION_SPACE_SIZE),
    values: new Float32Array(buffer, net.values_at(), maxBatch),
    beliefs: new Float32Array(buffer, net.beliefs_at(), maxBatch * N_CARDS),
    evaluate: (positions, wantBeliefs = false) => net.evaluate(positions, Number(wantBeliefs)),
  };
}
