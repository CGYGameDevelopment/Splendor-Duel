import { useState } from 'react';
import styles from './CheckPage.module.css';
import { report } from './report';
import { usePhoneCheck } from './usePhoneCheck';

const LONG_RUN_MINUTES = 10;

/** Measures how well this device runs the AI. Not linked from the game. */
export default function CheckPage() {
  const { stage, results, start, stop } = usePhoneCheck();
  const [copied, setCopied] = useState<string | null>(null);
  const text = results && report(results);

  const begin = (minutes: number) => {
    setCopied(null);
    start(minutes);
  };
  const copy = () => {
    navigator.clipboard.writeText(text ?? '').then(
      () => setCopied('Copied'),
      () => setCopied('Could not copy: select the text instead'),
    );
  };

  return (
    <main className={styles.page}>
      <h1>Phone check</h1>
      <p>
        Measures how fast the AI thinks on this device. Keep this page open and on screen until it
        is done. Your saved game is not touched.
      </p>
      {stage === null ? (
        <div className={styles.buttons}>
          <button className="primary" onClick={() => begin(0)}>Quick check (1 minute)</button>
          <button onClick={() => begin(LONG_RUN_MINUTES)}>
            Full check ({LONG_RUN_MINUTES + 1} minutes)
          </button>
          <p className={styles.note}>
            The full check then has the AI think for {LONG_RUN_MINUTES} minutes without a break, to see
            whether the phone slows down as it warms up. That is harder on it than a real game. For a
            useful battery reading, unplug the phone.
          </p>
        </div>
      ) : (
        <div className={styles.buttons}>
          <p role="status">{stage}...</p>
          <button onClick={stop}>Stop</button>
        </div>
      )}
      {text && (
        <section className={`surface ${styles.results}`}>
          <pre>{text}</pre>
          {stage === null && <button onClick={copy}>Copy results</button>}
          {copied && <p role="status">{copied}</p>}
        </section>
      )}
    </main>
  );
}
