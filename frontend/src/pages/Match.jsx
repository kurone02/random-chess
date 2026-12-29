import { useEffect, useState } from 'react';
import { Link, Navigate, useParams } from 'react-router-dom';
import { api } from '../api.js';
import Game from '../components/Game.jsx';
import Spectate from '../components/Spectate.jsx';
import { useSession } from '../session.jsx';
import { useMatch } from '../useMatch.js';

const minutesEach = (seconds) => `${seconds / 60} ${seconds === 60 ? 'minute' : 'minutes'} each`;

function Waiting({ state, send }) {
  const [copied, setCopied] = useState(false);
  const link = `${window.location.origin}/match/${state.code}`;

  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      setCopied(false); // Clipboard access needs https or localhost; the link stays selectable.
    }
  }

  return (
    <section className="narrow">
      <h1>Waiting for an opponent</h1>
      <p>Send them this code or link. The match starts when they join, and you play White.</p>
      {state.seconds_left && <p>Your clock starts then too: {minutesEach(state.seconds_left.w)}.</p>}
      <p className="code">{state.code}</p>
      <p className="share">{link}</p>
      <div className="row">
        <button className="primary" onClick={copy}>{copied ? 'Copied' : 'Copy link'}</button>
        <button onClick={() => send({ type: 'cancel' })}>Cancel match</button>
      </div>
    </section>
  );
}

function LiveMatch({ code }) {
  const match = useMatch(code);
  const { state, error, send } = match;
  if (!state) return <p className="notice">{error?.text ?? 'Connecting…'}</p>;
  if (state.status === 'cancelled') {
    return <p className="notice">This match was cancelled. <Link to="/">Back to the lobby</Link></p>;
  }
  if (state.status === 'waiting') return <Waiting state={state} send={send} />;
  // Spectators have no color.
  return state.color ? <Game {...match} /> : <Spectate {...match} />;
}

export default function Match() {
  const code = useParams().code.toUpperCase();
  const { me } = useSession();
  const [info, setInfo] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!me) return undefined;
    let ignore = false;
    setInfo(null);
    setError(null);
    api(`/matches/${encodeURIComponent(code)}`).then(
      (data) => ignore || setInfo(data),
      (failure) => ignore || setError(failure.message),
    );
    return () => {
      ignore = true;
    };
  }, [code, me?.username]);

  if (!me) return <Navigate to={`/signin?next=${encodeURIComponent(`/match/${code}`)}`} replace />;
  if (!info) return <p className="notice" role="status">{error ?? 'Loading…'}</p>;
  if (info.is_player || info.status === 'playing') return <LiveMatch key={code} code={code} />;
  if (info.status === 'finished') return <Navigate to={`/replay/${code}`} replace />;
  if (info.status !== 'waiting') {
    return <p className="notice">This match is no longer open. <Link to="/">Back to the lobby</Link></p>;
  }

  async function join() {
    setError(null);
    try {
      await api(`/matches/${code}/join`, { method: 'POST' });
      setInfo({ ...info, is_player: true });
    } catch (failure) {
      setError(failure.message);
    }
  }

  return (
    <section className="narrow">
      <h1>{info.host} wants to play</h1>
      <p>You will play Black{info.seconds_each && `, with ${minutesEach(info.seconds_each)}`}.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" onClick={join}>Join match</button>
    </section>
  );
}
