import { useEffect, useRef } from 'react';
import { fenStringToPositionObject } from 'react-chessboard';
import { describe } from '../pieces.js';
import { RatingIcon } from '../ratings.jsx';

const numberIn = (fen) => fen.split(' ')[5];

/**
 * The match written down like a chess score sheet, with branches below the move that they
 * replace. A turn can have several entries, because rolling and buying do not end it.
 */
export default function Moves({ steps, ratings, tree }) {
  const list = useRef(null);
  useEffect(() => {
    // Not scrollIntoView, which would move the page as well.
    const item = list.current.querySelector('[aria-current]');
    const top = item ? item.getBoundingClientRect().top - list.current.getBoundingClientRect().top : -list.current.scrollTop;
    list.current.scrollTop += top - list.current.clientHeight / 2;
  }, [tree.here]);

  const entry = (key, before, { action }, judged) => (
    <button
      key={key}
      aria-current={tree.here === key ? 'step' : undefined}
      title={describe(action, fenStringToPositionObject(before.fen, 8, 8))}
      onClick={() => tree.go(key)}
    >
      {action.notation}{judged?.rating && <RatingIcon rating={judged.rating} />}
    </button>
  );

  /** A branch to its end, followed by the branches that leave it. */
  function line(first) {
    const written = [];
    const others = [];
    let before = first.parent === String(first.step) ? steps[first.step] : tree.viewOf(first.parent);
    let turn = null;
    for (let node = first; node; ) {
      const number = numberIn(before.fen);
      if (turn !== number + node.view.by) {
        if (node.view.by === 'w' || turn === null) {
          written.push(<span key={`${node.key} number`} className="number">{number}{node.view.by === 'w' ? '.' : '…'}</span>);
        }
        turn = number + node.view.by;
      }
      written.push(entry(node.key, before, node.view, node.judged));
      before = node.view;
      const [next, ...rest] = tree.childrenOf(node.key);
      others.push(...rest);
      node = next;
    }
    return (
      <div key={first.key} className="branch">
        <p>
          {written}
          <button className="remove" aria-label="Remove this branch" title="Remove this branch" onClick={() => tree.remove(first.key)}>×</button>
        </p>
        {others.map(line)}
      </div>
    );
  }

  const rows = [];
  steps.slice(1).forEach((step, index) => {
    const number = numberIn(steps[index].fen);
    if (rows.at(-1)?.number !== number) rows.push({ number, w: [], b: [], branches: [] });
    const row = rows.at(-1);
    row[step.by].push(entry(String(index + 1), steps[index], step, ratings[index + 1]));
    row.branches.push(...tree.childrenOf(String(index)));
  });
  rows.at(-1)?.branches.push(...tree.childrenOf(String(steps.length - 1)));

  return (
    <div className="moves" ref={list} role="group" aria-label="Moves">
      {rows.map((row) => (
        <div key={row.number}>
          <div className="turns">
            <span className="number">{row.number}.</span>
            <span>{row.w.length ? row.w : '…'}</span>
            <span>{row.b}</span>
          </div>
          {row.branches.map(line)}
        </div>
      ))}
    </div>
  );
}
