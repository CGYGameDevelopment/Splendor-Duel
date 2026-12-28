import { BOARD_WIDTH, indexToCoord } from '@splendor-duel/game-engine';
import { SCREEN_SPIRAL } from './boardLayout';
import styles from './Board.module.css';

const centreOf = (cell: number) => {
  const [row, col] = indexToCoord(cell);
  return { x: col + 0.5, y: row + 0.5 };
};

const STOPS = SCREEN_SPIRAL.map(centreOf);

/** The way the board is refilled, one unit to a cell, with an arrow per step. */
export function BoardPath() {
  return (
    <svg className={styles.path} viewBox={`0 0 ${BOARD_WIDTH} ${BOARD_WIDTH}`} aria-hidden="true">
      <polyline points={STOPS.map(({ x, y }) => `${x},${y}`).join(' ')} />
      {STOPS.slice(0, -1).map(({ x, y }, i) => {
        const next = STOPS[i + 1];
        const angle = (Math.atan2(next.y - y, next.x - x) * 180) / Math.PI;
        return <path key={i} d="M.1 0-.07-.09v.18z" transform={`translate(${x} ${y}) rotate(${angle})`} />;
      })}
    </svg>
  );
}
