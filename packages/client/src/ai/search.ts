import { legalMoves, reducer } from '@splendor-duel/game-engine';
import type { Action, GameState, LegalMovesState, PlayerId } from '@splendor-duel/game-engine';
import type { ClientGameState } from '@splendor-duel/protocol';
import { ACTION_SPACE_SIZE, actionIndex } from './actionSpace';
import { redeal, withKnownReserves } from './clientState';
import type { Random } from './clientState';
import type { Network } from './network';
import { encode } from './observation';

/**
 * Look-ahead search guided by the network: a port of ai_trainer/search.py, which
 * explains the method. Left out are tree reuse, root noise and bf16.
 *
 * Every decision is searched in several worlds: copies of the game with all the
 * hidden cards dealt at random. Each world grows its own tree, and they share
 * the statistics of the first move.
 */

const MAX_CHILDREN = 24;
const MAX_DEPTH = 64;
const C_PUCT = 0.75;
/** An untried move is assumed this much worse than its parent. */
const FPU_REDUCTION = 0.2;

/** What the bot may use to decide. Nothing here is hidden from its seat. */
export interface Situation {
  /** The game as `toClientState` shows it to the player to move. */
  view: ClientGameState;
  /** The opponent's reserved cards that player saw them take from the pyramid. */
  known: readonly number[];
  /** That player's own reserved cards the opponent saw them take. */
  shown: readonly number[];
}

/**
 * The legal moves without SKIP_TO_MANDATORY. It is a shortcut for one or two
 * END_OPTIONAL_PHASE and only splits the odds between identical choices.
 */
export function searchableMoves(state: LegalMovesState): Action[] {
  return legalMoves(state).filter(move => move.type !== 'SKIP_TO_MANDATORY');
}

/** How often each move was tried, and the sum of the results. */
interface Statistics {
  visits: Float64Array;
  wins: Float64Array;
}

interface Node extends Statistics {
  state: GameState;
  /** Cards reserved in plain sight of the other player, by either. */
  inSight: readonly number[];
  player: PlayerId;
  value: number;
  /** The moves considered, best first; none once the game is over. */
  actions: readonly Action[];
  priors: Float64Array;
  children: (Node | undefined)[];
}

const NO_MOVES = { actions: [], priors: new Float64Array(0) };

/** The most probable legal moves and their renormalised probabilities. */
function bestMoves(
  legal: readonly Action[],
  logits: Float32Array,
  row: number,
): { actions: readonly Action[]; priors: Float64Array } {
  const at = row * ACTION_SPACE_SIZE;
  const ranked = legal
    .map(action => ({ action, logit: logits[at + actionIndex(action)] }))
    .sort((a, b) => b.logit - a.logit)
    .slice(0, MAX_CHILDREN);
  const priors = Float64Array.from(ranked, ({ logit }) => Math.exp(logit - ranked[0].logit));
  const total = priors.reduce((sum, prior) => sum + prior, 0);
  return { actions: ranked.map(({ action }) => action), priors: priors.map(prior => prior / total) };
}

/** The move with the highest upper confidence bound. */
function selectMove({ visits, wins }: Statistics, priors: Float64Array, parentValue: number): number {
  let tried = 0;
  for (let k = 0; k < priors.length; k++) tried += visits[k];
  const scale = C_PUCT * Math.sqrt(tried + 1);
  let best = 0;
  let bestScore = -Infinity;
  for (let k = 0; k < priors.length; k++) {
    const q = visits[k] > 0 ? wins[k] / visits[k] : parentValue - FPU_REDUCTION;
    const score = q + (scale * priors[k]) / (1 + visits[k]);
    if (score > bestScore) {
      best = k;
      bestScore = score;
    }
  }
  return best;
}

/** Whether no `remaining` simulations could change which move was tried most. */
export function isSettled(visits: ArrayLike<number>, remaining: number): boolean {
  let top = 0;
  let second = 0;
  for (let k = 0; k < visits.length; k++) {
    if (visits[k] > top) {
      second = top;
      top = visits[k];
    } else if (visits[k] > second) {
      second = visits[k];
    }
  }
  return top - second > remaining;
}

export class Search {
  /** The first moves considered, best prior first. */
  readonly actions: readonly Action[];
  /** Shared by all worlds: how often each of `actions` was tried. */
  readonly visits: Float64Array;
  private readonly wins: Float64Array;
  private readonly roots: Node[];

  constructor(
    private readonly network: Network,
    { view, known, shown }: Situation,
    worlds: number,
    random: Random,
  ) {
    const inSight = [...known, ...shown];
    const seen = withKnownReserves(view, known);
    // The root looks the same in every world, so it is judged once.
    encode(seen, inSight, network.obs, network.cardIds);
    network.evaluate(1, true);
    const root = {
      ...bestMoves(searchableMoves(seen), network.logits, 0),
      inSight,
      player: view.currentPlayer,
      value: Math.tanh(network.values[0]),
    };
    this.actions = root.actions;
    this.visits = new Float64Array(root.actions.length);
    this.wins = new Float64Array(root.actions.length);
    const belief = network.beliefs.slice(0, 67);
    this.roots = Array.from({ length: worlds }, () => ({
      ...root,
      state: redeal(seen, inSight, belief, random),
      children: [],
      visits: this.visits,
      wins: this.wins,
    }));
  }

  /** One simulation in every world, judging the new positions as one batch. */
  round(): void {
    const { network } = this;
    const fresh: { node: Node; legal: Action[] }[] = [];
    const paths = this.roots.map(root => this.descend(root, fresh));
    if (fresh.length > 0) {
      fresh.forEach(({ node }, row) =>
        encode(node.state, node.inSight, network.obs, network.cardIds, row));
      network.evaluate(fresh.length);
      fresh.forEach(({ node, legal }, row) => {
        const { actions, priors } = bestMoves(legal, network.logits, row);
        node.actions = actions;
        node.priors = priors;
        node.visits = new Float64Array(actions.length);
        node.wins = new Float64Array(actions.length);
        node.value = Math.tanh(network.values[row]);
      });
    }
    paths.forEach(backUp);
  }

  /**
   * Walks from a root to a move not tried before and plays it. A selection at
   * the root counts as a loss until its result is in, which spreads the
   * simultaneous simulations out.
   */
  private descend(root: Node, fresh: { node: Node; legal: Action[] }[]): Path {
    const steps: Path['steps'] = [];
    let node = root;
    for (;;) {
      const k = selectMove(node, node.priors, node.value);
      if (node === root) {
        this.visits[k] += 1;
        this.wins[k] -= 1;
      }
      steps.push({ node, k });
      const next = node.children[k];
      if (!next) {
        const { leaf, legal } = play(node, node.actions[k]);
        node.children[k] = leaf;
        if (legal.length > 0) fresh.push({ node: leaf, legal });
        return { steps, leaf };
      }
      node = next;
      // A finished game, or deep enough.
      if (node.actions.length === 0 || steps.length === MAX_DEPTH) return { steps, leaf: node };
    }
  }
}

interface Path {
  steps: { node: Node; k: number }[];
  leaf: Node;
}

/** The position after a move and every forced move that follows. */
function play(parent: Node, first: Action): { leaf: Node; legal: Action[] } {
  let { state, inSight } = parent;
  let legal = [first];
  while (legal.length === 1) {
    const [action] = legal;
    const next = reducer(state, action);
    if (next === state) throw new Error(`The engine refused ${action.type}`);
    if (action.type === 'RESERVE_CARD_FROM_PYRAMID') inSight = [...inSight, action.cardId];
    state = next;
    legal = searchableMoves(state);
  }
  const player = state.currentPlayer;
  const leaf = {
    ...NO_MOVES,
    state,
    inSight,
    player,
    // Replaced by the network's opinion unless the game is over.
    value: state.winner === player ? 1 : -1,
    children: [],
    visits: NO_MOVES.priors,
    wins: NO_MOVES.priors,
  };
  return { leaf, legal };
}

function backUp({ steps, leaf }: Path): void {
  steps.forEach(({ node, k }, depth) => {
    const gain = node.player === leaf.player ? leaf.value : -leaf.value;
    if (depth === 0) {
      node.wins[k] += gain + 1; // and settle the provisional loss
    } else {
      node.visits[k] += 1;
      node.wins[k] += gain;
    }
  });
}
