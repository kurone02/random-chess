"""The way to the C++ part in `cpp/`: the rules as a module, and the programs that think.

The rules answer at once, so they run inside the server. Analysis and the bots take a
while and many cores, so each question goes to a process of its own.
"""

from __future__ import annotations

import os
from importlib.machinery import PathFinder
from importlib.util import module_from_spec
from pathlib import Path
from types import ModuleType

BUILD = Path(__file__).resolve().parent.parent / "cpp" / "build"
ANALYSIS = BUILD / "analysis"
BOT = BUILD / "bot"

WORKERS = max(1, min(8, (os.cpu_count() or 1) // 4))  # Threads for one analysis.


def _load(name: str) -> ModuleType:
    spec = PathFinder.find_spec(name, [str(BUILD)])
    if spec is None or spec.loader is None:
        raise ImportError("The C++ part is not built for this version of Python. Run: uv run start.py --build")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rules = _load("rules")


def question(
    fen: str, points: dict[str, int], pockets: dict[str, dict[str, int]], positions: list[str], seconds: float,
    workers: int = WORKERS, **others: object,
) -> str:  # fmt: skip
    """What the programs read, described in `cpp/question.hpp`."""
    lines = [f"fen {fen}", f"points {points['w']} {points['b']}"]
    for name, color in (("white", "w"), ("black", "b")):
        lines.append(" ".join([name, *(str(pockets[color][piece]) for piece in "nbrq")]))
    lines += [f"earlier {position}" for position in positions]
    lines += [f"seconds {seconds}", f"threads {workers}"]
    return "\n".join([*lines, *(f"{name} {value}" for name, value in others.items()), ""])


def played(action: dict) -> str:
    """An action for the question, to have it compared with the best one."""
    names = {"move": ("uci",), "place": ("piece", "square")}.get(action["type"], ("piece",))
    return " ".join([action["type"], *(action[name] for name in names)])


def bot_question(
    fen: str, pocket: dict[str, int], positions: list[str], level: str, seconds: float, seed: int, points: int,
) -> str:  # fmt: skip
    """The bot is only told what it has itself."""
    mine, theirs = ("w", "b") if fen.split()[1] == "w" else ("b", "w")
    nothing = dict.fromkeys("nbrq", 0)
    return question(
        fen, {mine: points, theirs: 0}, {mine: {**nothing, **pocket}, theirs: nothing}, positions, seconds,
        level=level, seed=seed,
    )  # fmt: skip
