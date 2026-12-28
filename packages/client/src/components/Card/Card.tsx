import type { ReactNode } from 'react';
import type { Card as CardType, TokenColor } from '@splendor-duel/game-engine';
import { TOKEN_COLORS } from '@splendor-duel/game-engine';
import { Gem } from '../Gem/Gem';
import { Icon } from '../Icon/Icon';
import { abilityOf, describeCard, lookOf } from './abilities';
import { CardArt } from './CardArt';
import { DeckArt } from './DeckArt';
import { CardActions } from './CardActions';
import type { CardAction } from './CardActions';
import styles from './Card.module.css';

export interface CardProps {
  card: CardType;
  canBuy?: boolean;
  canReserve?: boolean;
  onBuy?: () => void;
  onReserve?: () => void;
}

/**
 * A jewel card.
 *
 * Every dimension inside the card is a multiple of `--card-w`, which the
 * container sets. That is what lets the same component serve the pyramid and
 * the reserved row at different sizes without a size prop.
 *
 * Layout mirrors the physical card: a band in the card's colour carrying the
 * prestige and the bonus, a scene with crowns and ability in the middle, cost
 * along the bottom. The touch sheet spells the pictures out.
 */
export function Card({ card, canBuy, canReserve, onBuy, onReserve }: CardProps) {
  const actions: CardAction[] = [];
  if (canBuy && onBuy) actions.push({ label: 'Buy', primary: true, onSelect: onBuy });
  if (canReserve && onReserve) actions.push({ label: 'Reserve', onSelect: onReserve });

  return (
    <CardFace card={card} affordable={canBuy}>
      <CardActions
        title={`Level ${card.level} card`}
        actions={actions}
        preview={<CardFace card={card} />}
        notes={describeCard(card)}
      />
    </CardFace>
  );
}

interface CardFaceProps {
  card: CardType;
  affordable?: boolean;
  children?: ReactNode;
}

function CardFace({ card, affordable, children }: CardFaceProps) {
  const look = lookOf(card);
  const ability = abilityOf(card);

  const cls = [
    styles.card,
    styles[look],
    affordable && styles.affordable,
  ].filter(Boolean).join(' ');

  const costEntries = TOKEN_COLORS
    .map(c => [c, card.cost[c] ?? 0] as [TokenColor, number])
    .filter(([, n]) => n > 0);

  return (
    <div className={cls}>
      <div className={styles.band}>
        <span className={styles.points}>{card.points > 0 ? card.points : ''}</span>
        <span className={styles.bonus}>
          {look !== 'plain' && Array.from({ length: card.bonus }).map((_, i) => (
            <Gem key={i} color={look} label={`${look} bonus`} />
          ))}
        </span>
      </div>

      <div className={styles.middle}>
        <CardArt card={card} />
        {(card.crowns > 0 || ability) && (
          <span className={styles.marks}>
            {Array.from({ length: card.crowns }).map((_, i) => (
              <Icon key={i} name="crown" label={i === 0 ? `${card.crowns} crown${card.crowns === 1 ? '' : 's'}` : undefined} />
            ))}
            {ability && <Icon name={ability.icon} label={ability.label} />}
          </span>
        )}
      </div>

      <div className={styles.cost}>
        {costEntries.map(([c, n]) => (
          <span key={c} className={`${styles.pip} ${styles[`pip-${c}`]}`} title={`${n} ${c}`}>{n}</span>
        ))}
      </div>

      {children}
    </div>
  );
}

// ─── Face-down deck ──────────────────────────────────────────────────────────

export interface CardBackProps {
  level: 1 | 2 | 3;
  remaining: number;
  canReserve?: boolean;
  onReserve?: () => void;
}

export function CardBack({ level, remaining, canReserve, onReserve }: CardBackProps) {
  return (
    <CardBackFace level={level} remaining={remaining}>
      {canReserve && onReserve && (
        <CardActions
          title={`Level ${level} deck`}
          actions={[{ label: 'Reserve top', onSelect: onReserve }]}
          preview={<CardBackFace level={level} remaining={remaining} />}
        />
      )}
    </CardBackFace>
  );
}

function CardBackFace({ level, remaining, children }: {
  level: 1 | 2 | 3;
  remaining: number;
  children?: ReactNode;
}) {
  return (
    <div className={`${styles.card} ${styles.back}`} data-level={level} title={`Level ${level} deck`}>
      <DeckArt level={level} />
      <span className={styles.backLevel}>{level}</span>
      <span className={styles.backCount}>{remaining} left</span>
      {children}
    </div>
  );
}

// ─── Empty pyramid slot ─────────────────────────────────────────────────────

export function EmptyCardSlot() {
  return <div className={`${styles.card} ${styles.empty}`} />;
}
