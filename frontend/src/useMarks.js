import { useCallback, useEffect, useState } from 'react';

const LEFT = 0;
const RIGHT = 2;
const RIGHT_HELD = 2; // In `buttons`: the right button and no other.
const COLOR = '#ffaa00';

const same = (a, b) => a.startSquare === b.startSquare && a.endSquare === b.endSquare;
const toggle = (list, item, equal) =>
  list.some((other) => equal(other, item)) ? list.filter((other) => !equal(other, item)) : [...list, item];

/**
 * Notes a player makes on the board, seen only by them: right-click marks a square, and
 * dragging with the right button draws an arrow. Doing it again removes it. A left click or
 * a new position clears everything.
 *
 * The board could draw arrows by itself, but it cannot tell a click from the start of an
 * arrow where the context menu opens on press (Linux and macOS).
 */
export function useMarks(fen) {
  const [squares, setSquares] = useState([]);
  const [arrows, setArrows] = useState([]);
  const [drawing, setDrawing] = useState(null); // { from, over }, while the button is held.

  const clear = useCallback(() => {
    setSquares((current) => (current.length ? [] : current));
    setArrows((current) => (current.length ? [] : current));
    setDrawing(null);
  }, []);
  useEffect(clear, [clear, fen]);

  // Letting go outside the board draws nothing. The board's own handlers run before this one.
  useEffect(() => {
    const stop = () => setDrawing(null);
    window.addEventListener('mouseup', stop);
    window.addEventListener('blur', stop);
    return () => {
      window.removeEventListener('mouseup', stop);
      window.removeEventListener('blur', stop);
    };
  }, []);

  const preview = drawing?.over && drawing.over !== drawing.from
    ? { startSquare: drawing.from, endSquare: drawing.over, color: COLOR }
    : null;

  return {
    squares,
    arrows: preview && !arrows.some((arrow) => same(arrow, preview)) ? [...arrows, preview] : arrows,
    handlers: {
      onSquareMouseDown: ({ square }, event) => {
        if (event.button === LEFT) clear();
        else if (event.button === RIGHT && event.buttons === RIGHT_HELD) setDrawing({ from: square, over: square });
      },
      onMouseOverSquare: ({ square }) => setDrawing((current) => current && { ...current, over: square }),
      onMouseOutSquare: () => setDrawing((current) => current && { ...current, over: null }),
      onSquareMouseUp: ({ square }, event) => {
        if (event.button !== RIGHT || !drawing) return;
        if (square === drawing.from) setSquares(toggle(squares, square, (a, b) => a === b));
        else setArrows(toggle(arrows, { startSquare: drawing.from, endSquare: square, color: COLOR }, same));
      },
    },
  };
}
