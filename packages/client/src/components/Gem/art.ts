import type { GemColor, TokenColor } from '@splendor-duel/game-engine';

/** The pictures made by scripts/render_gems.py. */
const pictures = import.meta.glob<string>('./art/*.webp', { eager: true, query: '?url', import: 'default' });

/** A colour, or the stone of all colours for a bonus still to be chosen. */
export type StoneColor = GemColor | 'wild';

/** The stone by itself. */
export const gemPicture = (color: StoneColor) => pictures[`./art/gem-${color}.webp`];
export const tokenPicture = (color: TokenColor) => pictures[`./art/token-${color}.webp`];
export const woodPicture = pictures['./art/wood.webp'];
