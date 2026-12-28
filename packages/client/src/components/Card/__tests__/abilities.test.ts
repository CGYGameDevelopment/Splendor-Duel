import { JEWEL_CARDS } from '@splendor-duel/game-engine';
import type { Card } from '@splendor-duel/game-engine';
import { describeCard, lookOf } from '../abilities';

const find = (test: (card: Card) => boolean) => JEWEL_CARDS.find(test)!;

describe('lookOf', () => {
  it('shows a wild card in its colour once that is chosen', () => {
    const wild = find(card => card.ability === 'wild');
    expect(lookOf(wild)).toBe('wild');
    expect(lookOf({ ...wild, assignedColor: 'red' })).toBe('red');
  });

  it('does not call a card without a bonus wild', () => {
    const plain = JEWEL_CARDS.filter(card => card.color === null && !card.ability);
    expect(plain).toHaveLength(3);
    plain.forEach(card => {
      expect(lookOf(card)).toBe('plain');
      expect(describeCard(card)).toContain('No gem bonus');
    });
  });
});

describe('describeCard', () => {
  it('names the bonus, crowns and ability', () => {
    const double = find(card => card.bonus === 2 && card.color === 'blue');
    const wildTurn = find(card => card.ability === 'wild and turn');
    expect(describeCard(double)).toContain('Bonus: 2 blue gems');
    expect(describeCard(wildTurn).join('\n')).toMatch(/Wild bonus[^]*Extra turn/);
  });
});
