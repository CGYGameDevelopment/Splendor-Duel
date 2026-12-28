import { JEWEL_CARDS } from '@splendor-duel/game-engine';
import type { GameState, PlayerId } from '@splendor-duel/game-engine';
import type { ClientGameState } from '@splendor-duel/protocol';
import { LEVEL_KEYS, unseenCards } from './observation';

/**
 * What the bot makes of the view it is given: a port of
 * ai_trainer/client_state.py, and of `redeal` from search.py.
 *
 * The bot is only ever handed a `ClientGameState`, which leaves out the decks,
 * the random seed and the opponent's hand. It may also remember cards it saw
 * leave the pyramid for that hand.
 */

const pyramidIds = (state: ClientGameState) =>
  LEVEL_KEYS.flatMap(key => state.pyramid[key].map(card => card.id));

/**
 * Port of ReserveMemory: the cards `player` holds that were reserved in plain
 * sight, after the game went from `before` to `after`.
 *
 * A plain value rather than an object that watches the game, so that an undo
 * restores it together with the state it belongs to.
 */
export function rememberReserves(
  known: readonly number[],
  player: PlayerId,
  before: ClientGameState,
  after: ClientGameState,
): readonly number[] {
  const now = after.players[player];
  const left = now.reservedCardCount > before.players[player].reservedCardCount
    ? pyramidIds(before).filter(id => !pyramidIds(after).includes(id))
    : [];
  return [...known, ...left].filter(id => !now.purchasedCards.some(card => card.id === id));
}

export const CARD_BY_ID: ReadonlyMap<number, (typeof JEWEL_CARDS)[number]> =
  new Map(JEWEL_CARDS.map(card => [card.id, card]));

/** The view with the opponent's `known` cards put back in their hand. */
export function withKnownReserves(view: ClientGameState, known: readonly number[]): ClientGameState {
  const them = 1 - view.currentPlayer;
  if (known.length > view.players[them].reservedCardCount) {
    throw new Error('The opponent holds fewer cards than remembered');
  }
  const players: ClientGameState['players'] = [...view.players];
  players[them] = { ...players[them], reservedCards: known.map(id => CARD_BY_ID.get(id)!) };
  return { ...view, players };
}

/** A number in [0, 1), different each call. */
export type Random = () => number;

function shuffle<T>(items: T[], random: Random): T[] {
  const shuffled = [...items];
  for (let i = shuffled.length - 1; i > 0; i--) {
    const j = Math.floor(random() * (i + 1));
    [shuffled[i], shuffled[j]] = [shuffled[j], shuffled[i]];
  }
  return shuffled;
}

/**
 * A full game state with everything the player to move cannot see dealt at
 * random. `view` comes from `withKnownReserves`.
 *
 * `belief` holds the network's log-odds, by card id minus one, that a card is in
 * the opponent's hand; their blind draws are sampled in proportion to it.
 */
export function redeal(
  view: ClientGameState,
  inSight: readonly number[],
  belief: ArrayLike<number>,
  random: Random,
): GameState {
  const unseen = unseenCards(view, inSight);
  const { deckCounts, players: seats, ...table } = view;
  const decks: GameState['decks'] = { level1: [], level2: [], level3: [] };
  const them = 1 - view.currentPlayer;
  const hand = [...seats[them].reservedCards];
  LEVEL_KEYS.forEach((key, i) => {
    const size = deckCounts[key];
    // Whatever is unseen but not in the deck is in the opponent's hand. Adding
    // Gumbel noise and taking the largest samples without replacement in
    // proportion to exp(belief); those go to the end.
    const cards = JEWEL_CARDS.filter(card => card.level === i + 1 && unseen[card.id])
      .map(card => ({ card, key: belief[card.id - 1] - Math.log(-Math.log(random())) }))
      .sort((a, b) => a.key - b.key)
      .map(({ card }) => card);
    decks[key] = shuffle(cards.slice(0, size), random);
    hand.push(...cards.slice(size));
  });
  if (hand.length !== seats[them].reservedCardCount) {
    throw new Error('The cards in view do not add up');
  }
  const players = seats.map(({ reservedCardCount: _count, ...player }, seat) =>
    seat === them ? { ...player, reservedCards: hand } : player) as GameState['players'];
  return { ...table, decks, players, rngSeed: Math.floor(random() * 2 ** 32) | 0 };
}
