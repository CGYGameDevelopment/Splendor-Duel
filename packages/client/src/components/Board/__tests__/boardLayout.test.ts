import { adjacentCells } from '@splendor-duel/game-engine';
import { SCREEN_CELLS, SCREEN_SPIRAL, toScreen } from '../boardLayout';

const CELLS = Array.from({ length: 25 }, (_, i) => i);
const sorted = (cells: readonly number[]) => [...cells].sort((a, b) => a - b);

describe('the board on screen', () => {
  it('is refilled along the printed path, down from the centre to the bottom right', () => {
    expect(SCREEN_SPIRAL).toEqual([
      12, 17, 16, 11, 6, 7, 8, 13, 18, 23, 22, 21, 20, 15, 10, 5, 0, 1, 2, 3, 4, 9, 14, 19, 24,
    ]);
  });

  it('puts every cell where it belongs', () => {
    expect(SCREEN_CELLS.map(toScreen)).toEqual(CELLS);
  });

  it('keeps all neighbours together', () => {
    for (const cell of CELLS) {
      expect(sorted(adjacentCells(cell).map(toScreen))).toEqual(sorted(adjacentCells(toScreen(cell))));
    }
  });
});
