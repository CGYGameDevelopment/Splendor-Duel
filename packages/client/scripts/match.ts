/**
 * Plays the browser bot against the Python bot, with the TypeScript engine as
 * referee. Every deal is played from both seats.
 *
 *   npx tsx packages/client/scripts/match.ts --deals 100
 *   npx tsx packages/client/scripts/match.ts --deals 20 --jobs 1 --threads 4 --rounds 2048 --ms 1500
 *
 * Needs the engine and protocol built, and a Python with ai-trainer installed
 * (--python). --record writes each decision to a file for make_parity.py.
 */
import { fork, spawn } from 'node:child_process';
import type { ChildProcess } from 'node:child_process';
import { appendFileSync, rmSync } from 'node:fs';
import { cpus } from 'node:os';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { applyAction, createInitialState } from '@splendor-duel/game-engine';
import type { Action, PlayerId } from '@splendor-duel/game-engine';
import { toClientState } from '@splendor-duel/protocol';
import { readNetwork } from '../src/ai/__tests__/readNetwork';
import { chooseAction } from '../src/ai/chooseAction';
import { rememberReserves } from '../src/ai/clientState';
import { LocalSearcher } from '../src/ai/searcher';
import type { Budget, Progress, SearchJob, Searcher } from '../src/ai/searcher';
import { searchableMoves } from '../src/ai/search';
import type { Situation } from '../src/ai/search';

const HERE = path.dirname(fileURLToPath(import.meta.url));

const { values: options } = parseArgs({
  options: {
    deals: { type: 'string', default: '20' },
    'first-deal': { type: 'string', default: '1' },
    jobs: { type: 'string', default: String(cpus().length) }, // games at once
    threads: { type: 'string', default: '1' }, // searchers per game, as the page's workers
    worlds: { type: 'string', default: '16' },
    rounds: { type: 'string', default: '32' },
    ms: { type: 'string', default: 'Infinity' },
    'python-worlds': { type: 'string', default: '16' },
    'python-rounds': { type: 'string', default: '32' },
    checkpoint: {
      type: 'string',
      default: path.join(HERE, '../../ai-trainer/models/splendor-duel.pt'),
    },
    python: { type: 'string', default: 'python3' },
    record: { type: 'string' },
    role: { type: 'string', default: 'main' },
  },
});

const localSearcher = async () =>
  new LocalSearcher(await readNetwork(path.join(HERE, '../src/ai/wasm'), Number(options.worlds)));

// ─── Searchers in processes of their own, standing in for the page's workers ──

type Request = { start: SearchJob } | { run: Budget };

function searcherProcess(): { searcher: Searcher; process: ChildProcess } {
  const child = fork(fileURLToPath(import.meta.url), [...process.argv.slice(2), '--role', 'searcher']);
  const ask = <T>(request: Request) => new Promise<T>((resolve, reject) => {
    child.once('message', reply => resolve(reply as T));
    child.send(request, error => { if (error) reject(error); });
  });
  return {
    process: child,
    searcher: {
      start: start => ask<readonly Action[]>({ start }),
      run: run => ask<Progress>({ run }),
    },
  };
}

async function serveSearches(): Promise<void> {
  const searcher = await localSearcher();
  process.on('message', (request: Request) => {
    const reply: Promise<unknown> = 'start' in request ? searcher.start(request.start) : searcher.run(request.run);
    void reply.then(answer => process.send!(answer));
  });
}

// ─── Games ───────────────────────────────────────────────────────────────────

type Player = (situation: Situation) => Promise<Action | null>;

interface GameResult {
  won: boolean;
  decisions: number;
  ms: number;
}

async function playGame(deal: number, browserSeat: PlayerId, players: [Player, Player]): Promise<GameResult> {
  let state = createInitialState(true, Math.imul(deal, 0x9e3779b1));
  let taken: [readonly number[], readonly number[]] = [[], []];
  let decisions = 0;
  let ms = 0;
  while (state.phase !== 'game_over') {
    const me = state.currentPlayer;
    const view = toClientState(state, me);
    const situation = { view, known: taken[1 - me], shown: taken[me] };
    const real = searchableMoves(view).length > 1;
    if (real && options.record) appendFileSync(options.record, JSON.stringify(situation) + '\n');
    const began = performance.now();
    const action = await players[me](situation);
    if (real && me === browserSeat) {
      decisions++;
      ms += performance.now() - began;
    }
    const result = applyAction(state, action);
    if (!result.ok) throw new Error(`Player ${me}: ${result.error.reason} ${JSON.stringify(action)}`);
    state = result.state;
    const after = toClientState(state, me);
    taken = [rememberReserves(taken[0], 0, view, after), rememberReserves(taken[1], 1, view, after)];
  }
  return { won: state.winner === browserSeat, decisions, ms };
}

/** Plays every `jobs`-th deal, sending each result to the parent. */
async function playShare(job: number): Promise<void> {
  const threads = Number(options.threads);
  const helpers = threads > 1 ? Array.from({ length: threads }, searcherProcess) : [];
  const searchers = threads > 1 ? helpers.map(h => h.searcher) : [await localSearcher()];
  const effort = {
    worlds: Number(options.worlds), rounds: Number(options.rounds), ms: Number(options.ms),
  };
  let seed = job * 7919;
  const browser: Player = situation => chooseAction(searchers, situation, effort, seed++);

  const child = spawn(options.python, [
    path.join(HERE, 'python_player.py'), options.checkpoint,
    options['python-worlds'], options['python-rounds'], String(job),
  ], { stdio: ['pipe', 'pipe', 'inherit'] });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  const python: Player = async situation => {
    child.stdin.write(JSON.stringify(situation) + '\n');
    const { value, done } = await lines.next();
    if (done) throw new Error('The Python bot stopped');
    return JSON.parse(value) as Action | null;
  };

  const first = Number(options['first-deal']);
  for (let deal = first + job; deal < first + Number(options.deals); deal += Number(options.jobs)) {
    const seated0 = await playGame(deal, 0, [browser, python]);
    const seated1 = await playGame(deal, 1, [python, browser]);
    process.send!([seated0, seated1]);
  }
  child.kill();
  helpers.forEach(h => h.process.kill());
  process.disconnect();
}

async function main(): Promise<void> {
  if (options.record) rmSync(options.record, { force: true });
  const pairs: GameResult[][] = [];
  const report = () => {
    const games = pairs.flat();
    const rates = pairs.map(pair => pair.filter(g => g.won).length / 2);
    const mean = rates.reduce((a, b) => a + b, 0) / rates.length;
    // From the spread between deals: the two games of a deal are not independent.
    const variance = rates.reduce((sum, r) => sum + (r - mean) ** 2, 0) / rates.length;
    const margin = 1.96 * Math.sqrt(variance / rates.length);
    const [first, second] = [0, 1].map(seat => pairs.filter(pair => pair[seat].won).length);
    const decisions = games.reduce((sum, g) => sum + g.decisions, 0);
    const ms = games.reduce((sum, g) => sum + g.ms, 0);
    return `browser bot won ${first + second} of ${games.length} (${(100 * mean).toFixed(1)}% `
      + `+/- ${(100 * margin).toFixed(1)}%), ${first} going first and ${second} second; `
      + `${(ms / decisions).toFixed(0)} ms per decision`;
  };
  await Promise.all(Array.from({ length: Number(options.jobs) }, (_, job) => new Promise<void>((resolve, reject) => {
    const child = fork(fileURLToPath(import.meta.url), [...process.argv.slice(2), '--role', String(job)]);
    child.on('message', pair => {
      pairs.push(pair as GameResult[]);
      if (pairs.length % 10 === 0) console.log(report());
    });
    child.on('exit', code => (code ? reject(new Error(`Job ${job} failed`)) : resolve()));
  })));
  console.log(`Final: ${report()}`);
}

const work = options.role === 'main' ? main()
  : options.role === 'searcher' ? serveSearches()
  : playShare(Number(options.role));
work.catch((error: unknown) => {
  console.error(error);
  process.exit(1);
});
