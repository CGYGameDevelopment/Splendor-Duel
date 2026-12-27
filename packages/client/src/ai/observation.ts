import {
  COLOR_PRESTIGE_WIN, CROWNS_WIN, JEWEL_CARDS, MAX_RESERVED, PRESTIGE_WIN, TOKEN_COLORS,
  playerBonuses, prestigeByColor,
} from '@splendor-duel/game-engine';
import type { Card, CardAbility, LegalMovesState, Phase, PlayerState } from '@splendor-duel/game-engine';
import { COLOR_INDEX, N_GEMS } from './actionSpace';

/**
 * Game state -> network input: a port of ai_trainer/observation.py, which
 * explains the choice of features. The numbers must match it exactly.
 *
 * Everything is from the view of the player to move. `inSight` lists the ids of
 * cards reserved from the pyramid, by either player, in front of the other. Any
 * other card in the opponent's hand is treated as unknown, even when the state
 * passed in holds it.
 */

const N_CARDS = JEWEL_CARDS.length;
const GOLD = COLOR_INDEX.gold;

const CARD_FEATURES = 37;
const N_PYRAMID = 12;
const SLOT_MINE = N_PYRAMID;
const SLOT_THEIRS = SLOT_MINE + MAX_RESERVED;
const SLOT_PENDING = SLOT_THEIRS + MAX_RESERVED;
export const N_CARD_SLOTS = SLOT_PENDING + 1;
/** The first pyramid slot of each level. */
const PYRAMID_START = [0, 5, 9] as const;
/** Undrawn cards of each level at the start of a game. */
const FULL_DECK = [25, 20, 10] as const;

const PLAYER_FEATURES = 30;

const O_BOARD = N_CARD_SLOTS * CARD_FEATURES;
const O_BOARD_COUNTS = O_BOARD + 25 * 8;
const O_BAG = O_BOARD_COUNTS + 7;
const O_DECKS = O_BAG + 7;
const O_ROYALS = O_DECKS + 3;
const O_TABLE_PRIV = O_ROYALS + 4;
const O_PLAYERS = O_TABLE_PRIV + 1;
const O_PHASE = O_PLAYERS + 2 * PLAYER_FEATURES;
const O_REPEAT = O_PHASE + 7;
const O_PENDING = O_REPEAT + 1;
const O_UNSEEN = O_PENDING + 7;
export const OBS_DIM = O_UNSEEN + N_CARDS;

const EMPTY = 7;
const ABILITY_INDEX: Record<CardAbility, number> = {
  Turn: 0, Token: 1, Take: 2, Privilege: 3, wild: 4, 'wild and turn': 5,
};
/** Every phase with a decision in it; the finished game has no feature. */
const PHASE_INDEX: Record<Exclude<Phase, 'game_over'>, number> = {
  optional_privilege: 0, optional_replenish: 1, mandatory: 2, choose_royal: 3,
  resolve_ability: 4, assign_wild: 5, discard: 6,
};
export const LEVEL_KEYS = ['level1', 'level2', 'level3'] as const;

/** Cost of each card by colour index, gold excluded; by card id. */
const CARD_COST: readonly (readonly number[])[] = (() => {
  const costs: number[][] = [];
  for (const card of JEWEL_CARDS) {
    costs[card.id] = TOKEN_COLORS.slice(0, GOLD).map(color => card.cost[color] ?? 0);
  }
  return costs;
})();
const CARD_LEVEL: readonly number[] = JEWEL_CARDS.reduce<number[]>((levels, card) => {
  levels[card.id] = Number(card.level);
  return levels;
}, []);

const isWild = (card: Card) => card.ability === 'wild' || card.ability === 'wild and turn';

/** What the features need to know of a player, by colour index. */
interface Holdings {
  tokens: number[];
  bonuses: number[];
  colorPrestige: number[];
  crowns: number;
  prestige: number;
}

function holdingsOf(player: PlayerState): Holdings {
  return {
    tokens: TOKEN_COLORS.map(color => player.tokens[color]),
    bonuses: Object.values(playerBonuses(player)),
    colorPrestige: Object.values(prestigeByColor(player)),
    crowns: player.crowns,
    prestige: player.prestige,
  };
}

/** Gems and pearls a player is missing for `card` before spending gold. */
function shortfall(player: Holdings, card: Card): number {
  const cost = CARD_COST[card.id];
  let missing = 0;
  for (let c = 0; c < cost.length; c++) {
    const need = cost[c] - (c < N_GEMS ? player.bonuses[c] : 0) - player.tokens[c];
    if (need > 0) missing += need;
  }
  return missing;
}

/**
 * Whether buying `card` is certain to win at the end of the turn, ignoring the
 * points of a royal card it might also earn.
 */
function winsWith(player: Holdings, card: Card): boolean {
  if (player.prestige + card.points >= PRESTIGE_WIN) return true;
  if (player.crowns + card.crowns >= CROWNS_WIN) return true;
  const own = card.color === null ? -1 : COLOR_INDEX[card.color];
  const wild = isWild(card);
  return player.colorPrestige.some((prestige, c) =>
    (c === own || (wild && player.bonuses[c] > 0)) && prestige + card.points >= COLOR_PRESTIGE_WIN);
}

export function purchaseWins(player: PlayerState, card: Card): boolean {
  return winsWith(holdingsOf(player), card);
}

function encodeCard(card: Card, mine: Holdings, theirs: Holdings, out: Float32Array, at: number): void {
  const cost = CARD_COST[card.id];
  const wild = isWild(card);
  const color = card.color !== null ? COLOR_INDEX[card.color] : wild ? 5 : 6;
  out[at] = 1;
  out[at + 1 + color] = 1;
  out[at + 8] = card.points / 6;
  out[at + 9] = card.bonus / 2;
  if (card.ability) out[at + 10 + ABILITY_INDEX[card.ability]] = 1;
  out[at + 16] = card.crowns / 3;
  for (let c = 0; c < cost.length; c++) {
    out[at + 17 + c] = cost[c] / 8;
    const need = cost[c] - mine.tokens[c] - (c < N_GEMS ? mine.bonuses[c] : 0);
    out[at + 23 + c] = Math.max(0, need) / 8;
  }
  let next = at + 29;
  for (const player of [mine, theirs]) {
    const missing = shortfall(player, card) - player.tokens[GOLD];
    const allowed = !wild || player.bonuses.some(bonus => bonus > 0);
    const crowns = player.crowns + card.crowns;
    out[next] = Number(allowed && missing <= 0);
    out[next + 1] = Math.max(0, missing) / 10;
    out[next + 2] = Number(winsWith(player, card));
    out[next + 3] = Number((player.crowns < 3 && crowns >= 3) || (player.crowns < 6 && crowns >= 6));
    next += 4;
  }
}

/**
 * Per card id: not yet seen by the player to move, so undrawn or drawn blind by
 * the opponent.
 */
export function unseenCards(state: LegalMovesState, inSight: readonly number[]): Uint8Array {
  const unseen = new Uint8Array(N_CARDS + 1).fill(1);
  unseen[0] = 0;
  for (const key of LEVEL_KEYS) for (const card of state.pyramid[key]) unseen[card.id] = 0;
  for (const player of state.players) for (const card of player.purchasedCards) unseen[card.id] = 0;
  for (const card of state.players[state.currentPlayer].reservedCards) unseen[card.id] = 0;
  for (const card of state.players[1 - state.currentPlayer].reservedCards) {
    if (inSight.includes(card.id)) unseen[card.id] = 0;
  }
  return unseen;
}

const deckSize = (state: LegalMovesState, key: (typeof LEVEL_KEYS)[number]) =>
  'deckCounts' in state ? state.deckCounts[key] : state.decks[key].length;

/** Writes position number `row` of a batch into the network's inputs. */
export function encode(
  state: LegalMovesState,
  inSight: readonly number[],
  allObs: Float32Array,
  allCardIds: Int32Array,
  row = 0,
): void {
  const obs = allObs.subarray(row * OBS_DIM, (row + 1) * OBS_DIM).fill(0);
  const cardIds = allCardIds.subarray(row * N_CARD_SLOTS, (row + 1) * N_CARD_SLOTS).fill(0);
  const me = state.players[state.currentPlayer];
  const opponent = state.players[1 - state.currentPlayer];
  const mine = holdingsOf(me);
  const theirs = holdingsOf(opponent);
  const theirKnown = opponent.reservedCards.filter(card => inSight.includes(card.id));

  const place = (cards: readonly Card[], slot: number) => cards.forEach((card, i) => {
    cardIds[slot + i] = card.id;
    encodeCard(card, mine, theirs, obs, (slot + i) * CARD_FEATURES);
  });
  LEVEL_KEYS.forEach((key, level) => place(state.pyramid[key], PYRAMID_START[level]));
  place(me.reservedCards, SLOT_MINE);
  place(theirKnown, SLOT_THEIRS);
  const pending = state.lastPurchasedCard;
  if (pending && pending.level !== 'royal') place([pending], SLOT_PENDING);

  for (let i = 0; i < state.board.length; i++) {
    const token = state.board[i];
    const cell = token === null ? EMPTY : COLOR_INDEX[token];
    obs[O_BOARD + i * 8 + cell] = 1;
    if (cell !== EMPTY) obs[O_BOARD_COUNTS + cell] += 0.25;
  }
  TOKEN_COLORS.forEach((color, c) => { obs[O_BAG + c] = state.bag[color] / 4; });

  // How many cards of each level the opponent holds follows from what is unseen.
  const theirReserved = [0, 0, 0];
  const unseen = unseenCards(state, inSight);
  for (let id = 1; id <= N_CARDS; id++) {
    if (!unseen[id]) continue;
    obs[O_UNSEEN + id - 1] = 1;
    theirReserved[CARD_LEVEL[id] - 1]++;
  }
  for (const card of theirKnown) theirReserved[CARD_LEVEL[card.id] - 1]++;
  LEVEL_KEYS.forEach((key, level) => {
    const size = deckSize(state, key);
    theirReserved[level] -= size;
    obs[O_DECKS + level] = size / FULL_DECK[level];
  });
  for (const card of state.royalDeck) obs[O_ROYALS + card.id - 1] = 1;
  obs[O_TABLE_PRIV] = state.privileges / 3;

  let at = O_PLAYERS;
  for (const [player, holdings] of [[me, mine], [opponent, theirs]] as const) {
    let total = 0;
    holdings.tokens.forEach((count, c) => {
      obs[at + c] = count / 4;
      total += count;
    });
    obs[at + 7] = total / 10;
    for (let c = 0; c < N_GEMS; c++) {
      obs[at + 8 + c] = holdings.bonuses[c] / 5;
      obs[at + 13 + c] = holdings.colorPrestige[c] / 10;
    }
    obs[at + 18] = player.prestige / 20;
    obs[at + 19] = player.crowns / 10;
    obs[at + 20] = Number(player.crowns >= 3);
    obs[at + 21] = Number(player.crowns >= 6);
    obs[at + 22] = player.privileges / 3;
    if (player === me) {
      for (const card of me.reservedCards) obs[at + 22 + CARD_LEVEL[card.id]] += 1 / 3;
    } else {
      for (let level = 0; level < 3; level++) obs[at + 23 + level] = theirReserved[level] / 3;
    }
    for (const card of player.royalCards) obs[at + 26 + card.id - 1] = 1;
    at += PLAYER_FEATURES;
  }

  if (state.phase !== 'game_over') obs[O_PHASE + PHASE_INDEX[state.phase]] = 1;
  obs[O_REPEAT] = Number(state.repeatTurn);
  if (state.pendingAbility) obs[O_PENDING + ABILITY_INDEX[state.pendingAbility]] = 1;
  obs[O_PENDING + 6] = Number(state.pendingCrownCheck);
}
