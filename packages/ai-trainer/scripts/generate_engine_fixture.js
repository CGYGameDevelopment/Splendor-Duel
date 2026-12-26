/**
 * Records games from the TypeScript engine for tests/test_engine_parity.py.
 *
 * The Python trainer carries a compiled port of the rules (engine.py). This
 * writes the engine's own account of a set of seeded games -- every action and
 * the resulting state and legal moves -- so the port can be checked against it.
 * Some steps also carry the sanitised state the game server would send the
 * player to move, which is what the bot has to decode (client_state.py).
 *
 * Actions are chosen by a policy biased towards purchases: uniformly random
 * play rarely buys anything beyond level 1, so it seldom reaches the royal
 * cards, the abilities or a crown or single-colour victory.
 *
 * Usage (after building the game-engine and protocol packages):
 *   node packages/ai-trainer/scripts/generate_engine_fixture.js [games] [out.json.gz]
 */
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const engine = require('../../game-engine/dist/index.js');
const { toClientState } = require('../../protocol/dist/index.js');

const games = Number(process.argv[2] ?? 12);
const out =
  process.argv[3] ?? path.join(__dirname, '..', 'tests', 'fixtures', 'engine_games.json.gz');

const COLORS = ['white', 'blue', 'green', 'red', 'black', 'pearl', 'gold'];
const pool = (tokens) => COLORS.map((c) => tokens[c]);
const ids = (cards) => cards.map((c) => c.id);

/** The facts the port must agree on, in a compact and order-stable form. */
function snapshot(s) {
  return {
    board: s.board.map((c) => (c === null ? 7 : COLORS.indexOf(c))),
    bag: pool(s.bag),
    pyramid: [s.pyramid.level1, s.pyramid.level2, s.pyramid.level3].map(ids),
    decks: [s.decks.level1, s.decks.level2, s.decks.level3].map((d) => d.length),
    royals: ids(s.royalDeck).sort(),
    privileges: s.privileges,
    current: s.currentPlayer,
    phase: s.phase,
    repeat: s.repeatTurn,
    ability: s.pendingAbility,
    winner: s.winner,
    winCondition: s.winCondition,
    rng: s.rngSeed,
    players: s.players.map((p) => ({
      tokens: pool(p.tokens),
      bonuses: Object.values(engine.playerBonuses(p)),
      colorPrestige: Object.values(engine.prestigeByColor(p)),
      reserved: ids(p.reservedCards),
      purchased: ids(p.purchasedCards).sort((a, b) => a - b),
      royals: ids(p.royalCards).sort(),
      privileges: p.privileges,
      crowns: p.crowns,
      prestige: p.prestige,
    })),
  };
}

function choose(moves, random) {
  const buys = moves.filter((m) => m.type === 'PURCHASE_CARD');
  if (buys.length > 0 && random() < 0.8) return buys[Math.floor(random() * buys.length)];
  const lines = moves.filter((m) => m.type === 'TAKE_TOKENS' && m.indices.length === 3);
  if (lines.length > 0 && random() < 0.6) return lines[Math.floor(random() * lines.length)];
  return moves[Math.floor(random() * moves.length)];
}

/** Client states are bulky: keep a sample, plus every one from a rarer phase. */
const COMMON_PHASES = ['optional_privilege', 'optional_replenish', 'mandatory'];
function step(state, action, index) {
  const recorded = { action, legal: engine.legalMoves(state), state: snapshot(state) };
  if (index % 10 === 0 || !COMMON_PHASES.includes(state.phase)) {
    recorded.client = toClientState(state, state.currentPlayer);
  }
  return recorded;
}

const record = [];
for (let g = 0; g < games; g++) {
  const seed = (Math.imul(g + 1, 0x9e3779b1) ^ 0x5bd1e995) | 0;
  let state = engine.createInitialState(true, seed);
  let choiceSeed = g + 1;
  const random = () => {
    const drawn = engine.nextRandom(choiceSeed);
    choiceSeed = drawn.seed;
    return drawn.value;
  };
  const steps = [step(state, null, 0)];
  while (state.phase !== 'game_over' && steps.length < 1500) {
    const action = choose(engine.legalMoves(state), random);
    state = engine.reducer(state, action);
    steps.push(step(state, action, steps.length));
  }
  record.push({ seed, steps });
}

fs.writeFileSync(out, zlib.gzipSync(JSON.stringify(record), { level: 9 }));
console.log(`${games} games, ${record.reduce((n, g) => n + g.steps.length, 0)} states -> ${out}`);
