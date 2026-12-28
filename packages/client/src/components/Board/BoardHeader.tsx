import { Icon } from '../Icon/Icon';
import { tokenPicture } from '../Gem/art';
import styles from './Board.module.css';

/** The scrolls there are in the game. */
const PRIVILEGES = 3;

const Tokens = ({ color, count }: { color: 'pearl' | 'white'; count: number }) => (
  <span className={styles.stack}>
    {Array.from({ length: count }, (_, i) => <img key={i} src={tokenPicture(color)} alt="" />)}
  </span>
);

const REMINDERS = [
  { what: 'Taking 2 pearls', picture: <Tokens color="pearl" count={2} /> },
  { what: 'Replenishing the board', picture: <Icon name="bag" /> },
  { what: 'Taking 3 tokens of the same colour', picture: <Tokens color="white" count={3} /> },
];

export interface BoardHeaderProps {
  bagCount: number;
  /** Scrolls waiting above the board. */
  privileges: number;
}

/** Above the board: the bag, what gives the opponent a privilege, and the scrolls. */
export function BoardHeader({ bagCount, privileges }: BoardHeaderProps) {
  return (
    <div className={styles.header}>
      <span className={styles.bag} title={`${bagCount} tokens in the bag`}>
        <Icon name="bag" /> {bagCount}
      </span>
      <span className={styles.reminders}>
        {REMINDERS.map(({ what, picture }) => (
          <span key={what} className={styles.reminder} title={`${what} gives your opponent a privilege`}>
            {picture}<span className={styles.gives} /><Icon name="scroll" />
          </span>
        ))}
      </span>
      <span
        className={styles.scrolls}
        role="img"
        aria-label={`Privileges on the table: ${privileges}`}
        title={`Privileges on the table: ${privileges}`}
      >
        {Array.from({ length: PRIVILEGES }, (_, i) => (
          <span key={i} className={i < privileges ? undefined : styles.gone}><Icon name="scroll" /></span>
        ))}
      </span>
    </div>
  );
}
