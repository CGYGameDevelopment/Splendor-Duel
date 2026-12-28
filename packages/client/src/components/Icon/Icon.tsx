import type { ReactNode } from 'react';
import type { IconName } from './iconName';
import styles from './Icon.module.css';

/** Original pictograms, on a 24 by 24 grid. Drawn bold, as most are shown at about 14 pixels. */
const ICONS: Record<IconName, ReactNode> = {
  crown: (
    <>
      <path className={styles.gold} d="M3.4 17.5 1.8 7.4l5.7 3.7L12 3.6l4.5 7.5 5.7-3.7-1.6 10.1z" />
      <path className={styles.goldDeep} d="M3.4 18.6h17.2v2.6H3.4z" />
      <circle className={styles.gold} cx="12" cy="3.4" r="1.7" />
      <circle className={styles.gold} cx="1.9" cy="7" r="1.5" />
      <circle className={styles.gold} cx="22.1" cy="7" r="1.5" />
    </>
  ),
  /** Going round again. */
  turn: (
    <>
      <path className={styles.line} d="M18.9 15.6A8 8 0 1 1 18.6 8" />
      <path className={styles.solid} d="M22.2 3.6v8h-8z" />
    </>
  ),
  /** A gem and a plus. */
  token: (
    <>
      <path className={styles.solid} d="M5 6.2h8.2l3.8 4.6-7.9 10-7.9-10z" />
      <path className={styles.shade} d="M1.2 10.8H17l-7.9 10z" />
      <path className={styles.line} d="M19.4 1.8v7M15.9 5.3h7" />
    </>
  ),
  /** Out of the other player's hands. */
  steal: (
    <>
      <circle className={styles.solid} cx="8" cy="6" r="4.2" />
      <path className={styles.solid} d="M.8 20.5c0-5.4 2.7-8.6 7.2-8.6 2 0 3.7.6 4.9 1.8v6.8z" />
      <path className={styles.line} d="M14.5 16.5h4.5" />
      <path className={styles.solid} d="M17.8 11.5v10l5.7-5z" />
    </>
  ),
  /** A rolled-up scroll, tied in the middle. */
  scroll: (
    <>
      <path className={styles.paper} d="M7.3 3.2h9.4l-.9 4.3v9l.9 4.3H7.3l.9-4.3v-9z" />
      <path className={styles.paperShade} d="M13.3 3.2h3.4l-.9 4.3v9l.9 4.3h-3.4z" />
      <ellipse className={styles.paperEnd} cx="12" cy="3.2" rx="4.7" ry="1.5" />
      <path className={styles.ribbon} d="M7.9 10.3h8.2v3.4H7.9z" />
    </>
  ),
  /** A cup, for the points that win the game. */
  prestige: (
    <>
      <path className={styles.goldLine} d="M6 5H2.2c0 4 1.6 6.3 5 6.8M18 5h3.8c0 4-1.6 6.3-5 6.8" />
      <path className={styles.gold} d="M5.5 2.5h13c0 7-1.6 11.5-6.5 11.5S5.5 9.5 5.5 2.5z" />
      <path className={styles.goldDeep} d="M10.5 13.5h3v4h-3zM6.8 17.5h10.4v4H6.8z" />
    </>
  ),
  tokens: (
    <>
      <circle className={styles.goldDeep} cx="15" cy="9.5" r="8" />
      <circle className={styles.gold} cx="9" cy="14.5" r="8" />
      <circle className={styles.shade} cx="9" cy="14.5" r="4.8" />
    </>
  ),
  bag: (
    <>
      <path className={styles.leather} d="M8.2 7.4C4.6 10.2 2.6 14 3 17.3c.4 3 3.4 4.3 9 4.3s8.6-1.3 9-4.3c.4-3.3-1.6-7.1-5.2-9.9z" />
      <path className={styles.leather} d="M7.2 2.4 9.5 6h5l2.3-3.6-2.7.9L12 2.2l-2.1 1.1z" />
      <path className={styles.goldDeep} d="M7.7 5.7h8.6v2.1H7.7z" />
    </>
  ),
};

export interface IconProps {
  name: IconName;
  /** Read out and shown on hover. Leave it out where the text beside it says the same. */
  label?: string;
}

/** Sized by the text around it: 1em square. */
export function Icon({ name, label }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={styles.icon}
      role={label ? 'img' : undefined}
      aria-hidden={label ? undefined : true}
    >
      {label && <title>{label}</title>}
      {ICONS[name]}
    </svg>
  );
}
