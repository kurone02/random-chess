#include "rules.hpp"

#include <algorithm>
#include <utility>

namespace rules {

using namespace chess;

// -- what a player may do -------------------------------------------------------

PlacingSquares placing_squares(const State& state) {
    const Board& board = state.board;
    // Placing uses up the turn and can never stop a check.
    if (board.is_check()) return {0, 0};
    constexpr Squares WHITE_HALF = 0xffffffff;
    const Squares own_half = board.turn == WHITE ? WHITE_HALF : ~WHITE_HALF;
    const bool can_pay = state.points[board.turn] >= EMPTY_SQUARE_FEE;
    return {board.of(board.turn, PAWN), can_pay ? own_half & ~board.occupied() : 0};
}

void add_moves(const State& state, Actions& actions) {
    state.board.legal_moves([&](int from, int to, Piece promotion) { actions.add(Action::move(from, to, promotion)); });
}

void add_placements(const State& state, Actions& actions) {
    const auto& pocket = state.pockets[state.board.turn];
    if (std::ranges::all_of(pocket, [](int held) { return held == 0; })) return;
    const auto [pawns, empty] = placing_squares(state);
    for (const Piece piece : {KNIGHT, BISHOP, ROOK, QUEEN})
        if (pocket[piece]) for_each(pawns | empty, [&](int square) { actions.add(Action::place(piece, square)); });
}

void add_spending(const State& state, Actions& actions) {
    const int points = state.points[state.board.turn];
    for (const Piece piece : {KNIGHT, BISHOP, ROOK, QUEEN})
        if (BUY_PRICES[piece] && points >= BUY_PRICES[piece]) actions.add(Action::buy(piece));
    if (points >= ROLL_PRICE) actions.add(Action::roll());
}

void legal_actions(const State& state, Actions& actions) {
    add_moves(state, actions);
    if (actions.empty()) return;  // Checkmate or stalemate, whatever is in hand.
    add_placements(state, actions);
    add_spending(state, actions);
}

// -- what that does ---------------------------------------------------------------

void apply(State& state, Action action) {
    const Color player = state.board.turn;
    int& points = state.points[player];
    auto& pocket = state.pockets[player];

    switch (action.kind) {
        case Kind::ROLL:
            points -= ROLL_PRICE;
            ++pocket[action.piece];
            return;
        case Kind::BUY:
            points -= BUY_PRICES[action.piece];
            ++pocket[action.piece];
            return;
        case Kind::PLACE:
            if (state.board.at[action.to] == NO_PIECE) points -= EMPTY_SQUARE_FEE;
            --pocket[action.piece];
            state.board.place(action.to, action.piece);
            break;
        case Kind::MOVE:
            const Piece captured = state.board.move(action.from, action.to, action.piece);
            if (captured != NO_PIECE) points += CAPTURE_POINTS[captured];
            break;
    }
    state.points[state.board.turn] += POINTS_PER_TURN;
}

bool is_final(Kind kind, const Board& after) { return kind == Kind::PLACE || (kind == Kind::MOVE && !after.halfmoves); }

// -- when it ends -------------------------------------------------------------------

Outcome outcome(const State& state, int times_seen) {
    const Board& board = state.board;
    bool can_move = false;
    board.legal_moves([&](int, int, Piece) { can_move = true; });
    if (!can_move) return board.is_check() ? Outcome::CHECKMATE : Outcome::STALEMATE;
    if (board.cannot_mate(WHITE) && board.cannot_mate(BLACK)) return Outcome::INSUFFICIENT_MATERIAL;
    if (times_seen >= 3) return Outcome::REPETITION;
    if (board.halfmoves >= 150) return Outcome::SEVENTY_FIVE_MOVES;
    return Outcome::PLAYING;
}

std::string_view describe(Outcome outcome) {
    switch (outcome) {
        case Outcome::CHECKMATE: return "checkmate";
        case Outcome::STALEMATE: return "stalemate";
        case Outcome::INSUFFICIENT_MATERIAL: return "insufficient material";
        case Outcome::REPETITION: return "repetition";
        case Outcome::SEVENTY_FIVE_MOVES: return "75-move rule";
        case Outcome::PLAYING: break;
    }
    return "";
}

// -- how it is written down ------------------------------------------------------------

namespace {

std::string capital(Piece piece) { return {static_cast<char>(PIECE_LETTERS[piece] - 'a' + 'A')}; }

// What tells this piece apart from others of its kind that could go to the same square.
std::string origin(const Board& board, Action move) {
    bool others = false, same_file = false, same_rank = false;
    board.legal_moves([&](int from, int to, Piece) {
        if (from == move.from || to != move.to || board.at[from] != board.at[move.from]) return;
        others = true;
        same_file |= file_of(from) == file_of(move.from);
        same_rank |= rank_of(from) == rank_of(move.from);
    });
    const std::string square = square_name(move.from);
    if (!others) return "";
    if (!same_file) return square.substr(0, 1);
    return same_rank ? square : square.substr(1);
}

}  // namespace

std::string notation(const Board& board, Action action) {
    if (action.kind == Kind::ROLL) return "🎲" + (action.piece == NO_PIECE ? "" : capital(action.piece));
    if (action.kind == Kind::BUY) return "$" + capital(action.piece);
    std::string text;
    if (action.kind == Kind::PLACE) {
        text = capital(action.piece) + "@";
    } else {
        const Piece piece = board.at[action.from];
        const bool captures = board.at[action.to] != NO_PIECE || (piece == PAWN && file_of(action.from) != file_of(action.to));
        if (piece != PAWN) text = capital(piece) + (piece == KING ? "" : origin(board, action));
        else if (captures) text = square_name(action.from).substr(0, 1);
        if (captures) text += "x";
    }
    text += square_name(action.to);
    State after{board};
    if (action.kind == Kind::MOVE) {
        if (action.piece != NO_PIECE) text += "=" + capital(action.piece);
        after.board.move(action.from, action.to, action.piece);
    } else {
        after.board.place(action.to, action.piece);
    }
    if (after.board.is_check()) text += outcome(after) == Outcome::CHECKMATE ? "#" : "+";
    return text;
}

// -- a whole game ---------------------------------------------------------------------

namespace {

std::vector<std::string> names(Squares squares) {
    std::vector<std::string> list;
    for_each(squares, [&](int square) { list.push_back(square_name(square)); });
    return list;
}

std::string uci(Action move) {
    std::string text = square_name(move.from) + square_name(move.to);
    if (move.piece != NO_PIECE) text += PIECE_LETTERS[move.piece];
    return text;
}

}  // namespace

Game::Game() : Game(State{}, {}) {}

Game::Game(State start, std::vector<std::string> earlier) : state(start), positions(std::move(earlier)) {
    if (positions.empty()) positions.push_back(state.board.position());
}

void Game::require_playing() const {
    if (result != Outcome::PLAYING) throw IllegalAction("The game is over.");
}

Action Game::read_move(std::string_view text) const {
    const bool promotes = text.size() == 5;
    const Piece promotion = promotes ? parse_piece(text.substr(4)) : NO_PIECE;
    const int from = parse_square(text.substr(0, 2));
    const int to = text.size() < 4 ? NO_SQUARE : parse_square(text.substr(2, 2));
    if (text.size() > 5 || (promotes && promotion == NO_PIECE) || from == NO_SQUARE || to == NO_SQUARE || from == to)
        throw IllegalAction("That is not a valid move.");

    const Action wanted = Action::move(from, to, promotion);
    Actions moves;
    add_moves(state, moves);
    if (std::ranges::find(moves, wanted) == moves.end()) throw IllegalAction("That move is not legal.");
    return wanted;
}

void Game::move(std::string_view uci) {
    require_playing();
    finish_turn(read_move(uci));
}

std::string Game::notation(std::string_view kind, std::string_view letter, std::string_view target) const {
    if (kind == "move") return rules::notation(state.board, read_move(target));
    const Piece piece = parse_piece(letter);
    if (piece == NO_PIECE || piece == PAWN || piece == KING) throw IllegalAction("There is no such piece.");
    if (kind == "roll") return rules::notation(state.board, Action::roll(piece));
    if (kind == "buy") return rules::notation(state.board, Action::buy(piece));
    const int square = parse_square(target);
    if (kind != "place" || square == NO_SQUARE) throw IllegalAction("Unknown action.");
    return rules::notation(state.board, Action::place(piece, square));
}

void Game::place(std::string_view letter, std::string_view name) {
    require_playing();
    const Piece piece = parse_piece(letter);
    const Color player = state.board.turn;
    if (piece == NO_PIECE || state.pockets[player][piece] < 1) throw IllegalAction("You do not have that piece.");
    if (state.board.is_check()) throw IllegalAction("You cannot place a piece while in check.");
    const int square = parse_square(name);
    const auto [pawns, empty] = placing_squares(state);
    if (square == NO_SQUARE || !((pawns | empty) & only(square)))
        throw IllegalAction("You can only place a piece on one of your own pawns, or on an empty square"
                            " in your half for " + std::to_string(EMPTY_SQUARE_FEE) + " points.");
    finish_turn(Action::place(piece, square));
}

void Game::buy(std::string_view letter) {
    require_playing();
    const Piece piece = parse_piece(letter);
    if (piece == NO_PIECE || !BUY_PRICES[piece]) throw IllegalAction("That piece is not for sale.");
    if (state.points[state.board.turn] < BUY_PRICES[piece])
        throw IllegalAction("You need " + std::to_string(BUY_PRICES[piece]) + " points to buy that piece.");
    apply(state, Action::buy(piece));
}

void Game::check_roll() const {
    require_playing();
    if (state.points[state.board.turn] < ROLL_PRICE)
        throw IllegalAction("You need " + std::to_string(ROLL_PRICE) + " points to roll.");
}

void Game::roll(std::string_view letter) {
    check_roll();
    const Piece piece = parse_piece(letter);
    if (piece == NO_PIECE || !(ROLL_WEIGHTS[piece] > 0)) throw IllegalAction("That piece cannot be rolled.");
    apply(state, Action::roll(piece));
}

void Game::finish_turn(Action action) {
    apply(state, action);
    if (is_final(action.kind, state.board)) positions.clear();
    positions.push_back(state.board.position());
    result = outcome(state, static_cast<int>(std::ranges::count(positions, positions.back())));
}

std::vector<std::string> Game::legal_moves() const {
    std::vector<std::string> list;
    if (result != Outcome::PLAYING) return list;
    Actions moves;
    add_moves(state, moves);
    for (const Action move : moves) list.push_back(uci(move));
    return list;
}

std::vector<std::string> Game::placeable_squares() const {
    return names(result == Outcome::PLAYING ? placing_squares(state).pawns : 0);
}

std::vector<std::string> Game::empty_squares() const {
    return names(result == Outcome::PLAYING ? placing_squares(state).empty : 0);
}

}  // namespace rules
