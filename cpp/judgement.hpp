// What a position is worth without looking ahead, in 1/100 pawn. All numbers here are
// estimates that decide how well the engine plays. They are not rules.
#pragma once

#include "rules.hpp"

namespace engine {

using chess::Board;
using chess::Color;
using chess::Piece;
using chess::Squares;
using rules::Action;
using rules::State;

// By kind of piece:                            pawn knight bishop rook queen king
inline constexpr std::array<int, 6> PIECE_VALUES{100, 300,  320,   500, 900,  0};

// A piece on a square, by color, kind of piece and square.
struct SquareValues {
    int of[2][6][64];
    SquareValues();
};
extern const SquareValues SQUARE_VALUES;

// What a player has besides the board. The one to move already got the points for this turn.
int worth_in_hand(const State& state, Color color, bool to_move);

// A state that keeps count of the pieces on the board, so that judging it is quick.
struct Position {
    State state;
    int balance = 0;  // The pieces of White minus those of Black.

    explicit Position(const State& state);
    void apply(Action action);
    void pass();

    int judge() const;  // From the view of the player to move.
};

// The chance to win with such a score, where a draw counts as half a win: from 0 to 1.
double chance_of(double score);

}  // namespace engine
