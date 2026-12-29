# Random Chess

Online two-player chess where you start with a king, a queen and fourteen pawns, and roll for the rest of your army.

## Run it

You need [uv](https://docs.astral.sh/uv/) and Node.js 22 or newer.

```
uv run start.py
```

Then open http://localhost:8000. The first run installs everything and builds the frontend; later runs only rebuild it when it changed. The one server handles the page, the API and the live connections.

| Option | What it does |
|---|---|
| `--dev` | Rebuild the frontend and restart the server when files change (reload the page yourself) |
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
- Analysts cannot analyze their own match against a person. Against a bot they can, but then the match does not count for the bot leaderboards and nobody else can see it.

The analysis engine in `backend/analysis.py` is separate from the bots. It knows both players' points and pieces, considers placing and buying for both sides, averages over what a roll may bring, and thinks for up to 30 seconds on up to 8 processor cores. It stops as soon as nobody is looking at that position anymore. When more people ask than there is room for, everyone gets at least 3 seconds. Both times are at the top of `backend/watch.py`. "M3" means mate in 3 moves, whatever the other side places, buys or rolls. The evaluation of other positions is an estimate.

## Playing a bot

Pick Easy, Medium or Hard in the lobby, and which color you want. The bot plays under the same rules and clock as you, does not see your points or rolled pieces, and bot matches do not change ratings. They count for the bot leaderboards instead, one per level: a win is 1 point and a draw half a point, divided by the number of games. Players are ranked after 5 games against that bot.

It lives in `backend/bot.py`: an alpha-beta search over moves and placements. When to roll, buy or save is decided in `backend/spending.py`, which weighs every order of spending and what waiting costs. Easy looks 1 turn ahead with deliberate mistakes, Medium looks 2 turns ahead, and Hard looks as far as it can in 1 second. If you change the piece prices, odds or capture points in `backend/game.py`, the bots follow. They rarely buy a queen, because they value several smaller pieces now over one queen later.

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

To change the rules, start with the constants at the top of `backend/game.py`.

## Code

| Path | What it holds |
|---|---|
| `backend/game.py` | The rules, with no web or storage code |
| `backend/bot.py` | How the bot chooses what to do on the board |
| `backend/analysis.py` | The engine for analyzing positions |
| `backend/watch.py` | Live matches, replays and who may analyze what |
| `backend/spending.py` | How the bot decides to roll, buy or save |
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
