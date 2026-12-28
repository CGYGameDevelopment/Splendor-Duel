import { nextRandom } from '@splendor-duel/game-engine';
import type { Card } from '@splendor-duel/game-engine';
import { gemPicture } from '../Gem/art';
import { lookOf } from './abilities';
import type { CardLook } from './abilities';
import styles from './CardArt.module.css';

/*
 * The scene on a card, on a grid of 100 by 84 with the ground at the bottom. The
 * top 12 are only there for cards of other proportions.
 *
 * It follows the stones from the mine (level 1) through the jeweller's hands
 * (level 2) to the palace (level 3). The card's id settles the details, so each
 * card has its own picture and always the same one. Colours come from the
 * card's look, see CardArt.module.css.
 */

const WIDTH = 100;
const GROUND = 84;

type Random = (low: number, high: number) => number;

function randomFor(id: number): Random {
  // Neighbouring seeds start alike, so spread them out.
  let seed = Math.imul(id, 0x9e3779b1);
  return (low, high) => {
    const drawn = nextRandom(seed);
    seed = drawn.seed;
    return low + drawn.value * (high - low);
  };
}

const path = (...points: [number, number][]) =>
  `M${points.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join('L')}Z`;

// ─── Level 1: the mine ───────────────────────────────────────────────────────

/** A crystal standing on (x, y), lit from the left. */
function Crystal({ x, y, width, height, lean }: {
  x: number; y: number; width: number; height: number; lean: number;
}) {
  const w = width / 2;
  const shoulder = -height + width * 0.8;
  const ridge = -w * 0.25;
  return (
    <g transform={`translate(${x.toFixed(1)} ${y}) rotate(${lean.toFixed(1)})`}>
      <path className={styles.light} d={path([-w, 0], [-w, shoulder], [ridge, shoulder + w * 0.5], [ridge, 0])} />
      <path className={styles.deep} d={path([ridge, 0], [ridge, shoulder + w * 0.5], [w, shoulder], [w, 0])} />
      <path className={styles.bright} d={path([-w, shoulder], [w * 0.1, -height], [ridge, shoulder + w * 0.5])} />
      <path className={styles.mid} d={path([ridge, shoulder + w * 0.5], [w * 0.1, -height], [w, shoulder])} />
    </g>
  );
}

function Mine({ random }: { random: Random }) {
  const tilt = random(-5, 5);
  // From the outside in, so that the largest stands in front.
  const crystals = [-34, 32, -21, 20, -9, 9, 0].map((offset, i, all) => {
    const nearness = 1 - Math.abs(offset) / 44;
    const front = i === all.length - 1;
    return {
      x: 50 + offset + random(-3, 3),
      y: GROUND - 2,
      width: 9 + nearness * 9 + random(-2, 2) + (front ? 3 : 0),
      height: 18 + nearness * 38 + random(-8, 6),
      lean: offset * 0.85 + tilt,
    };
  });
  const roof = Array.from({ length: 7 }, (_, i): [number, number] =>
    [i * 16 + random(-3, 7), i % 2 === 0 ? random(14, 18) : random(21, 32)]);
  const rubble = Array.from({ length: 9 }, (_, i): [number, number] =>
    [i * 12.5, GROUND - (i % 2 === 0 ? random(4, 7) : random(8, 13))]);
  return (
    <>
      <path className={styles.rock} d={path([0, 0], ...roof, [WIDTH, 0])} />
      {crystals.map((crystal, i) => <Crystal key={i} {...crystal} />)}
      <path className={styles.rock} d={path([0, GROUND], ...rubble, [WIDTH, GROUND])} />
      {Array.from({ length: 5 }, (_, i) => (
        <Sparkle key={i} x={random(12, 88)} y={random(28, 62)} size={random(1.5, 3.5)} />
      ))}
    </>
  );
}

function Sparkle({ x, y, size }: { x: number; y: number; size: number }) {
  const s = size;
  const waist = size * 0.2;
  return (
    <path
      className={styles.sparkle}
      d={path([x, y - s], [x + waist, y - waist], [x + s, y], [x + waist, y + waist],
        [x, y + s], [x - waist, y + waist], [x - s, y], [x - waist, y - waist])}
    />
  );
}

// ─── Level 2: the jeweller ───────────────────────────────────────────────────

function Stone({ look, x, y, size }: { look: CardLook; x: number; y: number; size: number }) {
  const box = { x: x - size / 2, y: y - size / 2, width: size, height: size };
  return look === 'plain' ? null : <image href={gemPicture(look)} {...box} />;
}

function Ring({ look }: { look: CardLook }) {
  return (
    <g transform="translate(3.5 7)scale(.93)">
      <ellipse className={styles.goldShade} cx={50} cy={56} rx={21} ry={21.5} strokeWidth={7} />
      <ellipse className={styles.goldLine} cx={49.4} cy={55.4} rx={21} ry={21.5} strokeWidth={4} />
      <path className={styles.gold} d="M36 34 42 44h16l6-10-8 4h-12z" />
      <Stone look={look} x={50} y={25} size={35} />
    </g>
  );
}

function Pendant({ look }: { look: CardLook }) {
  return (
    <>
      <path className={styles.chain} d="M12 0C16 22 32 33 50 35 68 33 84 22 88 0" />
      <circle className={styles.goldLine} cx={50} cy={35} r={3} strokeWidth={2} />
      <circle className={styles.gold} cx={50} cy={57} r={20.5} />
      <circle className={styles.velvet} cx={50} cy={57} r={17.5} />
      {Array.from({ length: 12 }, (_, i) => (
        <circle key={i} className={styles.bead} r={2}
          cx={50 + 20.5 * Math.cos((i * Math.PI) / 6)} cy={57 + 20.5 * Math.sin((i * Math.PI) / 6)} />
      ))}
      <Stone look={look} x={50} y={57} size={32} />
    </>
  );
}

function Brooch({ look }: { look: CardLook }) {
  return (
    <g transform="translate(0 4)">
      {Array.from({ length: 10 }, (_, i) => (
        <g key={i} transform={`rotate(${i * 36} 50 44)`}>
          <path className={i % 2 === 0 ? styles.gold : styles.goldFillDeep} d="M50 44 42 20Q50 2 58 20z" />
          <circle className={styles.bead} cx={50} cy={16} r={2.2} />
        </g>
      ))}
      <circle className={styles.velvet} cx={50} cy={44} r={18} />
      <Stone look={look} x={50} y={44} size={35} />
    </g>
  );
}

/** For cards with two gems. */
function Earrings({ look }: { look: CardLook }) {
  return (
    <>
      {[29, 71].map(x => (
        <g key={x}>
          <path className={styles.goldLine} strokeWidth={2.2} d={`M${x - 4} 13a4.5 4.5 0 1 1 5 5v9`} />
          <path className={styles.gold} d={`M${x - 10} 35 ${x} 25l10 10-10 4z`} />
          <Stone look={look} x={x} y={52} size={33} />
          <circle className={styles.bead} cx={x} cy={73} r={3} />
        </g>
      ))}
    </>
  );
}

function Workshop({ card, look }: { card: Card; look: CardLook }) {
  const Jewel = card.bonus > 1 ? Earrings : [Ring, Pendant, Brooch][card.id % 3];
  return (
    <>
      <Rays x={50} y={44} />
      <Jewel look={look} />
    </>
  );
}

// ─── Level 3: the palace ─────────────────────────────────────────────────────

function Rays({ x, y }: { x: number; y: number }) {
  const at = (angle: number): [number, number] =>
    [x + 90 * Math.cos((angle * Math.PI) / 180), y + 90 * Math.sin((angle * Math.PI) / 180)];
  return Array.from({ length: 12 }, (_, i) => (
    <path key={i} className={styles.ray} d={path([x, y], at(i * 30), at(i * 30 + 13))} />
  ));
}

function Tower({ x, width, height, domed }: { x: number; width: number; height: number; domed: boolean }) {
  const w = width / 2;
  const top = GROUND - height;
  const cap = width * (domed ? 1.15 : 1.5);
  return (
    <g>
      <path className={styles.wallLight} d={path([x - w, GROUND], [x - w, top], [x, top], [x, GROUND])} />
      <path className={styles.wall} d={path([x, GROUND], [x, top], [x + w, top], [x + w, GROUND])} />
      {domed ? (
        <path
          className={styles.gold}
          d={`M${x - w} ${top}C${x - w * 1.9} ${top - cap * 0.55} ${x - w * 0.4} ${top - cap * 0.7} ${x} ${top - cap}C${x + w * 0.4} ${top - cap * 0.7} ${x + w * 1.9} ${top - cap * 0.55} ${x + w} ${top}Z`}
        />
      ) : (
        <>
          <path className={styles.light} d={path([x - w * 1.25, top], [x, top - cap], [x, top])} />
          <path className={styles.mid} d={path([x, top], [x, top - cap], [x + w * 1.25, top])} />
        </>
      )}
      <path className={styles.window} d={`M${x - 1.6} ${top + 13}v-5a1.6 1.6 0 0 1 3.2 0v5z`} />
    </g>
  );
}

function Palace({ look, random }: { look: CardLook; random: Random }) {
  const domed = random(0, 1) < 0.5;
  const towers = [-38, 38, -25, 25, -12.5, 12.5, 0].map((offset, i, all) => ({
    x: 50 + offset,
    width: 11 + random(-1.5, 2) + (i === all.length - 1 ? 4 : 0),
    height: 34 - Math.abs(offset) * 0.35 + random(-4, 3) - (i === all.length - 1 ? 4 : 0),
    domed: i % 4 < 2 ? domed : !domed,
  }));
  return (
    <>
      <Rays x={50} y={25} />
      {towers.map((tower, i) => <Tower key={i} {...tower} />)}
      <path className={styles.wall} d={path([0, GROUND], [0, 72], [WIDTH, 72], [WIDTH, GROUND])} />
      <path className={styles.gate} d={`M44 ${GROUND}V74a6 6 0 0 1 12 0v10z`} />
      {/* Cards without a gem have nothing to show in the sky. */}
      <Stone look={look} x={50} y={25} size={23} />
    </>
  );
}

// ─── Scene ───────────────────────────────────────────────────────────────────

export function CardArt({ card }: { card: Card }) {
  const look = lookOf(card);
  const random = randomFor(card.id);
  return (
    <svg
      viewBox={`0 0 ${WIDTH} ${GROUND}`}
      preserveAspectRatio="xMidYMax slice"
      className={`${styles.art} ${styles[look]}`}
      aria-hidden="true"
    >
      {card.level === 3 || look === 'plain' ? <Palace look={look} random={random} />
        : card.level === 2 ? <Workshop card={card} look={look} />
        : <Mine random={random} />}
    </svg>
  );
}
