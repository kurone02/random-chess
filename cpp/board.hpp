// A chess board: where the pieces are, which moves are legal, and what a move does.
// What makes Random Chess different (points, buying, rolling, placing) is in rules.hpp.
//
// Squares are numbered 0 (a1) to 63 (h8). A set of squares is one 64-bit number with a
// bit per square.
#pragma once

#include <array>
#include <bit>
#include <cstdint>
#include <string>
#include <string_view>

namespace chess {

using Squares = std::uint64_t;

enum Color : std::uint8_t { WHITE, BLACK };
enum Piece : std::uint8_t { PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING, NO_PIECE };

constexpr int NO_SQUARE = 64;
constexpr std::string_view PIECE_LETTERS = "pnbrqk";

constexpr Color other(Color color) { return color == WHITE ? BLACK : WHITE; }
constexpr Squares only(int square) { return Squares{1} << square; }
constexpr int rank_of(int square) { return square >> 3; }
constexpr int file_of(int square) { return square & 7; }
constexpr int first(Squares squares) { return std::countr_zero(squares); }
constexpr int count(Squares squares) { return std::popcount(squares); }

template <class Function>
constexpr void for_each(Squares squares, Function function) {
    for (; squares; squares &= squares - 1) function(first(squares));
}

std::string square_name(int square);
int parse_square(std::string_view name);  // NO_SQUARE if it is not one.
Piece parse_piece(std::string_view letter);  // NO_PIECE if it is not one.

// -- where pieces attack ------------------------------------------------------

struct Tables {
    Squares knight[64], king[64], pawn[2][64];
    Squares file[64], diagonal[64], antidiagonal[64];  // Without the square itself.
    Squares between[64][64];  // Squares strictly between two squares on one line.
    Squares line[64][64];  // The whole line through two squares, or nothing.
    std::uint8_t rank[8][256];  // By file and by which squares of the rank are occupied.
    Tables();
};
extern const Tables TABLES;

// Subtracting carries through empty squares up to the first piece. Doing it on the
// mirrored board as well gives the other direction.
inline Squares slide(int square, Squares occupied, Squares line) {
    const Squares blockers = occupied & line, from = only(square);
    const Squares up = blockers - 2 * from;
    const Squares down =
        __builtin_bswap64(__builtin_bswap64(blockers) - 2 * __builtin_bswap64(from));
    return (up ^ down) & line;
}
inline Squares bishop_attacks(int square, Squares occupied) {
    return slide(square, occupied, TABLES.diagonal[square]) |
           slide(square, occupied, TABLES.antidiagonal[square]);
}
inline Squares rook_attacks(int square, Squares occupied) {
    const int shift = square & 56;
    return slide(square, occupied, TABLES.file[square]) |
           Squares{TABLES.rank[file_of(square)][occupied >> shift & 255]} << shift;
}
inline Squares attacks(Piece piece, int square, Squares occupied) {
    switch (piece) {
        case KNIGHT: return TABLES.knight[square];
        case BISHOP: return bishop_attacks(square, occupied);
        case ROOK: return rook_attacks(square, occupied);
        case QUEEN: return bishop_attacks(square, occupied) | rook_attacks(square, occupied);
        case KING: return TABLES.king[square];
        default: return 0;
    }
}

// -- the board ----------------------------------------------------------------

struct Board {
    std::array<Squares, 6> pieces{};
    std::array<Squares, 2> colors{};
    std::array<Piece, 64> at;
    Squares key = 0;  // A fingerprint of the position, for remembering it in a search.
    int halfmoves = 0;  // Since the last capture or pawn move.
    int fullmoves = 1;
    Color turn = WHITE;
    std::uint8_t en_passant = NO_SQUARE;  // Only set when capturing there is legal.

    Board() { at.fill(NO_PIECE); }
    // Throws std::invalid_argument for anything that cannot come up in a game.
    explicit Board(std::string_view fen);

    std::string fen() const;
    std::string position() const;  // The FEN without the counters: what repetition compares.

    Squares occupied() const { return colors[WHITE] | colors[BLACK]; }
    Squares of(Color color, Piece piece) const { return colors[color] & pieces[piece]; }
    int king(Color color) const { return first(of(color, KING)); }

    // Pieces of one color that attack a square.
    Squares attackers(int square, Color by, Squares occupied) const {
        const Squares straight = pieces[ROOK] | pieces[QUEEN], slanted = pieces[BISHOP] | pieces[QUEEN];
        return colors[by] & ((TABLES.pawn[other(by)][square] & pieces[PAWN]) |
                             (TABLES.knight[square] & pieces[KNIGHT]) | (TABLES.king[square] & pieces[KING]) |
                             (bishop_attacks(square, occupied) & slanted) |
                             (rook_attacks(square, occupied) & straight));
    }
    Squares checkers() const { return attackers(king(turn), other(turn), occupied()); }
    bool is_check() const { return checkers() != 0; }

    // Whether this color has too little left to ever give mate.
    bool cannot_mate(Color color) const;

    // Neither checks whether it is legal. Both pass the turn.
    Piece move(int from, int to, Piece promotion);  // Returns what was captured.
    void place(int square, Piece piece);  // Of the player to move, instead of what is there.

    void pass_turn();  // Without doing anything, which is not legal but useful in a search.

    // Calls add(from, to, promotion) for every legal move, or only for those to `targets`.
    // Capturing en passant is always included.
    template <class Add>
    void legal_moves(Add add, Squares targets = ~Squares{0}) const;

private:
    void put(int square, Piece piece, Color color);
    void remove(int square);
    void allow_en_passant(int square);
    bool en_passant_is_safe(int from, int to) const;
};

template <class Add>
void Board::legal_moves(Add add, Squares targets) const {
    const Color us = turn, them = other(us);
    const Squares own = colors[us], enemy = colors[them], all = own | enemy;
    const int home = king(us);

    for_each(TABLES.king[home] & ~own & targets, [&](int to) {
        // Without the king, or it would hide the squares behind it from the attacker.
        if (!attackers(to, them, all ^ only(home))) add(home, to, NO_PIECE);
    });

    const Squares checking = checkers();
    if (count(checking) > 1) return;  // Only the king can escape two checks.
    // In check, other pieces have to capture the attacker or step in between.
    const Squares useful = checking ? checking | TABLES.between[home][first(checking)] : ~Squares{0};

    Squares pinned = 0;
    const Squares pinners =
        enemy & ((rook_attacks(home, enemy) & (pieces[ROOK] | pieces[QUEEN])) |
                 (bishop_attacks(home, enemy) & (pieces[BISHOP] | pieces[QUEEN])));
    for_each(pinners, [&](int pinner) {
        const Squares shield = TABLES.between[home][pinner] & own;
        if (count(shield) == 1) pinned |= shield;
    });
    const auto free_to = [&](int from) {
        return pinned & only(from) ? useful & TABLES.line[home][from] : useful;
    };

    for (const Piece piece : {KNIGHT, BISHOP, ROOK, QUEEN}) {
        for_each(own & pieces[piece], [&](int from) {
            for_each(attacks(piece, from, all) & ~own & targets & free_to(from), [&](int to) { add(from, to, NO_PIECE); });
        });
    }

    const int forward = us == WHITE ? 8 : -8;
    const int second_rank = us == WHITE ? 1 : 6, last_rank = us == WHITE ? 7 : 0;
    for_each(own & pieces[PAWN], [&](int from) {
        Squares reached = TABLES.pawn[us][from] & enemy;
        if (!(all & only(from + forward))) {
            reached |= only(from + forward);
            // Pawns also start on the first rank, but only those on the second may jump.
            if (rank_of(from) == second_rank && !(all & only(from + 2 * forward)))
                reached |= only(from + 2 * forward);
        }
        for_each(reached & targets & free_to(from), [&](int to) {
            if (rank_of(to) == last_rank) {
                for (const Piece promotion : {QUEEN, ROOK, BISHOP, KNIGHT}) add(from, to, promotion);
            } else {
                add(from, to, NO_PIECE);
            }
        });
    });
    if (en_passant != NO_SQUARE) {
        for_each(TABLES.pawn[them][en_passant] & own & pieces[PAWN], [&](int from) {
            if (en_passant_is_safe(from, en_passant)) add(from, en_passant, NO_PIECE);
        });
    }
}

}  // namespace chess
