import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api.js';
import Dialog from '../components/Dialog.jsx';
import { Tally } from '../results.jsx';
import { useSession } from '../session.jsx';

const REFRESH_MS = 10000;

const USER_ACTIONS = {
  'reset-password': {
    label: 'Reset password',
    explain: 'They are signed out everywhere, and you get a temporary password to pass on.',
  },
  'sign-out': { label: 'Sign out everywhere', explain: 'They can sign in again with their password.' },
  block: {
    label: 'Block',
    danger: true,
    explain: 'They are signed out and cannot sign in. Their open match is cancelled without changing ratings.',
  },
  'make-analyst': {
    label: 'Make analyst',
    explain: 'They can see both players’ points, pieces in hand and the evaluation in live matches of others.',
  },
  'remove-analyst': { label: 'Remove analyst', explain: 'They watch live matches like everyone else again.' },
  unblock: { label: 'Unblock', explain: 'They can sign in and play again.' },
};

function result(match) {
  if (match.status === 'waiting') return 'Waiting for an opponent';
  if (match.status === 'playing') return 'Playing';
  if (match.status === 'cancelled') return 'Cancelled';
  if (!match.winner) return `Draw by ${match.end_reason}`;
  return `${match.winner === 'w' ? 'White' : 'Black'} won by ${match.end_reason}`;
}

export default function Admin() {
  const { me } = useSession();
  const [search, setSearch] = useState('');
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [asking, setAsking] = useState(null); // { title, explain, label, danger, path }
  const [password, setPassword] = useState(null); // { username, text }
  const allowed = Boolean(me?.is_admin);

  const load = useCallback(async () => {
    const [overview, users, matches] = await Promise.all([
      api('/admin/overview'),
      api(`/admin/users?search=${encodeURIComponent(search)}`),
      api('/admin/matches'),
    ]);
    return { overview, users, matches };
  }, [search]);

  useEffect(() => {
    if (!allowed) return undefined;
    let ignore = false;
    const update = () =>
      load().then(
        (loaded) => {
          if (ignore) return;
          setData(loaded);
          setError(null);
        },
        (failure) => ignore || setError(failure.message),
      );
    const soon = setTimeout(update, 200); // Wait for a pause in typing.
    const timer = setInterval(update, REFRESH_MS);
    return () => {
      ignore = true;
      clearTimeout(soon);
      clearInterval(timer);
    };
  }, [allowed, load]);

  if (!allowed) return <p className="notice">This page is for administrators.</p>;

  async function confirm() {
    const { path, username } = asking;
    setAsking(null);
    try {
      const reply = await api(path, { method: 'POST' });
      if (reply?.password) setPassword({ username, text: reply.password });
      setData(await load());
      setError(null);
    } catch (failure) {
      setError(failure.message);
    }
  }

  const askUser = (user, action) =>
    setAsking({
      ...USER_ACTIONS[action],
      title: `${USER_ACTIONS[action].label}: ${user.username}`,
      username: user.username,
      path: `/admin/users/${encodeURIComponent(user.username)}/${action}`,
    });

  return (
    <section className="admin">
      <h1>Admin</h1>
      {error && <p className="error" role="alert">{error}</p>}
      {data && (
        <>
          <dl className="numbers">
            {[
              ['Users', data.overview.users],
              ['Blocked', data.overview.blocked],
              ['Playing now', data.overview.playing],
              ['Waiting', data.overview.waiting],
              ['Matches today', data.overview.today],
            ].map(([name, value]) => (
              <div key={name}><dt>{name}</dt><dd>{value}</dd></div>
            ))}
          </dl>

          <h2>Users</h2>
          <input
            type="search"
            placeholder="Search by username"
            aria-label="Search by username"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
          <div className="table-page">
            <table>
              <thead>
                <tr><th>Username</th><th>Rating</th><th>Results</th><th>Match</th><th>Actions</th></tr>
              </thead>
              <tbody>
                {data.users.map((user) => (
                  <tr key={user.username}>
                    <td>
                      <Link to={`/player/${user.username}`}>{user.username}</Link>
                      {user.is_admin && <span className="tag">Admin</span>}
                      {user.is_analyst && <span className="tag analyst">Analyst</span>}
                      {user.blocked && <span className="tag blocked">Blocked</span>}
                    </td>
                    <td>{user.elo}</td>
                    <td><Tally {...user} /></td>
                    <td>{user.active_match ?? '–'}</td>
                    <td className="actions">
                      {[
                        user.is_analyst ? 'remove-analyst' : 'make-analyst',
                        // Administrator accounts are otherwise only changed on the server.
                        ...(user.is_admin ? [] : ['reset-password', 'sign-out', user.blocked ? 'unblock' : 'block']),
                      ].map((action) => (
                        <button key={action} onClick={() => askUser(user, action)}>
                          {USER_ACTIONS[action].label}
                        </button>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.users.length === 0 && <p className="muted">No user matches that search.</p>}
          {data.users.length === 50 && <p className="muted">Showing the newest 50. Search to find others.</p>}

          <h2>Matches</h2>
          <div className="table-page">
            <table>
              <thead>
                <tr><th>Code</th><th>White</th><th>Black</th><th>Result</th><th>Created</th><th>Actions</th></tr>
              </thead>
              <tbody>
                {data.matches.map((match) => (
                  <tr key={match.code}>
                    <td>{match.code}</td>
                    <td>{match.white ?? '–'}</td>
                    <td>{match.black ?? '–'}</td>
                    <td>{result(match)}</td>
                    <td>{new Date(match.created_at).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' })}</td>
                    <td className="actions">
                      {['waiting', 'playing'].includes(match.status) && (
                        <button
                          onClick={() =>
                            setAsking({
                              title: `Cancel match ${match.code}?`,
                              explain: 'It ends without a winner, and ratings do not change.',
                              label: 'Cancel match',
                              danger: true,
                              path: `/admin/matches/${match.code}/cancel`,
                            })}
                        >
                          Cancel match
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.matches.length === 0 && <p className="muted">No matches yet.</p>}
        </>
      )}

      {asking && (
        <Dialog title={asking.title} onClose={() => setAsking(null)}>
          <p>{asking.explain}</p>
          <div className="row">
            <button className={asking.danger ? 'danger' : 'primary'} onClick={confirm}>{asking.label}</button>
            <button onClick={() => setAsking(null)}>Go back</button>
          </div>
        </Dialog>
      )}
      {password && (
        <Dialog title={`Temporary password for ${password.username}`} onClose={() => setPassword(null)}>
          <p className="secret">{password.text}</p>
          <p>Pass it on now: it is not shown again. They will be asked to choose their own.</p>
          <button className="primary" onClick={() => setPassword(null)}>Done</button>
        </Dialog>
      )}
    </section>
  );
}
