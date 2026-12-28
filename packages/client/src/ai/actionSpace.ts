import { BOARD_SIZE, GEM_COLORS, TOKEN_COLORS, isValidTokenLine } from '@splendor-duel/game-engine';
import type { Action, GemColor, TokenColor } from '@splendor-duel/game-engine';

/**
 * Where the network scores each move: a port of ai_trainer/action_space.py,
 * which documents the layout.
 */

export const ACTION_SPACE_SIZE = 358;

const PURCHASE_CARD = 145;
const RESERVE_PYRAMID = 212;
const RESERVE_DECK = 279;
const ASSIGN_WILD = 282;
const USE_PRIVILEGE = 287;
const REPLENISH = 312;
const END_OPTIONAL = 313;
const SKIP_TO_MANDATORY = 314;
const DISCARD = 315;
const TAKE_FROM_BOARD = 322;
const TAKE_FROM_OPPONENT = 347;
const CHOOSE_ROYAL = 353;
const PASS_MANDATORY = 357;

export const COLOR_INDEX = Object.fromEntries(
  TOKEN_COLORS.map((color, i) => [color, i]),
) as Record<TokenColor, number>;

const lineKey = (cells: readonly number[]) => cells.join();

/** Index of each straight line of one to three cells, shorter ones first. */
const LINE_INDEX: ReadonlyMap<string, number> = (() => {
  const index = new Map<string, number>();
  const add = (cells: number[]) => {
    if (isValidTokenLine(cells)) index.set(lineKey(cells), index.size);
  };
  for (let a = 0; a < BOARD_SIZE; a++) add([a]);
  for (let a = 0; a < BOARD_SIZE; a++) {
    for (let b = a + 1; b < BOARD_SIZE; b++) add([a, b]);
  }
  for (let a = 0; a < BOARD_SIZE; a++) {
    for (let b = a + 1; b < BOARD_SIZE; b++) {
      for (let c = b + 1; c < BOARD_SIZE; c++) add([a, b, c]);
    }
  }
  return index;
})();

const DECK_INDEX = { deck_1: 0, deck_2: 1, deck_3: 2 } as const;

/** The network's index for a move from `legalMoves`. */
export function actionIndex(action: Action): number {
  switch (action.type) {
    case 'TAKE_TOKENS': {
      const line = LINE_INDEX.get(lineKey(action.indices));
      if (line === undefined) throw new Error(`Not a token line: ${lineKey(action.indices)}`);
      return line;
    }
    case 'PURCHASE_CARD': return PURCHASE_CARD + action.cardId - 1;
    case 'RESERVE_CARD_FROM_PYRAMID': return RESERVE_PYRAMID + action.cardId - 1;
    case 'RESERVE_CARD_FROM_DECK': return RESERVE_DECK + DECK_INDEX[action.source];
    case 'ASSIGN_WILD_COLOR': return ASSIGN_WILD + COLOR_INDEX[action.color];
    case 'USE_PRIVILEGE': return USE_PRIVILEGE + action.index;
    case 'REPLENISH_BOARD': return REPLENISH;
    case 'END_OPTIONAL_PHASE': return END_OPTIONAL;
    case 'SKIP_TO_MANDATORY': return SKIP_TO_MANDATORY;
    case 'DISCARD_TOKENS': return DISCARD + COLOR_INDEX[action.color];
    case 'TAKE_TOKEN_FROM_BOARD': return TAKE_FROM_BOARD + action.index;
    case 'TAKE_TOKEN_FROM_OPPONENT': return TAKE_FROM_OPPONENT + COLOR_INDEX[action.color];
    case 'CHOOSE_ROYAL_CARD': return CHOOSE_ROYAL + action.cardId - 1;
    case 'PASS_MANDATORY': return PASS_MANDATORY;
  }
}

export const N_GEMS = (GEM_COLORS satisfies GemColor[]).length;
