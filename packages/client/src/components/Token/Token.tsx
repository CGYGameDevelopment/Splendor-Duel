import type { TokenColor } from '@splendor-duel/game-engine';
import { tokenPicture } from '../Gem/art';
import styles from './Token.module.css';

/**
 * A physical token: a stone on an enamelled disc, or a gold coin. The picture
 * is the whole piece; this adds the interaction states and the count badge.
 */

const TOKEN_LABEL: Record<TokenColor, string> = {
  white: 'White gem',
  blue: 'Blue gem',
  green: 'Green gem',
  red: 'Red gem',
  black: 'Black gem',
  pearl: 'Pearl',
  gold: 'Gold',
};

export type TokenSize = 'sm' | 'md' | 'lg';

export interface TokenProps {
  color: TokenColor;
  size?: TokenSize;
  /** Optional badge with the count (used in player pools and card costs). */
  count?: number;
  selected?: boolean;
  dimmed?: boolean;
  onClick?: () => void;
  title?: string;
}

export function Token({ color, size = 'md', count, selected, dimmed, onClick, title }: TokenProps) {
  const cls = [
    styles.token,
    styles[`size-${size}`],
    onClick && styles.clickable,
    selected && styles.selected,
    dimmed && styles.dimmed,
  ].filter(Boolean).join(' ');

  const node = (
    <span
      className={cls}
      onClick={onClick}
      title={title ?? TOKEN_LABEL[color]}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      onKeyDown={onClick ? (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onClick();
        }
      } : undefined}
    >
      <img src={tokenPicture(color)} alt={TOKEN_LABEL[color]} draggable={false} />
    </span>
  );

  if (count !== undefined && count > 1) {
    return (
      <span className={styles.wrap}>
        {node}
        <span className={styles.badge}>{count}</span>
      </span>
    );
  }
  return node;
}
