# Random Chess

Online two-player chess where you start with a king, a queen and fourteen pawns, and roll for the rest of your army.

## Run it

You need [uv](https://docs.astral.sh/uv/), Node.js 22 or newer, CMake and a C++20 compiler (on Ubuntu: `sudo apt install cmake g++`).

```
uv run start.py
```

Then open http://localhost:8000. The first run installs and builds everything; later runs only rebuild what changed. The one server handles the page, the API and the live connections.

| Option | What it does |
|---|---|
| `--dev` | Rebuild the frontend and restart the server when files change (reload the page yourself). After a change in `cpp/`, start it again |
| `--build` | Only build, for a server that is started another way, such as by systemd |
| `--host 0.0.0.0` | Let other devices on your network connect |
| `--port 9000` | Use another port |

Accounts and matches are stored in `data/random_chess.db`. Delete that file to start fresh.

## Profiles

Every player has a public page with their rating, results and finished matches. Rating changes and end times are shown for matches finished since this was added.

## Administrators

Create a normal account on the website, then make it an administrator on the server:

```
uv run admin.py grant <username>
```

An Admin link then appears in the header. The page shows users and matches, and can reset passwords, sign users out, block them and cancel matches. Every change is written to the server's log. Administrator accounts themselves can only be changed with `admin.py` (`list`, `grant`, `revoke`, `reset-password`).

Administrators also appoint analysts on that page, themselves included if they want.

Wrong passwords are limited to 20 per address and 100 per account in 15 minutes, and new accounts to 10 per address in an hour. The numbers are in `backend/limits.py`. If you put a proxy in front of the server, make sure it passes on the visitors' real addresses, or they all share one limit.

## Watching, replays and analysis

- **Watch** lists the matches being played. Everyone who is signed in can follow them live, without the points and pieces in hand, which stay secret until the match is over.
- **Replays** are linked from the match history on every profile. They show every move, roll and purchase, with what both players had. Matches from before replays were added only show their last position.
- **Analysis** gives an evaluation bar, the best three options, whether to spend points first and where to put a piece you get that way. The first answer comes after about a second and gets better for up to 30 seconds. Everyone who is signed in can use it on finished matches. On live matches only analysts can, and they also see what both players have in hand, so only appoint people you trust not to pass that on.
- **Ratings** are for finished matches. They appear by themselves when someone who is signed in opens a replay, starting with the position that is shown. 100 actions take about half a minute, and the result is kept for everyone who may see the match.
- **Branches**: in a replay, anyone who is signed in can move, place, buy and roll for either side from any position, and choose what a roll brings. Every tried action is rated too. Branches are gone when the page is left.
- Analysts cannot analyze their own match against a person. Against a bot they can, but then the match does not count for the bot leaderboards and nobody else can see it.

### Notation

| Written | Meaning |
| --- | --- |
| `Nxe5+` | An ordinary move, as everywhere in chess |
| `N@e4` | Placed a knight on e4 |
| `🎲N` | Rolled, and got a knight |
| `$R` | Bought a rook |

### How moves are rated

Every evaluation is turned into a chance to win, with `1 / (1 + e^(-score / 350))` for a score in 1/100 pawn. The 350 was fitted to games between bots. What counts is how much of that chance an action gives away compared with the best one:

| Rating | Gives away |
| --- | --- |
| ★ Best | at most 1% |
| ✓ Good | at most 5% |
| ?! Inaccuracy | at most 10% |
| ? Mistake | at most 20% |
| ?? Blunder | more |
| ! Great | as little as the best, while every other move or placement is at least 10% worse. Simply winning material does not count. |
| !! Brilliant | as little as the best, although it gives up material without need. Not if the player is worse off after it, or was winning anyway. |

A roll is rated by what it brings on average, because deciding to roll is up to the player and the piece is not. The difference is shown as luck. An action without alternatives is not rated. The limits are at the top of `backend/review.py`. After changing how the engine judges, raise `VERSION` there. A rating comes from half a second of thinking, so one that is close to a limit can come out differently in a longer analysis.

### The engine

The analysis engine is in `cpp/`. It knows both players' points and pieces, considers placing and buying for both sides, averages over what a roll may bring, and thinks for up to 30 seconds on up to 8 processor cores. It stops as soon as nobody is looking at that position anymore. When more people ask than there is room for, everyone gets at least 3 seconds. Both times are at the top of `backend/watch.py`. "M3" means mate in 3 moves, whatever the other side places, buys or rolls. The evaluation of other positions is an estimate.

## Playing a bot

Pick Easy, Medium, Hard or Impossible in the lobby, and which color you want. The bot plays under the same rules and clock as you, does not see your points or rolled pieces, and bot matches do not change ratings. They count for the bot leaderboards instead, one per level: a win is 1 point and a draw half a point, divided by the number of games. Players are ranked after 5 games against that bot.

The bots are in `cpp/bot.cpp` and use the same engine as the analysis, but are only told what they have themselves. Easy looks 1 turn ahead with deliberate mistakes, Medium looks 2 turns ahead, Hard looks at 15,000 positions, and Impossible looks as far as it can in 1 second. The levels are a small table at the top of that file. At most half of the processor cores are used by bots at the same time; when more have to think, they wait for each other.

## Rules

- Each side has a king, a queen next to it, and fourteen pawns. White starts with 7 points and Black with 6.
- You gain 1 point at the start of each turn (except White's first).
- Capturing scores the piece's value: pawn 1, knight 3, bishop 3, rook 5, queen 9.
- On your turn, 7 points buys a random piece: knight 40.5%, bishop 40.5%, rook 18%, queen 1%. Rolling does not end your turn.
- You can also choose what you get: a rook for 10 points or a queen for 20. Buying does not end your turn either.
- Placing a piece you rolled or bought replaces one of your own pawns and ends your turn. For 5 points you can put it on an empty square in your half of the board instead, and keep the pawn. You cannot place while in check.
- Pawns on the back row move one square at a time; the two-square advance is only for the second row.
- Each player has a clock: 3, 5, 10 (the default) or 30 minutes for the whole match, chosen by the host. White's starts when the opponent joins. Rolling does not stop your clock.
- Running out of time loses, or draws if the opponent has too little material left to ever mate.
- All other chess rules apply. There is no castling. Draws are judged by the pieces on the board, so points and pieces in hand do not prevent a stalemate or a draw by insufficient material.

To change the rules, start with the constants at the top of `cpp/rules.hpp`, then run `uv run start.py` again. The server, the bots and the analysis all follow. The texts on the website do not: they are in `frontend/src/pages/Home.jsx`.

## Code

| Path | What it holds |
|---|---|
| `cpp/` | The rules, the bots and the analysis engine in C++, see below |
| `backend/engine.py` | Loads the C++ rules, and says how to ask the C++ programs |
| `backend/game.py` | A game as the server keeps it: storage, drawing lots, resigning and clocks |
| `backend/watch.py` | Live matches, replays and who may analyze what |
| `backend/explore.py` | Branches: positions that could have come up in a match |
| `backend/review.py` | How good every action was |
| `backend/matches.py` | Creating, joining and playing matches, ratings, clocks, live updates, running the bots |
| `backend/players.py` | Leaderboards and player profiles |
| `backend/auth.py` | Accounts and sessions |
| `backend/limits.py` | Limits on sign-ins and sign-ups |
| `backend/admin.py`, `admin.py` | The admin page's API, and the command that appoints administrators |
| `backend/db.py` | SQLite tables |
| `backend/app.py` | Puts the API and the built frontend together |
| `frontend/src/` | The React app |

Live connections and clock timers are tracked in memory, so run a single server process. After a restart, clocks continue without charging for the downtime.

```
uv run pytest
```

## The C++ part

The rules are in C++ so that the bots and the analysis can look far ahead with them. The server uses the same rules, as a Python module, so **every rule is written down only once**, in `cpp/rules.hpp` and `cpp/rules.cpp`.

`uv run start.py --build` builds everything the first time. After that, this is enough when only `cpp/` changed:

```
cmake --build cpp/build
```

Then restart the server. The tests need the C++ part to be built too. For the ordinary chess part of the rules, they compare it with the independent `python-chess` library.

| Path | What it holds |
|---|---|
| `cpp/rules.hpp`, `cpp/rules.cpp` | What is special about this game: prices, odds, what players may do, when it ends |
| `cpp/board.hpp`, `cpp/board.cpp` | The ordinary chess part |
| `cpp/judgement.hpp`, `cpp/judgement.cpp` | What a position is worth without looking ahead |
| `cpp/search.hpp`, `cpp/search.cpp` | Looking ahead |
| `cpp/question.hpp`, `cpp/question.cpp` | What both programs are asked |
| `cpp/analysis.cpp` | The analysis: divides the work between threads and prints the answers |
| `cpp/bot.cpp` | The bots |
| `cpp/python.cpp` | Makes the rules usable from Python |

To have memory or threading mistakes in the programs reported, build them in another folder with `uv run cmake -S cpp -B <folder> -DSANITIZE=address,undefined` (or `thread`).
