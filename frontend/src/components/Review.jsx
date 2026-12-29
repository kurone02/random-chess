import { useEffect, useRef, useState } from 'react';
import { api, apiStream } from '../api.js';
import { RatingIcon, RATINGS } from '../ratings.jsx';

const PAUSE_MS = 300; // Do not start over for positions that someone only steps past.

/**
 * How good every action of a match was. This starts by itself with the one that is looked at,
 * `step`, unless it is known already: the server keeps what it worked out, for everyone.
 */
export function useReview({ code, count, step, wanted }) {
  const [ratings, setRatings] = useState({}); // By number of the step.
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState(null);
  const running = useRef(null);

  useEffect(() => {
    let ignore = false;
    api(`/matches/${code}/review`)
      .then((found) => ignore || setRatings((known) => ({ ...found, ...known })), () => {})
      .finally(() => ignore || setLoaded(true));
    return () => {
      ignore = true;
      running.current?.abort();
      running.current = null;
    };
  }, [code]);

  function start(first) {
    running.current?.abort();
    const controller = new AbortController();
    const { signal } = controller;
    running.current = controller;
    setError(null);
    apiStream(`/matches/${code}/review?first=${first}`, { method: 'POST', signal }, ({ step: number, ...judged }) => {
      if (!signal.aborted) setRatings((known) => ({ ...known, [number]: judged }));
    }).catch((failure) => signal.aborted || setError(failure.message))
      .finally(() => {
        if (running.current === controller) running.current = null;
      });
  }

  const done = Object.keys(ratings).length;
  const complete = done >= count;
  const missing = step >= 1 && !ratings[step] ? step : null;
  const active = wanted && loaded && !complete && !error;
  useEffect(() => {
    if (!active || (running.current && !missing)) return undefined;
    const timer = setTimeout(() => start(missing ?? 1), running.current ? PAUSE_MS : 0);
    return () => clearTimeout(timer);
  }, [active, missing]);

  return { ratings, done, count, working: active, error, retry: () => start(missing ?? 1) };
}

const signed = (chance) => `${chance < 0 ? '−' : '+'}${Math.round(100 * Math.abs(chance))}%`;

export default function Review({ review, steps }) {
  const { ratings, done, count, working, error, retry } = review;
  const by = (side) => Object.entries(ratings).filter(([step]) => steps[step].by === side).map(([, judged]) => judged);
  const sides = [by('w'), by('b')];
  const luck = sides.map((judged) => judged.reduce((sum, { luck: one }) => sum + (one ?? 0), 0));
  return (
    <section className="review" aria-label="Review">
      {working && <p className="muted">Rating the moves: {done} of {count}</p>}
      {error && <p className="error" role="alert">{error} <button onClick={retry}>Try again</button></p>}
      {done > 0 && (
        <table>
          <thead>
            <tr><td /><th scope="col">White</th><th scope="col">Black</th></tr>
          </thead>
          <tbody>
            {Object.entries(RATINGS).map(([rating, { name }]) => (
              <tr key={rating}>
                <th scope="row"><RatingIcon rating={rating} /> {name}</th>
                {sides.map((judged, side) => <td key={side}>{judged.filter((one) => one.rating === rating).length}</td>)}
              </tr>
            ))}
            <tr title="How much better or worse than average the rolled pieces were, in winning chances">
              <th scope="row">🎲 Luck with rolls</th>
              {luck.map((sum, side) => <td key={side}>{signed(sum)}</td>)}
            </tr>
          </tbody>
        </table>
      )}
    </section>
  );
}
