#include "judgement.hpp"

#include <algorithm>
#include <cmath>
#include <utility>
#include <vector>

namespace engine {

using namespace chess;

namespace {

// These were tuned by letting bots play each other.
constexpr double IN_HAND = 0.75;  // A piece in hand keeps most of its value. The rest rewards putting it to work.
constexpr double EACH_NEXT = 0.9;  // Every further piece in hand counts less, because placing takes a turn each.
constexpr double WAITING = 0.96;  // What is left of a gain when it comes one turn later.
constexpr double PLACING = 30;  // What placing a piece gains on average, apart from the piece itself...
constexpr double ON_EMPTY = 200;  // ...and what an empty square adds: the pawn stays.
constexpr std::pair<int, double> INCOME[]{{1, 0.84}, {4, 0.12}, {6, 0.04}};  // Points per turn, and how often.
constexpr int MOST_POINTS = 60;  // More than this counts as this.
constexpr int MOST_PLANNED = 3;  // Pieces in hand that the plan for the future keeps apart.

// With this score, a player wins 73% against an equal one. Fitted to games between bots, see `chance_of`.
constexpr double CHANCE_SCALE = 350;

// Without the pawn that a placed piece normally replaces.
double net_value(int piece) { return PIECE_VALUES[piece] - PIECE_VALUES[PAWN]; }

// What unspent points are worth, by planning many turns ahead: what they can buy, how
// long that takes, and that a piece later is worth less than a piece now.
struct Plan {
    double worth[MOST_PLANNED + 1][MOST_POINTS + 1]{};  // Of ending a turn with so many pieces in hand and points.

    Plan() {
        double total = 0, average = 0;
        for (const double weight : rules::ROLL_WEIGHTS) total += weight;
        std::vector<std::pair<int, double>> purchases;  // Price, and gain.
        for (int piece = 0; piece < 6; ++piece) {
            const double gain = IN_HAND * net_value(piece) * EACH_NEXT;
            average += rules::ROLL_WEIGHTS[piece] / total * gain;
            if (rules::BUY_PRICES[piece]) purchases.emplace_back(rules::BUY_PRICES[piece], gain);
        }
        purchases.emplace_back(rules::ROLL_PRICE, average);

        double change = 1;
        for (int round = 0; round < 500 && change >= 0.05; ++round) change = look_one_turn_further(purchases);
    }

    double look_one_turn_further(const std::vector<std::pair<int, double>>& purchases) {
        double turn[MOST_PLANNED + 1][MOST_POINTS + 1];
        for (int held = MOST_PLANNED; held >= 0; --held)
            for (int points = 0; points <= MOST_POINTS; ++points) {
                double best = worth[held][points];
                if (held) {
                    best = std::max(best, worth[held - 1][points] + PLACING);
                    if (points >= rules::EMPTY_SQUARE_FEE)
                        best = std::max(best, worth[held - 1][points - rules::EMPTY_SQUARE_FEE] + PLACING + ON_EMPTY);
                }
                if (held < MOST_PLANNED)
                    for (const auto& [price, gain] : purchases)
                        if (points >= price) best = std::max(best, gain + turn[held + 1][points - price]);
                turn[held][points] = best;
            }
        const auto one_turn_later = [&](int held, int points) {
            double sum = 0;
            for (const auto& [income, chance] : INCOME) sum += chance * turn[held][std::min(MOST_POINTS, points + income)];
            return WAITING * sum;
        };
        // Only differences matter, so measure everything from having nothing.
        const double nothing = one_turn_later(0, 0);
        double change = 0;
        for (int held = 0; held <= MOST_PLANNED; ++held)
            for (int points = 0; points <= MOST_POINTS; ++points) {
                const double value = one_turn_later(held, points) - nothing;
                change = std::max(change, std::abs(value - worth[held][points]));
                worth[held][points] = value;
            }
        return change;
    }
};
const Plan PLAN;

double centre_distance(int square) {
    return std::max(std::abs(file_of(square) - 3.5), std::abs(rank_of(square) - 3.5));
}

int king_distance(int a, int b) {
    return std::max(std::abs(file_of(a) - file_of(b)), std::abs(rank_of(a) - rank_of(b)));
}

int rank_from(Color color, int square) { return color == WHITE ? rank_of(square) : 7 - rank_of(square); }

// Against a lone king: drive it to the edge and bring our king closer.
int hunting(const Board& board, Color color) {
    if (count(board.colors[other(color)]) != 1) return 0;
    const int king = board.king(color), target = board.king(other(color));
    return static_cast<int>(20 * centre_distance(target)) - 8 * king_distance(king, target) +
           12 * rank_from(color, king);  // Undoes "stay home" below.
}

}  // namespace

SquareValues::SquareValues() {
    constexpr int PAWN_BY_RANK[]{0, 0, 4, 10, 25, 50, 90, 0};
    constexpr int CENTRE_WEIGHT[]{0, 10, 6, 2, 3, 0};
    for (const Color color : {WHITE, BLACK})
        for (int piece = PAWN; piece <= KING; ++piece)
            for (int square = 0; square < 64; ++square) {
                const int rank = rank_from(color, square), file = file_of(square);
                double bonus = CENTRE_WEIGHT[piece] * (3.5 - centre_distance(square));
                if (piece == PAWN)
                    bonus = PAWN_BY_RANK[rank] + (rank >= 2 && rank <= 4 && file >= 2 && file <= 5 ? 6 : 0);
                if (piece == KING) bonus = -12 * rank;  // Stay home while there are pieces about.
                of[color][piece][square] = PIECE_VALUES[piece] + static_cast<int>(std::nearbyint(bonus));
            }
}

const SquareValues SQUARE_VALUES;

int worth_in_hand(const State& state, Color color, bool to_move) {
    const int points = std::max(0, state.points[color] - (to_move ? rules::POINTS_PER_TURN : 0));
    double worth = 0, share = IN_HAND;
    int held = 0;
    for (const Piece piece : {QUEEN, ROOK, BISHOP, KNIGHT})  // Most valuable first.
        for (int n = state.pockets[color][piece]; n > 0; --n, ++held, share *= EACH_NEXT) worth += share * net_value(piece);
    return static_cast<int>(
        std::nearbyint(PLAN.worth[std::min(held, MOST_PLANNED)][std::min(points, MOST_POINTS)] + worth));
}

Position::Position(const State& start) : state(start) {
    for (int piece = PAWN; piece <= KING; ++piece)
        for (const Color color : {WHITE, BLACK})
            for_each(state.board.of(color, static_cast<Piece>(piece)), [&](int square) {
                balance += (color == WHITE ? 1 : -1) * SQUARE_VALUES.of[color][piece][square];
            });
}

void Position::apply(Action action) {
    const Board& board = state.board;
    const Color us = board.turn;
    const auto& own = SQUARE_VALUES.of[us];
    int gain = 0;
    if (action.kind == rules::Kind::MOVE) {
        const Piece piece = board.at[action.from], captured = board.at[action.to];
        gain = own[action.piece == NO_PIECE ? piece : action.piece][action.to] - own[piece][action.from];
        if (captured != NO_PIECE) gain += SQUARE_VALUES.of[other(us)][captured][action.to];
        else if (piece == PAWN && action.to == board.en_passant)
            gain += SQUARE_VALUES.of[other(us)][PAWN][us == WHITE ? action.to - 8 : action.to + 8];
    } else if (action.kind == rules::Kind::PLACE) {
        const Piece replaced = board.at[action.to];
        gain = own[action.piece][action.to] - (replaced == NO_PIECE ? 0 : own[replaced][action.to]);
    }
    balance += us == WHITE ? gain : -gain;
    rules::apply(state, action);
}

void Position::pass() {
    state.board.pass_turn();
    state.points[state.board.turn] += rules::POINTS_PER_TURN;
}

int Position::judge() const {
    const Board& board = state.board;
    const int white = balance + hunting(board, WHITE) - hunting(board, BLACK);
    return (board.turn == WHITE ? white : -white) + worth_in_hand(state, board.turn, true) -
           worth_in_hand(state, other(board.turn), false);
}

double chance_of(double score) { return 1 / (1 + std::exp(-score / CHANCE_SCALE)); }

}  // namespace engine
