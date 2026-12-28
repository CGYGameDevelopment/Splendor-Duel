import { useCallback, useState } from 'react';
import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Modal } from '../modals/Modal';
import styles from './Card.module.css';

export interface CardAction {
  label: string;
  primary?: boolean;
  onSelect: () => void;
}

export interface CardActionsProps {
  title: string;
  actions: CardAction[];
  /** The card at reading size, shown in the touch sheet. */
  preview: ReactNode;
  /** What the card does, in words, for the touch sheet. */
  notes?: readonly string[];
}

/**
 * The two ways to act on a card; Card.module.css shows the one that suits the
 * input device.
 *
 * With a mouse, the buttons appear over the card on hover. Touch has no hover
 * and phone cards are too small to hold two buttons, so there a tap opens a
 * sheet with an enlarged card and full-size buttons. The sheet opens even when
 * no action is available, because it is also how a small card is read.
 */
export function CardActions({ title, actions, preview, notes = [] }: CardActionsProps) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const closeSheet = useCallback(() => setSheetOpen(false), []);

  return (
    <>
      {actions.length > 0 && (
        <div className={styles.actions}>
          {actions.map(action => (
            <button
              key={action.label}
              className={action.primary ? 'primary' : undefined}
              onClick={action.onSelect}
            >
              {action.label}
            </button>
          ))}
        </div>
      )}

      <button className={styles.tapTarget} aria-label={title} onClick={() => setSheetOpen(true)} />

      {/* Portalled out of the card, which clips its overflow. */}
      {sheetOpen && createPortal(
        <Modal title={title} onClose={closeSheet}>
          <div className={styles.sheet}>
            {preview}
            <div className={styles.sheetActions}>
              {notes.length > 0 && (
                <ul className={styles.notes}>
                  {notes.map(note => <li key={note}>{note}</li>)}
                </ul>
              )}
              {actions.map(action => (
                <button
                  key={action.label}
                  className={action.primary ? 'primary' : undefined}
                  onClick={() => {
                    closeSheet();
                    action.onSelect();
                  }}
                >
                  {action.label}
                </button>
              ))}
              <button onClick={closeSheet}>Close</button>
            </div>
          </div>
        </Modal>,
        document.body,
      )}
    </>
  );
}
