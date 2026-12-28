import { gemPicture } from './art';
import type { StoneColor } from './art';
import styles from './Gem.module.css';

export interface GemProps {
  color: StoneColor;
  label: string;
}

/**
 * A cut stone, sized by its container. Every colour has its own cut, so that
 * they can be told apart by shape as well.
 */
export function Gem({ color, label }: GemProps) {
  return <img className={styles.gem} src={gemPicture(color)} alt={label} title={label} draggable={false} />;
}
