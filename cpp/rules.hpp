// The rules of Random Chess, and the only place they are written down.
//
// The prices and odds are the constants below. What a player may do is in
// `legal_actions`, what that does is in `apply`, and when the game ends is in `outcome`,
// all in rules.cpp. Whoever uses this library needs no knowledge of the rules: the
// engine works with State and the fast functions, the server with Game.
#pragma once

#include <array>
#include <cstddef>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include "board.hpp"

namespace rules {

using chess::Board;
using chess::Color;
using chess::Piece;
using chess::Squares;

inline constexpr std::string_view START_FEN = "pppqkppp/pppppppp/8/8/8/8/PPPPPPPP/PPPQKPPP w - - 0 1";
inline constexpr std::array START_POINTS{7, 6};  // White, black. Black gets its first turn point before moving.
inline constexpr int POINTS_PER_TURN = 1;
inline constexpr int ROLL_PRICE = 7;
inline constexpr int EMPTY_SQUARE_FEE = 5;  // For placing on an empty square instead of on a pawn.

// By kind of piece:                                      pawn knight bishop rook queen king
inline constexpr std::array<int, 6> CAPTURE_POINTS{       1,   3,     3,     5,   9,    0};
inline constexpr std::array<int, 6> BUY_PRICES{           0,   0,     0,     10,  20,   0};  // 0: not for sale.
inline constexpr std::array<double, 6> ROLL_WEIGHTS{      0,   40.5,  40.5,  18,  1,    0};  // Percent.

struct State {
    Board board{START_FEN};
    std::array<int, 2> points = START_POINTS;
    std::array<std::array<int, 6>, 2> pockets{};  // By color and kind of piece.
};

enum class Kind : std::uint8_t { MOVE, PLACE, BUY, ROLL };  // Only the first two end the turn.

struct Action {
    Kind kind;
    Piece piece;  // The promotion, or the piece that is placed, bought or rolled.
    std::uint8_t from, to;

    static Action move(int from, int to, Piece promotion) {
        return {Kind::MOVE, promotion, static_cast<std::uint8_t>(from), static_cast<std::uint8_t>(to)};
    }
    static Action place(Piece piece, int square) {
        return {Kind::PLACE, piece, chess::NO_SQUARE, static_cast<std::uint8_t>(square)};
    }
    static Action buy(Piece piece) { return {Kind::BUY, piece, chess::NO_SQUARE, chess::NO_SQUARE}; }
    // Without a piece it stands for the decision to roll. To apply it, say what came up.
    static Action roll(Piece piece = chess::NO_PIECE) {
        return {Kind::ROLL, piece, chess::NO_SQUARE, chess::NO_SQUARE};
    }
    bool operator==(const Action&) const = default;
};

// A list without memory allocation. It cannot overflow: at most 63 pieces with 27 moves
// each, 6 kinds of pieces to place on 46 squares or fewer, and a few purchases.
class Actions {
public:
    void add(Action action) { actions_[size_++] = action; }
    const Action* begin() const { return actions_; }
    const Action* end() const { return actions_ + size_; }
    Action* begin() { return actions_; }
    Action* end() { return actions_ + size_; }
    std::size_t size() const { return size_; }
    bool empty() const { return size_ == 0; }

private:
    std::size_t size_ = 0;
    Action actions_[2048];
};

// Where the player to move may place a piece: on own pawns for free, or on empty squares
// for a fee, if they can pay it.
struct PlacingSquares {
    Squares pawns, empty;
};
PlacingSquares placing_squares(const State& state);

void add_moves(const State& state, Actions& actions);
void add_placements(const State& state, Actions& actions);
void add_spending(const State& state, Actions& actions);
// All of the above. The roll appears once, without a piece.
void legal_actions(const State& state, Actions& actions);

// Expects a legal action, and a roll to say which piece came up.
void apply(State& state, Action action);

// Whether no earlier position can come back after an action that led to this board: pawns
// do not move backwards, and pieces do not go back into the hand.
bool is_final(Kind kind, const Board& after);

enum class Outcome { PLAYING, CHECKMATE, STALEMATE, INSUFFICIENT_MATERIAL, REPETITION, SEVENTY_FIVE_MOVES };
std::string_view describe(Outcome outcome);

// At the start of a turn. After a checkmate, the player to move has lost.
// `times_seen` counts this position since the last action that cannot be undone.
Outcome outcome(const State& state, int times_seen = 1);

// How an action is written down, given the board before it: Nxe5+ and e8=Q# as in chess,
// N@e4 for placing a knight, $R for buying a rook, and 🎲N for rolling a knight.
std::string notation(const Board& board, Action action);

// The player asked for something the rules do not allow. The text is meant for them.
class IllegalAction : public std::runtime_error {
    using std::runtime_error::runtime_error;
};

// A whole game, as the server needs it: checks everything it is asked to do, and
// remembers earlier positions. Clocks and resigning are not part of the rules here.
class Game {
public:
    State state;
    std::vector<std::string> positions;  // Since the last action that cannot be undone.
    Outcome result = Outcome::PLAYING;

    Game();
    Game(State state, std::vector<std::string> positions);

    void move(std::string_view uci);
    void place(std::string_view piece, std::string_view square);
    void buy(std::string_view piece);
    void check_roll() const;  // Whether rolling is allowed, before drawing a piece.
    void roll(std::string_view piece);  // The caller draws it with ROLL_WEIGHTS.

    // The same for an action that is about to be made, in the words of the functions above.
    std::string notation(std::string_view kind, std::string_view piece, std::string_view target) const;

    std::vector<std::string> legal_moves() const;
    std::vector<std::string> placeable_squares() const;
    std::vector<std::string> empty_squares() const;  // Only if the player can pay for one.

private:
    Action read_move(std::string_view uci) const;
    void require_playing() const;
    void finish_turn(Action action);
};

}  // namespace rules
