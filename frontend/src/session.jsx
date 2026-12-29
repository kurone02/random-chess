import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { api } from './api.js';

const SessionContext = createContext(null);

/** `me` is undefined while loading, null when signed out, otherwise the user. */
export function SessionProvider({ children }) {
  const [me, setMe] = useState(undefined);

  const refresh = useCallback(async () => {
    try {
      setMe(await api('/me'));
    } catch {
      setMe((current) => current ?? null);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  return <SessionContext value={{ me, refresh }}>{children}</SessionContext>;
}

export const useSession = () => useContext(SessionContext);
