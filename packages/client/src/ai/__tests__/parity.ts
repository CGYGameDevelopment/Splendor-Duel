import { gunzipSync } from 'node:zlib';
import { ACTION_SPACE_SIZE, actionIndex } from '../actionSpace';
import { withKnownReserves } from '../clientState';
import type { Network } from '../network';
import { N_CARD_SLOTS, OBS_DIM, encode } from '../observation';
import { searchableMoves } from '../search';
import type { Situation } from '../search';

/** A situation and what Python makes of it; see scripts/make_parity.py. */
interface ParityCase extends Situation {
  obs: string;
  cardIds: string;
  logits: string;
  belief: string;
  value: number;
}

export interface ParityReport {
  positions: number;
  /** Positions whose network inputs differ in any bit. */
  inputMismatches: number;
  /** The largest differences: of a legal move's probability, the value and a belief's log-odds. */
  probability: number;
  value: number;
  belief: number;
  /** Positions where both rate the same legal move highest. */
  sameBestMove: number;
}

const bytes = (text: string) => new Uint8Array(Buffer.from(text, 'base64')).buffer;

function softmax(scores: number[]): number[] {
  const top = Math.max(...scores);
  const odds = scores.map(score => Math.exp(score - top));
  const total = odds.reduce((sum, x) => sum + x, 0);
  return odds.map(x => x / total);
}

const largestGap = (a: ArrayLike<number>, b: ArrayLike<number>) =>
  Array.from(a).reduce((most, x, i) => Math.max(most, Math.abs(x - b[i])), 0);

export function readCases(file: Buffer): ParityCase[] {
  return JSON.parse(gunzipSync(file).toString()) as ParityCase[];
}

export function compareWithPython(network: Network, cases: readonly ParityCase[], batch: number): ParityReport {
  const report = {
    positions: cases.length, inputMismatches: 0, probability: 0, value: 0, belief: 0, sameBestMove: 0,
  };
  for (let from = 0; from < cases.length; from += batch) {
    const chunk = cases.slice(from, from + batch);
    const states = chunk.map(({ view, known }) => withKnownReserves(view, known));
    states.forEach((state, row) =>
      encode(state, [...chunk[row].known, ...chunk[row].shown], network.obs, network.cardIds, row));
    chunk.forEach((expected, row) => {
      const ours = [
        network.obs.slice(row * OBS_DIM, (row + 1) * OBS_DIM),
        network.cardIds.slice(row * N_CARD_SLOTS, (row + 1) * N_CARD_SLOTS),
      ].map(array => Buffer.from(array.buffer).toString('base64'));
      if (ours[0] !== expected.obs || ours[1] !== expected.cardIds) report.inputMismatches++;
    });
    network.evaluate(chunk.length, true);
    chunk.forEach((expected, row) => {
      const legal = searchableMoves(states[row]).map(actionIndex);
      const theirLogits = new Float32Array(bytes(expected.logits));
      const theirs = legal.map(i => theirLogits[i]);
      const ours = legal.map(i => network.logits[row * ACTION_SPACE_SIZE + i]);
      report.probability = Math.max(report.probability, largestGap(softmax(ours), softmax(theirs)));
      report.value = Math.max(report.value, Math.abs(Math.tanh(network.values[row]) - expected.value));
      const theirBelief = new Float32Array(bytes(expected.belief));
      const ourBelief = network.beliefs.slice(row * theirBelief.length, (row + 1) * theirBelief.length);
      report.belief = Math.max(report.belief, largestGap(ourBelief, theirBelief));
      if (ours.indexOf(Math.max(...ours)) === theirs.indexOf(Math.max(...theirs))) report.sameBestMove++;
    });
  }
  return report;
}
