import { useCallback, useEffect, useRef, useState } from 'react';

const REFUSED = 4403;

/** Live connection to one match. Reconnects by itself; the server resends the full state. */
export function useMatch(code) {
  const socketRef = useRef(null);
  const [state, setState] = useState(null);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState(null);
  const [gained, setGained] = useState(null); // The piece that a roll or purchase just brought.

  useEffect(() => {
    let stopped = false;
    let retry = 0;
    let timer;

    function connect() {
      const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
      const socket = new WebSocket(`${scheme}://${window.location.host}/api/matches/${code}/ws`);
      socketRef.current = socket;

      socket.onopen = () => {
        retry = 0;
        setConnected(true);
      };
      socket.onmessage = (event) => {
        if (stopped) return;
        const message = JSON.parse(event.data);
        if (message.type === 'state') {
          setState({ ...message, received: performance.now() });
          setError(null);
        } else if (message.type === 'rolled' || message.type === 'bought') {
          setGained((previous) => ({ piece: message.piece, id: (previous?.id ?? 0) + 1 }));
        } else if (message.type === 'error') {
          setError({ text: message.message });
        }
      };
      socket.onclose = (event) => {
        if (stopped) return;
        setConnected(false);
        if (event.code === REFUSED) {
          setError({ text: event.reason || 'You cannot see this match.' });
          return;
        }
        timer = setTimeout(connect, Math.min(500 * 2 ** retry++, 8000));
      };
    }

    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      socketRef.current?.close();
    };
  }, [code]);

  const send = useCallback((action) => {
    if (socketRef.current?.readyState !== WebSocket.OPEN) return false;
    socketRef.current.send(JSON.stringify(action));
    return true;
  }, []);

  return { state, connected, error, gained, send };
}
