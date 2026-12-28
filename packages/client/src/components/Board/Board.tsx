import type { Board as BoardType } from '@splendor-duel/game-engine';
import { SPIRAL_ORDER } from '@splendor-duel/game-engine';
import { Token } from '../Token/Token';
import { woodPicture } from '../Gem/art';
import { BoardHeader } from './BoardHeader';
import type { BoardHeaderProps } from './BoardHeader';
import { BoardPath } from './BoardPath';
import { SCREEN_CELLS } from './boardLayout';
import styles from './Board.module.css';

export type CellMode = 'normal' | 'highlight' | 'dimmed';

export interface BoardProps extends BoardHeaderProps {
  board: BoardType;
  /** Cells that are part of the active selection (rendered with selected style on the token). */
  selected?: Set<number>;
  /** Cells that are interactive (clickable). Pass undefined to disable all clicks. */
  clickable?: Set<number>;
  /** Cells that are dimmed (un-selectable / not in the legal selection space). */
  dimmed?: Set<number>;
  onCellClick?: (index: number) => void;
}

export function Board({ board, selected, clickable, dimmed, onCellClick, ...header }: BoardProps) {
  return (
    <div className={styles.boardWrap} style={{ backgroundImage: `url(${woodPicture})` }}>
      <BoardHeader {...header} />
      <div className={styles.board}>
        {SCREEN_CELLS.map(idx => {
          const cell = board[idx];
          const isSelected = selected?.has(idx) ?? false;
          const isDimmed = dimmed?.has(idx) ?? false;
          const isClickable = clickable?.has(idx) ?? false;

          const cellCls = [
            styles.cell,
            idx === SPIRAL_ORDER[0] && styles.centre,
            isSelected && styles.highlight,
            isClickable && !isSelected && styles.selectable,
            isDimmed && styles.dimmed,
          ].filter(Boolean).join(' ');

          return (
            <div key={idx} className={cellCls}>
              {cell && (
                <Token
                  color={cell}
                  size="md"
                  selected={isSelected}
                  onClick={isClickable && onCellClick ? () => onCellClick(idx) : undefined}
                />
              )}
            </div>
          );
        })}
        <BoardPath />
      </div>
    </div>
  );
}
