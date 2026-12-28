import type { TokenColor } from '@splendor-duel/game-engine';
import type { ClientGameState } from '@splendor-duel/protocol';
import {
  GEM_COLORS,
  TOKEN_COLORS,
  MAX_TOKENS,
  PRESTIGE_WIN,
  CROWNS_WIN,
  COLOR_PRESTIGE_WIN,
  playerBonuses,
  prestigeByColor,
  totalTokens,
} from '@splendor-duel/game-engine';
import { Token } from '../Token/Token';
import { Card } from '../Card/Card';
import { Icon } from '../Icon/Icon';
import type { IconName } from '../Icon/iconName';
import type { LegalMovesIndex } from '../../actions/legalMovesIndex';
import styles from './PlayerArea.module.css';

export interface PlayerAreaProps {
  state: ClientGameState;
  legal: LegalMovesIndex;
  playerIndex: 0 | 1;
  isViewer: boolean;
  isActive: boolean;
  name: string;
  isMyTurn: boolean;
  onBuyReserved: (cardId: number) => void;
  onTakeOpponentToken?: (color: TokenColor) => void;  // active during resolve_ability/Take
}

const isGemColor = (c: TokenColor): c is (typeof GEM_COLORS)[number] =>
  (GEM_COLORS as TokenColor[]).includes(c);

/**
 * One player's side of the table, in pictures: what each means is in its title.
 * Anything the player has none of is left out or stepped back.
 */
export function PlayerArea({
  state,
  legal,
  playerIndex,
  isViewer,
  isActive,
  name,
  isMyTurn,
  onBuyReserved,
  onTakeOpponentToken,
}: PlayerAreaProps) {
  const player = state.players[playerIndex];
  const bonuses = playerBonuses(player);
  const colorPrestige = prestigeByColor(player);
  const tokenTotal = totalTokens(player.tokens);

  const takeMode =
    !isViewer &&
    isMyTurn &&
    state.phase === 'resolve_ability' &&
    state.pendingAbility === 'Take';

  return (
    <div className={`surface ${styles.player} ${isActive ? styles.active : ''}`}>
      <div className={styles.header}>
        <span className={styles.name}>{name}</span>
        <span className={styles.stats}>
          <Stat icon="prestige" label="Prestige" value={player.prestige} goal={PRESTIGE_WIN} />
          <Stat icon="crown" label="Crowns" value={player.crowns} goal={CROWNS_WIN} />
          <Stat icon="tokens" label="Tokens" value={tokenTotal} goal={MAX_TOKENS} />
          <Stat icon="scroll" label="Privileges" value={player.privileges} />
        </span>
      </div>

      {/*
        One column per colour, so tokens and cards of the same gem line up and
        the columns never shift as counts change.
      */}
      <div className={styles.gemGrid}>
        {TOKEN_COLORS.map(c => {
          const n = player.tokens[c];
          const clickable =
            takeMode && !!onTakeOpponentToken && n > 0 && legal.takeOpponentByColor.has(c);
          return (
            <div key={c} className={styles.column}>
              <span className={`${styles.cell} ${n === 0 ? styles.zero : ''}`}>
                <Token
                  color={c}
                  size="sm"
                  onClick={clickable ? () => onTakeOpponentToken(c) : undefined}
                  title={clickable ? `Take ${c} from opponent` : `${n} ${c}`}
                />
                {n > 0 && <span className={styles.count}>{n}</span>}
              </span>
              {isGemColor(c) && bonuses[c] > 0 && (
                <span
                  className={`${styles.bonus} ${styles[`bonus-${c}`]}`}
                  title={`Cards: ${bonuses[c]} ${c} bonus, ${colorPrestige[c]} of the ${COLOR_PRESTIGE_WIN} prestige in one colour that wins`}
                >
                  {bonuses[c]}
                  {colorPrestige[c] > 0 && (
                    <span className={styles.colorPoints}><Icon name="prestige" />{colorPrestige[c]}</span>
                  )}
                </span>
              )}
            </div>
          );
        })}
      </div>

      {(player.reservedCardCount > 0 || player.royalCards.length > 0) && (
        <div className={styles.cards}>
          {player.reservedCardCount > 0 && (
            <div className={styles.reserved} role="group" aria-label="Reserved cards">
              {isViewer
                ? player.reservedCards.map(card => {
                    const canBuy = isMyTurn && (legal.purchaseByCard.get(card.id)?.length ?? 0) > 0;
                    return (
                      <Card
                        key={card.id}
                        card={card}
                        canBuy={canBuy}
                        onBuy={canBuy ? () => onBuyReserved(card.id) : undefined}
                      />
                    );
                  })
                : Array.from({ length: player.reservedCardCount }).map((_, i) => (
                    <span key={i} className={styles.hiddenCard} title="Face-down reserved card" />
                  ))}
            </div>
          )}
          {player.royalCards.map(card => (
            <span key={card.id} className={styles.royal} title={`Royal card: ${card.points} prestige`}>
              <Icon name="crown" />{card.points}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

function Stat({ icon, label, value, goal }: { icon: IconName; label: string; value: number; goal?: number }) {
  const inWords = `${label}: ${value}${goal === undefined ? '' : ` of ${goal}`}`;
  return (
    <span className={`${styles.stat} ${value === 0 ? styles.zero : ''}`} title={inWords}>
      <Icon name={icon} label={inWords} />
      <span aria-hidden="true">
        {value}{goal !== undefined && <span className={styles.statGoal}>/{goal}</span>}
      </span>
    </span>
  );
}
