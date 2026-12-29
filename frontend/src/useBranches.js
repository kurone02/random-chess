import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from './api.js';

const PAUSE_MS = 150; // Do not ask about positions that someone only steps past.

const nameOf = (action) => [action.type, action.uci ?? '', action.piece ?? '', action.square ?? ''].join(' ');

/**
 * Walking through a finished match, and leaving it to try something else.
 *
 * Every place has a key: the number of a step of the match, or for a branch the key of the
 * place before it and the action. Branches are only kept in the browser, until the page is left.
 */
export function useBranches({ code, steps, mayPlay }) {
  const [here, setHere] = useState('0');
  const [branches, setBranches] = useState({}); // By key: { key, parent, step, line, view, judged }
  const [choices, setChoices] = useState({}); // By key, for steps of the match. Branches come with theirs.
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState(null);
  const latest = useRef(here);
  latest.current = here;

  const branch = branches[here] ?? null;
  const step = branch ? branch.step : Number(here);
  const line = useMemo(() => branch?.line ?? [], [branch]);
  const view = branch ? branch.view : steps[step];
  const possible = branch ? branch.view : choices[here];
  const explore = (from, played) => api(`/matches/${code}/explore`, { method: 'POST', body: { step: from, line: played } });

  function go(key) {
    setFailure(null);
    setHere(key);
  }

  useEffect(() => {
    if (!mayPlay || possible) return undefined;
    let ignore = false;
    const timer = setTimeout(() => {
      explore(step, []).then(
        (found) => ignore || setChoices((known) => ({ ...known, [here]: found })),
        (error) => ignore || setFailure(error.message),
      );
    }, PAUSE_MS);
    return () => {
      ignore = true;
      clearTimeout(timer);
    };
  }, [mayPlay, here, Boolean(possible)]);

  const childrenOf = (key) => Object.values(branches).filter((other) => other.parent === key);
  const next = !branch && step + 1 < steps.length ? String(step + 1) : childrenOf(here)[0]?.key;
  const previous = branch ? branch.parent : step > 0 ? String(step - 1) : undefined;

  /** Plays something from here. Returns whether it is on its way. */
  function act(action) {
    if (busy || !possible) return false;
    const key = `${here}/${nameOf(action)}`;
    if (!branch && steps[step + 1] && nameOf(action) === nameOf(steps[step + 1].action)) go(String(step + 1));
    else if (branches[key]) go(key);
    else {
      const played = [...line, action];
      setBusy(true);
      setFailure(null);
      explore(step, played).then(
        (found) => {
          setBranches((known) => ({ ...known, [key]: { key, parent: here, step, line: played, view: found, judged: null } }));
          if (latest.current === here) setHere(key);
          // Its rating takes a moment longer.
          api(`/matches/${code}/rate`, { method: 'POST', body: { step, line: played } }).then(
            (judged) => setBranches((known) => (known[key] ? { ...known, [key]: { ...known[key], judged } } : known)),
            () => setBranches((known) => (known[key] ? { ...known, [key]: { ...known[key], unrated: true } } : known)),
          );
        },
        (error) => setFailure(error.message),
      ).finally(() => setBusy(false));
    }
    return true;
  }

  function remove(key) {
    if (here === key || here.startsWith(`${key}/`)) go(branches[key].parent);
    setBranches((known) => Object.fromEntries(
      Object.entries(known).filter(([other]) => other !== key && !other.startsWith(`${key}/`)),
    ));
  }

  return { here, branch, step, line, view, choices: possible, busy, failure, next, previous, go, act, remove, childrenOf, viewOf: (key) => branches[key].view };
}
