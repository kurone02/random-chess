import { useEffect, useRef, useState } from 'react';
import { apiStream } from './api.js';

const PAUSE_MS = 250; // Do not ask about positions that someone only steps past.

/**
 * The engine's opinion of a position, while switched on. It gets better while the engine
 * looks further ahead, until its time is up or another position is shown.
 *
 * `situation` identifies the position with everything that matters for it. `wanted` says
 * whether there is anything to ask right now. In a finished match, `step` is which position,
 * and `line` what is played from there.
 */
export function useAnalysis({ code, situation, wanted, step = null, line = [] }) {
  const [on, setOn] = useState(false);
  const [answers, setAnswers] = useState({}); // By situation. `done` once it will not get better.
  const [latest, setLatest] = useState(null); // Stays up while the next one is worked out.
  const [failure, setFailure] = useState(null); // { situation, message }
  const answered = useRef(answers);
  answered.current = answers;

  useEffect(() => {
    if (!on || !wanted) return undefined;
    let best = answered.current[situation];
    if (best) setLatest(best);
    if (best?.done) return undefined;
    const stop = new AbortController(); // The server stops thinking when nobody listens anymore.
    const keep = (answer) => {
      if (stop.signal.aborted) return;
      best = answer;
      setAnswers((known) => ({ ...known, [situation]: answer }));
      setLatest(answer);
    };
    setFailure(null);
    const timer = setTimeout(() => {
      apiStream(`/matches/${code}/analysis`, { method: 'POST', body: { step, line }, signal: stop.signal }, (answer) => {
        // When coming back to a position, the first answers are behind what was already known.
        if (!best || answer.depth >= best.depth || answer.mate !== null) keep(answer);
      }).then(
        () => keep({ ...best, done: true }),
        (error) => stop.signal.aborted || setFailure({ situation, message: error.message }),
      );
    }, PAUSE_MS);
    return () => {
      stop.abort();
      clearTimeout(timer);
    };
  }, [on, wanted, situation, code]); // The situation covers the step and the line.

  const answer = on && wanted ? answers[situation] ?? null : null;
  const error = on && wanted && failure?.situation === situation ? failure.message : null;
  return {
    on,
    toggle: () => {
      setOn(!on);
      setLatest(null);
      setFailure(null);
    },
    answer, // For exactly this position, or null.
    latest: on ? answer ?? latest : null,
    thinking: on && wanted && !answer?.done && !error,
    error,
    // With points to spend first, what to do after that. After a roll it depends on the piece.
    suggestion: answer ? (answer.spend ? answer.spend.then.type && answer.spend.then : answer.best[0]) : null,
  };
}
