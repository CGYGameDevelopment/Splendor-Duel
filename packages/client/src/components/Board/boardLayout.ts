import { BOARD_WIDTH, SPIRAL_ORDER, coordToIndex, indexToCoord } from '@splendor-duel/game-engine';

/*
 * How the engine's board is turned on screen.
 *
 * The engine's spiral leaves the centre to the right; on the printed board it
 * leaves downwards. That is the same spiral after a quarter turn, which changes
 * no line and no neighbour, so it is shown as printed and the engine is left be.
 */

/** Where the engine's cell is on screen, a quarter turn clockwise. */
export function toScreen(cell: number): number {
  const [row, col] = indexToCoord(cell);
  return coordToIndex(col, BOARD_WIDTH - 1 - row);
}

/** The engine's cells in the order they are laid out, row by row. */
export const SCREEN_CELLS: readonly number[] = [...SPIRAL_ORDER]
  .sort((a, b) => toScreen(a) - toScreen(b));

/** The places on screen that are filled from the bag, in order. */
export const SCREEN_SPIRAL: readonly number[] = SPIRAL_ORDER.map(toScreen);
