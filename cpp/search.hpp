// Looking ahead: alpha-beta over moves, placements and purchases of both sides, in which
// every position includes what both players have in hand.
//
// A mate is only reported when no reply prevents it, counting every piece that the other
// side could place, buy, or even be lucky enough to roll.
#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <memory>
#include <optional>
#include <vector>

#include "judgement.hpp"

namespace engine {

inline constexpr int MATE = 100'000;  // Minus the number of turns it takes.
inline constexpr int INFINITE = 10 * MATE;
inline constexpr int CERTAIN = MATE / 2;  // Scores beyond this are forced mates.
inline constexpr int LOST = 2500;  // Losing to a mate that only a lucky roll can stop.
inline constexpr int DEEPEST = 60;  // Turns to look ahead. The memory has room for 63.

// What a player does with a turn: a move or a placement, perhaps after buying that piece.
struct Play {
    Action end;
    bool buys = false;
    bool operator==(const Play&) const = default;
};

// What was found out about positions, shared by all threads.
//
// Nothing is locked. An entry that two threads wrote at once does not match its key anymore.
class Memory {
public:
    enum Kind { EXACT = 1, AT_LEAST, AT_MOST };
    struct Entry {
        int depth, score;
        Kind kind;
        std::uint16_t play;  // The best one, encoded, or 0.
    };

    explicit Memory(std::size_t buckets);  // A power of two. Each takes 64 bytes.
    std::optional<Entry> get(Squares key) const;
    void put(Squares key, Entry entry);

private:
    struct Slot {
        std::uint64_t check, data;
    };
    struct Free {
        void operator()(void* memory) const { std::free(memory); }
    };
    static constexpr int IN_BUCKET = 4;
    Slot* bucket(Squares key) const { return slots_.get() + (key & mask_) * IN_BUCKET; }

    std::unique_ptr<Slot[], Free> slots_;
    std::size_t mask_;
};

struct Stopped {};  // Thrown out of a search when `stop` is set or `budget` is used up.

class Search {
public:
    bool thorough = false;  // Without the shortcuts that may overlook a quiet way to a shorter mate.
    std::uint64_t budget = ~std::uint64_t{0};  // How many positions it may still look at.
    Play favourite{};  // The best play in the last position that was searched with ply 0.

    // `root` is the position that everything started from.
    Search(Memory& memory, const std::atomic<bool>& stop, const Board& root);

    // From the view of the player to move. Exact between alpha and beta, else only a limit.
    int score(const Position& position, int depth, int alpha, int beta, int ply, bool may_pass = true);

private:
    struct Candidate {
        Play play;
        bool quiet;
        int rank;
    };
    // The candidates of a position go behind those of the positions before it, and leave with it.
    struct Room {
        std::vector<Candidate>& all;
        std::size_t begin;
        ~Room() { all.erase(all.begin() + static_cast<std::ptrdiff_t>(begin), all.end()); }
    };
    struct Found {
        int score;
        Play play;
    };
    static constexpr int LONGEST = 200;  // Turns in one line, with checks and captures at the end.

    int score_of(const Position& position, const Play& play, int depth, int alpha, int beta, int ply);
    void rank_moves(const Position& position, std::size_t begin, std::uint16_t first, int ply);
    void add_placements(const Position& position, std::uint16_t first);
    Candidate next_best(std::size_t begin);
    Found best(const Position& position, std::size_t begin, int depth, int alpha, int beta, int ply, int now);
    Found stop_mate(const Position& position, std::size_t begin, int depth, int alpha, int beta, int ply, Found found);
    int settle(const Position& position, int alpha, int beta, int ply);

    Memory& memory_;
    const std::atomic<bool>& stop_;
    std::array<Squares, LONGEST + 1> line_{};  // Positions on the way to the current one.
    std::array<Action, LONGEST + 1> killers_{};
    int history_[2][64][64]{};
    std::vector<Candidate> candidates_;  // Of all positions on the line, one after the other.
};

}  // namespace engine
