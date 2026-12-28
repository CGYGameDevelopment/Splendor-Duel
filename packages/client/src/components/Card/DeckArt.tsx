import styles from './DeckArt.module.css';

const RAYS = Array.from({ length: 24 }, (_, i) => i * 15);

/** The back of a deck: a sunburst in a frame, with as many stones as its level. */
export function DeckArt({ level }: { level: 1 | 2 | 3 }) {
  return (
    <svg viewBox="0 0 100 140" className={styles.art} aria-hidden="true">
      {RAYS.map(angle => (
        <path key={angle} className={styles.ray} d="M50 70 46.5 -30h7z" transform={`rotate(${angle} 50 70)`} />
      ))}
      <rect className={styles.frame} x="6" y="6" width="88" height="128" rx="5" />
      {[[13, 13], [87, 13], [13, 127], [87, 127]].map(([x, y]) => (
        <path key={`${x}-${y}`} className={styles.stone} d={`M${x} ${y - 7}l7 7-7 7-7-7z`} />
      ))}
      <path className={styles.medal} d="M50 34 80 52v36L50 106 20 88V52z" />
      <path className={styles.medalLine} d="M50 40 75 55v30L50 100 25 85V55z" />
      {Array.from({ length: level }, (_, i) => (
        <path key={i} className={styles.stone} d={`M${50 + (i - (level - 1) / 2) * 15} 15l6 7-6 7-6-7z`} />
      ))}
    </svg>
  );
}
