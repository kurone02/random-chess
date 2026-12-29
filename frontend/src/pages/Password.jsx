import { useState } from 'react';
import { Link, Navigate } from 'react-router-dom';
import { api } from '../api.js';
import { useSession } from '../session.jsx';

export default function Password() {
  const { me, refresh } = useSession();
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  if (!me) return <Navigate to="/signin" replace />;
  if (done) return <p className="notice">Your password is changed. <Link to="/">Back to the lobby</Link></p>;

  async function submit(event) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api('/password', { method: 'POST', body: { current: form.get('current'), new: form.get('new') } });
      await refresh();
      setDone(true);
    } catch (failure) {
      setError(failure.message);
      setBusy(false);
    }
  }

  return (
    <section className="narrow">
      <h1>Change your password</h1>
      <form className="stack" onSubmit={submit}>
        <input type="hidden" name="username" autoComplete="username" value={me.username} readOnly />
        <label>
          {me.password_is_temporary ? 'Temporary password' : 'Current password'}
          <input name="current" type="password" autoComplete="current-password" required autoFocus />
        </label>
        <label>
          New password
          <input name="new" type="password" autoComplete="new-password" required minLength={8} />
          <small>At least 8 characters. Your other devices are signed out.</small>
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>Change password</button>
      </form>
    </section>
  );
}
