import type { Card, CardAbility } from '@splendor-duel/game-engine';
import { effectiveCardColor } from '@splendor-duel/game-engine';
import type { IconName } from '../Icon/iconName';

export interface AbilityInfo {
  icon: IconName;
  label: string;
  /** What it does, as in rulebook.md. */
  effect: string;
}

const TURN: AbilityInfo = { icon: 'turn', label: 'Extra turn', effect: 'the next turn is yours again' };

/** The wild part of an ability is not here: it is shown as the card's bonus. */
const ABILITIES: Record<CardAbility, AbilityInfo | null> = {
  Turn: TURN,
  Token: { icon: 'token', label: 'Take gem', effect: "take 1 gem of this card's colour from the board" },
  Take: { icon: 'steal', label: 'Steal', effect: 'take 1 gem or pearl from your opponent' },
  Privilege: { icon: 'scroll', label: 'Privilege', effect: 'take 1 privilege scroll' },
  wild: null,
  'wild and turn': TURN,
};

export const abilityOf = (card: Card): AbilityInfo | null => card.ability && ABILITIES[card.ability];

export type CardLook = NonNullable<ReturnType<typeof effectiveCardColor>> | 'wild' | 'plain';

/** Its colour; 'wild' while that is still to be chosen; 'plain' if it never has one. */
export function lookOf(card: Card): CardLook {
  return effectiveCardColor(card) ?? (card.bonus > 0 ? 'wild' : 'plain');
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** What the pictures on a card mean, in words. */
export function describeCard(card: Card): string[] {
  const look = lookOf(card);
  const ability = abilityOf(card);
  return [
    card.points > 0 ? plural(card.points, 'prestige point') : null,
    look === 'wild' ? 'Wild bonus: takes the colour of a card you already have'
      : look === 'plain' ? 'No gem bonus'
      : `Bonus: ${plural(card.bonus, `${look} gem`)}`,
    card.crowns > 0 ? plural(card.crowns, 'crown') : null,
    ability && `${ability.label}: ${ability.effect}`,
  ].filter(line => line !== null);
}
