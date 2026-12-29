#include "search.hpp"

#include <algorithm>
#include <cstdlib>
#include <new>

namespace engine {

using namespace chess;
using rules::Kind;

namespace {

constexpr std::size_t QUIET_PLACEMENTS = 5;  // How many placements that do not give check are searched per position.
constexpr int HOPE = 120;  // More than a quiet turn normally gains, per turn left to look ahead.

std::uint64_t scramble(std::uint64_t value) {
    value = (value ^ value >> 30) * 0xbf58476d1ce4e5b9;
    value = (value ^ value >> 27) * 0x94d049bb133111eb;
    return value ^ value >> 31;
}

// The board together with what both players have.
Squares fingerprint(const State& state, bool thorough) {
    Squares key = state.board.key;
    for (const Color color : {WHITE, BLACK}) {
        std::uint64_t held = static_cast<std::uint32_t>(state.points[color]);
        for (const Piece piece : {KNIGHT, BISHOP, ROOK, QUEEN})
            held = held << 8 ^ static_cast<std::uint32_t>(state.pockets[color][piece]);
        key ^= scramble(held * 4 + color + 1);
    }
    return thorough ? ~key : key;
}

std::uint16_t encode(const Play& play) {
    const Action& action = play.end;
    if (action.kind == Kind::MOVE) return static_cast<std::uint16_t>(1 << 15 | action.piece << 12 | action.to << 6 | action.from);
    return static_cast<std::uint16_t>(play.buys << 9 | action.piece << 6 | action.to);
}

bool is_mate(int score) { return std::abs(score) > CERTAIN; }

// From where each kind of piece would attack the enemy king.
std::array<Squares, 6> checking_squares(const Board& board) {
    const int king = board.king(other(board.turn));
    const Squares slanted = bishop_attacks(king, board.occupied()), straight = rook_attacks(king, board.occupied());
    return {0, TABLES.knight[king], slanted, straight, slanted | straight, 0};
}

Squares attacked_by(const Board& board, Color color) {
    Squares squares = 0;
    for_each(board.of(color, PAWN), [&](int square) { squares |= TABLES.pawn[color][square]; });
    for (const Piece piece : {KNIGHT, BISHOP, ROOK, QUEEN, KING})
        for_each(board.of(color, piece), [&](int square) { squares |= attacks(piece, square, board.occupied()); });
    return squares;
}

// Calls use(before, piece, buys) for every way to have a piece to place this turn, where
// `before` is the state with that piece in hand.
template <class Use>
void each_source(const State& state, Use use) {
    for (const Piece piece : {KNIGHT, BISHOP, ROOK, QUEEN})
        if (state.pockets[state.board.turn][piece]) use(state, piece, false);
    rules::Actions spending;
    rules::add_spending(state, spending);
    for (const Action action : spending) {
        if (action.kind != Kind::BUY || state.pockets[state.board.turn][action.piece]) continue;  // Or it would count twice.
        State bought = state;
        rules::apply(bought, action);
        use(bought, action.piece, true);
    }
}

}  // namespace

// -- memory -------------------------------------------------------------------------

Memory::Memory(std::size_t buckets)
    : slots_(static_cast<Slot*>(std::calloc(buckets * IN_BUCKET, sizeof(Slot)))), mask_(buckets - 1) {
    if (!slots_) throw std::bad_alloc();
}

namespace {
std::uint64_t load(std::uint64_t& word) { return std::atomic_ref(word).load(std::memory_order_relaxed); }
void store(std::uint64_t& word, std::uint64_t value) { std::atomic_ref(word).store(value, std::memory_order_relaxed); }
}  // namespace

std::optional<Memory::Entry> Memory::get(Squares key) const {
    Slot* const slots = bucket(key);
    for (int n = 0; n < IN_BUCKET; ++n) {
        const std::uint64_t data = load(slots[n].data);
        if (data && (load(slots[n].check) ^ data) == key)
            return Entry{static_cast<int>(data & 63), static_cast<int>(data >> 8 & 0x1fffff) - INFINITE,
                         static_cast<Kind>(data >> 6 & 3), static_cast<std::uint16_t>(data >> 29)};
    }
    return std::nullopt;
}

void Memory::put(Squares key, Entry entry) {
    Slot* const slots = bucket(key);
    Slot* chosen = slots;  // The same position, or else what took the least work.
    int least = 64;
    for (int n = 0; n < IN_BUCKET; ++n) {
        const std::uint64_t data = load(slots[n].data);
        const bool same = data && (load(slots[n].check) ^ data) == key;
        const int depth = same || !data ? -1 : static_cast<int>(data & 63);
        if (depth < least) {
            least = depth;
            chosen = &slots[n];
        }
        if (same) break;
    }
    const std::uint64_t data = static_cast<std::uint64_t>(entry.depth) | static_cast<std::uint64_t>(entry.kind) << 6 |
                               static_cast<std::uint64_t>(entry.score + INFINITE) << 8 |
                               static_cast<std::uint64_t>(entry.play) << 29;
    store(chosen->check, key ^ data);
    store(chosen->data, data);
}

// -- search -------------------------------------------------------------------------

Search::Search(Memory& memory, const std::atomic<bool>& stop, const Board& root) : memory_(memory), stop_(stop) {
    line_[0] = root.key;
}

int Search::score(const Position& position, int depth, int alpha, int beta, int ply, bool may_pass) {
    if (!budget || stop_.load(std::memory_order_relaxed)) throw Stopped{};
    --budget;
    const Board& board = position.state.board;
    if (count(board.occupied()) <= 4 && board.cannot_mate(WHITE) && board.cannot_mate(BLACK)) return 0;
    // A mate that takes longer than one already found does not matter.
    alpha = std::max(alpha, ply - MATE);
    beta = std::min(beta, MATE - ply - 1);
    if (alpha >= beta) return alpha;
    if (ply >= LONGEST) return position.judge();
    const bool in_check = board.is_check();
    if (depth <= 0 && !in_check) return settle(position, alpha, beta, ply);

    // Going round in circles heads for a draw.
    for (int earlier = ply - 2; earlier >= 0; earlier -= 2)
        if (line_[earlier] == board.key) return 0;
    line_[ply] = board.key;

    const Squares key = fingerprint(position.state, thorough);
    const auto known = memory_.get(key);
    if (known && known->depth >= depth && ply) {
        int value = known->score;
        if (is_mate(value)) value += value > 0 ? -ply : ply;  // Stored as counted from that position.
        if (known->kind == Memory::EXACT || (known->kind == Memory::AT_LEAST && value >= beta) ||
            (known->kind == Memory::AT_MOST && value <= alpha))
            return value;
    }

    const Room room{candidates_, candidates_.size()};
    board.legal_moves([&](int from, int to, Piece promotion) {
        candidates_.push_back({{Action::move(from, to, promotion)}, false, 0});
    });
    if (candidates_.size() == room.begin) return in_check ? ply - MATE : 0;

    const int now = in_check ? -INFINITE : position.judge();
    if (may_pass && depth >= 3 && !in_check && std::abs(beta) < CERTAIN && now >= beta) {
        // So good that even passing would do? Then a shallower look is enough.
        Position passed = position;
        passed.pass();
        const int value = -score(passed, depth - 3 - depth / 4 - (now >= beta + 200), -beta, -beta + 1, ply + 1, false);
        if (value >= beta) return value < CERTAIN ? value : beta;
    }

    rank_moves(position, room.begin, known ? known->play : 0, ply);
    add_placements(position, known ? known->play : 0);
    const Found found = best(position, room.begin, depth, alpha, beta, ply, now);
    if (!ply) favourite = found.play;
    const Memory::Kind kind = found.score <= alpha  ? Memory::AT_MOST
                              : found.score >= beta ? Memory::AT_LEAST
                                                    : Memory::EXACT;
    const int stored = is_mate(found.score) ? found.score + (found.score > 0 ? ply : -ply) : found.score;
    memory_.put(key, {std::max(depth, 0), stored, kind, encode(found.play)});
    return found.score;
}

// The score of a play for the player who makes it.
int Search::score_of(const Position& position, const Play& play, int depth, int alpha, int beta, int ply) {
    Position after = position;
    if (play.buys) after.apply(Action::buy(play.end.piece));
    after.apply(play.end);
    return -score(after, depth, -beta, -alpha, ply + 1);
}

void Search::rank_moves(const Position& position, std::size_t begin, std::uint16_t first, int ply) {
    const Board& board = position.state.board;
    const auto checks = checking_squares(board);
    for (std::size_t n = begin; n < candidates_.size(); ++n) {
        auto& [play, quiet, rank] = candidates_[n];
        const Action& move = play.end;
        const Piece piece = board.at[move.from];
        const Piece captured = piece == PAWN && move.to == board.en_passant ? PAWN : board.at[move.to];
        if (captured != NO_PIECE) {
            rank = 100'000 + 10 * PIECE_VALUES[captured] - PIECE_VALUES[piece];
        } else if (move.piece != NO_PIECE) {
            rank = 100'000 + PIECE_VALUES[move.piece];
        } else {
            quiet = move != killers_[ply] && !(checks[piece] & only(move.to));
            rank = quiet ? history_[board.turn][move.from][move.to] : 90'000;
        }
        if (encode(play) == first) rank = INFINITE;
    }
}

// The most promising ways to place a piece.
void Search::add_placements(const Position& position, std::uint16_t first) {
    const Board& board = position.state.board;
    const Color us = board.turn;
    const std::size_t begin = candidates_.size();
    std::array<Squares, 6> checks{};
    Squares attacked = 0;
    int before = 0;
    each_source(position.state, [&](const State& state, Piece piece, bool buys) {
        const auto [pawns, empty] = rules::placing_squares(state);
        if (!(pawns | empty)) return;
        if (!attacked) {  // The first time. The enemy king always attacks something.
            checks = checking_squares(board);
            attacked = attacked_by(board, other(us));
            before = worth_in_hand(position.state, us, false);
        }
        State left = state;
        --left.pockets[us][piece];
        const int on_pawn = worth_in_hand(left, us, false) - before;
        left.points[us] -= rules::EMPTY_SQUARE_FEE;
        const int on_empty = worth_in_hand(left, us, false) - before;
        for_each(pawns | empty, [&](int square) {
            const Play play{Action::place(piece, square), buys};
            int value = SQUARE_VALUES.of[us][piece][square];
            value += pawns & only(square) ? on_pawn - SQUARE_VALUES.of[us][PAWN][square] : on_empty;
            if (attacked & only(square)) value -= PIECE_VALUES[piece] / 2;
            const bool is_first = encode(play) == first, check = checks[piece] & only(square);
            candidates_.push_back({play, !is_first && !check, is_first ? INFINITE : (check ? 95'000 : 80'000) + value});
        });
    });
    if (thorough) return;
    const auto quiet = std::partition(candidates_.begin() + begin, candidates_.end(), [](const Candidate& c) { return !c.quiet; });
    if (static_cast<std::size_t>(candidates_.end() - quiet) <= QUIET_PLACEMENTS) return;
    std::nth_element(quiet, quiet + QUIET_PLACEMENTS, candidates_.end(),
                     [](const Candidate& a, const Candidate& b) { return a.rank > b.rank; });
    candidates_.erase(quiet + QUIET_PLACEMENTS, candidates_.end());
}

// Moves the best of the candidates from `begin` to there. Usually only a few are needed,
// so this is quicker than sorting them all.
Search::Candidate Search::next_best(std::size_t begin) {
    const auto start = candidates_.begin() + begin;
    std::iter_swap(start, std::max_element(start, candidates_.end(),
                                           [](const Candidate& a, const Candidate& b) { return a.rank < b.rank; }));
    return *start;
}

Search::Found Search::best(
    const Position& position, std::size_t begin, int depth, int alpha, int beta, int ply, int now
) {
    const std::size_t end = candidates_.size();
    const int original = alpha;
    const bool in_check = now == -INFINITE;
    const int most = in_check ? now : now + HOPE * depth;  // What a quiet play can reach, roughly.
    const bool hopeless = !in_check && !thorough && depth <= 3 && most <= alpha && std::abs(alpha) < CERTAIN;
    Found found{-INFINITE, {}};
    for (std::size_t n = begin; n < end; ++n) {
        const Candidate candidate = next_best(n);
        const std::size_t index = n - begin;
        if (hopeless && candidate.quiet && index) {
            found.score = std::max(found.score, most);
            continue;
        }
        int value;
        if (index == 0) {
            value = score_of(position, candidate.play, depth - 1, alpha, beta, ply);
        } else {
            // Expect the first to be best: only check that this one is not better, and look less
            // deep at unremarkable ones. Search again properly when that is wrong.
            int less = 0;
            if (candidate.quiet && index >= 3 && depth >= 2 && !in_check && !thorough)
                less = std::min(depth - 1, 1 + (index >= 8) + (index >= 20));
            value = score_of(position, candidate.play, depth - 1 - less, alpha, alpha + 1, ply);
            if (value > alpha && (less || value < beta))
                value = score_of(position, candidate.play, depth - 1, alpha, beta, ply);
        }
        if (value > found.score) found = {value, candidate.play};
        alpha = std::max(alpha, value);
        if (alpha >= beta) {
            if (candidate.quiet && candidate.play.end.kind == Kind::MOVE) {
                const Action& move = candidate.play.end;
                killers_[ply] = move;
                int& good = history_[position.state.board.turn][move.from][move.to];
                good = std::min(70'000, good + depth * depth);
            }
            break;
        }
    }
    if (found.score < -CERTAIN && !in_check) return stop_mate(position, begin, depth, original, beta, ply, found);
    return found;
}

// Before calling it a forced mate, try the placements that were skipped, and lucky rolls.
Search::Found Search::stop_mate(
    const Position& position, std::size_t begin, int depth, int alpha, int beta, int ply, Found found
) {
    std::array<Squares, 6> tried{};
    for (std::size_t n = begin; n < candidates_.size(); ++n)
        if (const Action& action = candidates_[n].play.end; action.kind == Kind::PLACE)
            tried[action.piece] |= only(action.to);
    each_source(position.state, [&](const State& state, Piece piece, bool buys) {
        const auto [pawns, empty] = rules::placing_squares(state);
        for_each((pawns | empty) & ~tried[piece], [&](int square) {
            if (found.score >= -CERTAIN) return;
            const Play play{Action::place(piece, square), buys};
            const int value = score_of(position, play, depth - 1, std::max(alpha, found.score), beta, ply);
            if (value > found.score) found = {value, play};
        });
    });
    if (found.score >= -CERTAIN) return found;

    rules::Actions spending;
    rules::add_spending(position.state, spending);
    if (std::ranges::none_of(spending, [](const Action& action) { return action.kind == Kind::ROLL; })) return found;
    for (const Piece piece : {KNIGHT, BISHOP, ROOK, QUEEN}) {
        if (!(rules::ROLL_WEIGHTS[piece] > 0)) continue;
        Position rolled = position;
        rolled.apply(Action::roll(piece));
        const auto [pawns, empty] = rules::placing_squares(rolled.state);
        for_each(pawns | empty, [&](int square) {
            if (found.score >= -CERTAIN) return;
            // A roll that only delays the mate counts as well: the number of moves is a promise.
            const Play play{Action::place(piece, square)};
            const int value = score_of(rolled, play, depth - 1, std::max(alpha, found.score), -CERTAIN, ply);
            found.score = std::max(found.score, value);
        });
        if (found.score >= -CERTAIN) return {-LOST, found.play};
    }
    return found;
}

// At the end of a line, play out captures so that no trade is judged halfway.
int Search::settle(const Position& position, int alpha, int beta, int ply) {
    const Board& board = position.state.board;
    const Color us = board.turn;
    if (count(board.colors[us]) <= 6) {  // Stalemate takes having few pieces.
        bool can_move = false;
        board.legal_moves([&](int, int, Piece) { can_move = true; });
        if (!can_move) return 0;
    }
    const int now = position.judge();
    int best = now;
    alpha = std::max(alpha, best);
    if (alpha >= beta) return best;

    const Room room{candidates_, candidates_.size()};
    const std::size_t begin = room.begin;
    const auto captured = [&](const Action& move) { return board.at[move.to] == NO_PIECE ? PAWN : board.at[move.to]; };
    const auto add = [&](int from, int to, Piece promotion) {
        const Action move = Action::move(from, to, promotion);
        candidates_.push_back({{move}, false, 10 * PIECE_VALUES[captured(move)] - PIECE_VALUES[board.at[from]]});
    };
    board.legal_moves(add, board.colors[other(us)]);
    const std::size_t end = candidates_.size();
    for (std::size_t n = begin; n < end; ++n) {
        const Play play = next_best(n).play;
        const int taken = PIECE_VALUES[captured(play.end)];
        if (play.end.piece == NO_PIECE) {
            if (now + taken + HOPE <= alpha) {
                best = std::max(best, now + taken + HOPE);  // Even for free it would not be enough.
                continue;
            }
            // A pawn would take back, which makes it a bad trade for a bigger piece.
            const bool guarded = TABLES.pawn[us][play.end.to] & board.of(other(us), PAWN);
            if (guarded && PIECE_VALUES[board.at[play.end.from]] > taken + 100) continue;
        }
        const int value = score_of(position, play, 0, alpha, beta, ply);
        best = std::max(best, value);
        alpha = std::max(alpha, value);
        if (alpha >= beta) break;
    }
    return best;
}

}  // namespace engine
