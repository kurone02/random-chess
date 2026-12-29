import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api.js';
import { useSession } from '../session.jsx';

const REFRESH_MS = 5000;

export default function Watch() {
  const { me } = useSession();
  const [matches, setMatches] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!me) return undefined;
    let ignore = false;
    const update = () =>
      api('/live').then(
        (found) => {
          if (ignore) return;
          setMatches(found);
          setError(null);
        },
        (failure) => ignore || setError(failure.message),
      );
    update();
    const timer = setInterval(update, REFRESH_MS);
    return () => {
      ignore = true;
      clearInterval(timer);
    };
  }, [me?.username]);

  if (!me) return <p className="notice"><Link to="/signin">Sign in</Link> to watch live matches.</p>;
  return (
    <section className="profile">
      <h1>Live matches</h1>
      {error && <p className="error" role="alert">{error}</p>}
      {matches?.length === 0 && (
        <p className="muted">Nobody is playing right now. You can replay past matches from any player&apos;s profile.</p>
      )}
      {matches?.length > 0 && (
        <div className="table-page">
          <table>
            <thead><tr><th>White</th><th>Black</th><th>Kind</th><th>Move</th><th>Action</th></tr></thead>
            <tbody>
              {matches.map((match) => (
                <tr key={match.code}>
                  {[match.white, match.black].map((player, index) => (
                    <td key={index}>{player.username} {player.elo !== null && <span className="muted">{player.elo}</span>}</td>
                  ))}
                  <td>{match.rated ? 'Rated' : 'Against a bot'}</td>
                  <td>{match.move}</td>
                  <td><Link to={`/match/${match.code}`}>{match.is_player ? 'Return to it' : 'Watch'}</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
