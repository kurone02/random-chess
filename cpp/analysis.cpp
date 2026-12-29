// The strongest judgement of a position, for reviewing games. The bots do not use it.
//
// It is told the points and the pieces in hand of both players, and averages what a roll
// may bring over the odds. The threads divide the options in the position between them,
// and share what they find out.
//
// It reads one position from its input (see question.hpp), and prints an answer per line
// as JSON, each from looking further ahead than the one before.
#include <unistd.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <iostream>
#include <limits>
#include <mutex>
#include <numeric>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include "question.hpp"
#include "search.hpp"

namespace {

using namespace chess;
using namespace engine;
using rules::Kind;
using Clock = std::chrono::steady_clock;

constexpr std::size_t SHOWN = 3;
constexpr std::chrono::milliseconds FIRST_ANSWER{500};  // Before that, answers change too quickly to be of use.
constexpr std::size_t MEMORY = std::size_t{1} << 22;  // Buckets of 64 bytes: 256 MB.

constexpr double UNKNOWN = std::numeric_limits<double>::quiet_NaN();
bool known(double score) { return !std::isnan(score); }
bool is_mate(double score) { return std::abs(score) > CERTAIN; }

// Where the threads divide the work and write down the scores: a row per depth, a column per option.
struct Table {
    struct Cell {
        double score = UNKNOWN;
        Play then{};  // After spending: the best play.
        bool claimed = false;
    };
    using Row = std::vector<Cell>;

    std::vector<Row> rows;
    std::size_t ending = 0;  // How many options end the turn. They come first.
    std::size_t sure = 0;  // How many options, from the first, do not depend on luck.
    // The last row, once there is a forced mate. It only looks for shorter ones, without shortcuts.
    int mates_row = DEEPEST + 1;
    std::mutex mutex;

    explicit Table(const std::vector<Option>& options) : rows(DEEPEST + 1, Row(options.size())) {
        ending = std::ranges::count_if(options, [](const Option& option) { return !option.spends(); });
        sure = std::ranges::count_if(options, [](const Option& option) { return option.action.kind != Kind::ROLL; });
    }

    // What an action must beat to be shown.
    int third(int depth) const {
        std::vector<double> scores;
        for (std::size_t n = 0; n < ending; ++n)
            if (known(rows[depth][n].score)) scores.push_back(rows[depth][n].score);
        if (scores.size() < SHOWN) return -INFINITE;
        std::ranges::nth_element(scores, scores.begin() + (SHOWN - 1), std::greater{});
        return static_cast<int>(std::nearbyint(scores[SHOWN - 1]));
    }

    // How many turns the shortest certain mate takes that was found up to this depth, or 0.
    int turns_to_win(int depth) const {
        double best = 0;
        for (int d = 1; d <= depth; ++d)
            for (std::size_t n = 0; n < sure; ++n)
                if (rows[d][n].score > best) best = rows[d][n].score;
        return best > CERTAIN ? static_cast<int>(std::nearbyint(MATE - best)) : 0;
    }

    // What was last written about an option, up to this depth.
    Cell latest(std::size_t option, int depth) const {
        for (; depth > 0; --depth)
            if (known(rows[depth][option].score)) return rows[depth][option];
        return {};
    }

    void write(int depth, std::size_t option, double score, const Play& then) {
        rows[depth][option].score = score;
        rows[depth][option].then = then;
        if (mates_row <= DEEPEST) return;
        const bool wins = score > CERTAIN && option < sure;
        if (!wins && !std::ranges::all_of(rows[depth], [](const Cell& cell) { return is_mate(cell.score); })) return;
        int last = depth;
        for (int d = depth; d <= DEEPEST; ++d)
            if (std::ranges::any_of(rows[d], &Cell::claimed)) last = d;
        mates_row = last + 1;
    }
};

// Scores options until it is told to stop.
class Worker {
public:
    Worker(Table& table, const std::vector<Option>& options, Memory& memory, const std::atomic<bool>& stop, const Board& root)
        : table_(table), options_(options), stop_(stop), search_(memory, stop, root), order_(options.size()) {
        std::iota(order_.begin(), order_.end(), std::size_t{0});
    }

    void run() {
        try {
            for (int depth = 1; depth <= DEEPEST; ++depth)
                if (!work_through(depth)) return;
        } catch (const Stopped&) {
        }
    }

private:
    bool work_through(int depth) {
        Table::Row before;
        int guess;
        {
            const std::lock_guard lock(table_.mutex);
            if (depth > table_.mates_row) return false;
            before = table_.rows[depth - 1];
            // Scores go up and down with whose turn comes last, so the lower of the two is a safe guess.
            guess = std::min(table_.third(depth - 1), table_.third(std::max(depth - 2, 0))) - 30;
        }
        if (depth > 1)
            std::ranges::stable_sort(order_, {}, [&](std::size_t n) {
                return std::pair(n >= table_.ending, known(before[n].score) ? -before[n].score : INFINITE);
            });
        while (true) {
            std::size_t number;
            bool only_mates;
            {
                const std::lock_guard lock(table_.mutex);
                const auto free = std::ranges::find_if(order_, [&](std::size_t n) { return !table_.rows[depth][n].claimed; });
                if (free == order_.end()) return true;
                number = *free;
                table_.rows[depth][number].claimed = true;
                only_mates = depth >= table_.mates_row;
            }
            if (stop_.load(std::memory_order_relaxed)) return false;
            if (only_mates && look_for_shorter_mate(depth, number)) continue;

            const Option& option = options_[number];
            double score = 0;
            if (option.spends()) score = after_spending(option.after, depth, before[number].score);
            else if (!option.draws) score = after_action(option.after, depth, guess);
            const std::lock_guard lock(table_.mutex);
            table_.write(depth, number, score, search_.favourite);
        }
    }

    double after_action(const Position& after, int depth, int guess) {
        const auto needed = [&] {
            const std::lock_guard lock(table_.mutex);
            return table_.third(depth);
        };
        int alpha = std::max(guess, needed());
        while (true) {
            const int score = -search_.score(after, depth - 1, -INFINITE, -alpha, 1);
            if (score > alpha) return score;
            const int now_needed = needed();
            if (alpha <= now_needed) return score - 0.001;  // That only says "no better than", so rank it below.
            alpha = now_needed;  // The guess was too high.
        }
    }

    // Looks near the previous score first, which is quicker.
    double after_spending(const Position& after, int depth, double before) {
        if (known(before) && !is_mate(before)) {
            const int middle = static_cast<int>(before), low = middle - 80, high = middle + 80;
            const int score = search_.score(after, depth, low, high, 0);
            if (low < score && score < high) return score;
        }
        return search_.score(after, depth, -INFINITE, INFINITE, 0);
    }

    // Writes down the best that is known about an option in the last row, if anything is.
    bool look_for_shorter_mate(int depth, std::size_t number) {
        int turns;
        {
            const std::lock_guard lock(table_.mutex);
            turns = table_.turns_to_win(depth);
        }
        const Option& option = options_[number];
        Table::Cell mate;
        if (number < table_.sure && !option.draws) mate = shortest_mate(option, turns);
        const std::lock_guard lock(table_.mutex);
        Table::Cell best = table_.latest(number, depth);
        if (known(mate.score) && !(turns && best.score > mate.score)) best = mate;
        if (!known(best.score)) return false;
        table_.write(depth, number, best.score, best.then);
        return true;
    }

    // The score of an option if it wins within this many turns, or if 0 is given, if it loses.
    Table::Cell shortest_mate(const Option& option, int turns) {
        Table::Cell found;
        const int low = turns ? CERTAIN : -INFINITE;
        int enough = turns ? turns : DEEPEST;
        search_.thorough = true;
        try {
            // Checks are followed further than the depth, so the first mate found may not be the shortest.
            for (int depth = 1; depth <= enough; ++depth) {
                const int score = option.spends() ? search_.score(option.after, depth, low, INFINITE, 0)
                                                  : -search_.score(option.after, depth - 1, -INFINITE, -low, 1);
                if (score > CERTAIN || (score < -CERTAIN && !turns)) {
                    found.score = score;
                    found.then = search_.favourite;
                    enough = MATE - std::abs(score);
                }
            }
        } catch (const Stopped&) {
            if (!known(found.score)) throw;
        }
        search_.thorough = false;
        return found;
    }

    Table& table_;
    const std::vector<Option>& options_;
    const std::atomic<bool>& stop_;
    Search search_;
    std::vector<std::size_t> order_;
};

// -- answers ------------------------------------------------------------------------

struct Result {
    int depth = 0;  // Up to which every option was judged.
    Table::Row options;
};

// Compares options at the same depth, except that a forced mate holds at any depth.
Result collect(const Table& table) {
    Result result{0, Table::Row(table.rows[0].size())};
    for (int depth = 1; depth <= DEEPEST; ++depth) {
        const Table::Row& row = table.rows[depth];
        const auto is_known = [](const Table::Cell& cell) { return known(cell.score); };
        if (std::ranges::none_of(row, is_known)) break;
        const bool complete = result.depth == depth - 1 && std::ranges::all_of(row, is_known);
        for (std::size_t n = 0; n < row.size(); ++n)
            if (is_mate(row[n].score) || (complete && !is_mate(result.options[n].score))) result.options[n] = row[n];
        if (complete) result.depth = depth;
    }
    return result;
}

// Scores are in 1/100 pawn, and mates in moves. Both are positive when White is better.
std::string judged(double score, int sign) {
    std::ostringstream text;
    if (is_mate(score)) {
        const int moves = (static_cast<int>(std::nearbyint(MATE - std::abs(score))) + 1) / 2;
        text << R"("score": null, "mate": )" << sign * (score > 0 ? moves : -moves);
    } else {
        text << R"("score": )" << sign * static_cast<int>(std::nearbyint(score)) << R"(, "mate": null)";
    }
    return text.str();
}

// What to do with the turn after spending, and whether to buy the placed piece as well.
std::string planned(const Play& play, const Board& board) {
    std::string text = '{' + described(play.end, board);
    if (play.end.kind == Kind::PLACE) text += play.buys ? R"(, "buy": true)" : R"(, "buy": false)";
    return text + '}';
}

std::string answer(const Table& table, const std::vector<Option>& options, const State& state) {
    const Result result = collect(table);
    const Board& board = state.board;
    const int sign = board.turn == WHITE ? 1 : -1;

    std::vector<std::pair<double, std::size_t>> ranked;
    for (std::size_t n = 0; n < table.ending; ++n)
        if (known(result.options[n].score)) ranked.emplace_back(result.options[n].score, n);
    if (ranked.empty()) ranked.emplace_back(Position(state).judge(), 0);
    std::ranges::stable_sort(ranked, std::greater{}, [](const auto& option) { return option.first; });

    double value = ranked[0].first;
    std::string spend = "null";
    double average = 0, chances = 0, all_chances = 0;
    std::string after_roll;
    for (std::size_t n = table.ending; n < options.size(); ++n) {
        const auto& [score, then, _] = result.options[n];
        const Piece piece = options[n].action.piece;
        if (options[n].action.kind == Kind::ROLL) all_chances += rules::ROLL_WEIGHTS[piece];
        if (!known(score)) continue;
        if (options[n].action.kind == Kind::BUY && score > value) {
            value = score;
            spend = '{' + described(options[n].action, board) + R"(, "then": )" + planned(then, board) + '}';
        } else if (options[n].action.kind == Kind::ROLL) {
            average += rules::ROLL_WEIGHTS[piece] * std::clamp<double>(score, -LOST, LOST);
            chances += rules::ROLL_WEIGHTS[piece];
            if (!after_roll.empty()) after_roll += ", ";
            after_roll += std::string{'"', PIECE_LETTERS[piece], '"'} + ": " + planned(then, board);
        }
    }
    if (chances > 0 && chances == all_chances && average / chances > value) {
        value = average / chances;
        spend = R"({"type": "roll", "then": {)" + after_roll + "}}";
    }

    std::string text = '{' + judged(value, sign) + R"(, "depth": )" + std::to_string(std::min(result.depth, table.mates_row - 1)) +
                       R"(, "spend": )" + spend + R"(, "best": [)";
    for (std::size_t n = 0; n < std::min(SHOWN, ranked.size()); ++n) {
        const Option& option = options[ranked[n].second];
        text += (n ? ", {" : "{") + described(option.action, board) + R"(, "draws": )" + (option.draws ? "true" : "false") +
                ", " + judged(ranked[n].first, sign) + '}';
    }
    return text + "]}";
}

void analyse(const Question& question) {
    const auto started = Clock::now();
    const auto deadline = started + std::chrono::milliseconds(static_cast<long>(question.seconds * 1000));
    const std::vector<Option> options = options_in(question);
    if (options.empty()) throw std::invalid_argument("The game is over in this position.");

    Table table(options);
    Memory memory(MEMORY);
    std::atomic<bool> stop = false;
    std::mutex mutex;
    std::condition_variable finished;
    int running = question.threads;
    std::vector<std::jthread> threads;
    for (int n = 0; n < question.threads; ++n)
        threads.emplace_back([&] {
            Worker(table, options, memory, stop, question.state.board).run();
            const std::lock_guard lock(mutex);
            if (--running == 0) finished.notify_one();
        });

    std::string given;
    const auto give = [&] {
        const std::lock_guard lock(table.mutex);
        std::string found = answer(table, options, question.state);
        if (found != given) std::cout << (given = std::move(found)) << std::endl;
    };
    const auto is_settled = [&] {
        const std::lock_guard lock(table.mutex);
        return collect(table).depth >= table.mates_row;
    };
    const auto has_answer = [&] {
        const std::lock_guard lock(table.mutex);
        return collect(table).depth > 0;
    };
    while (Clock::now() < deadline && !is_settled()) {
        {
            std::unique_lock lock(mutex);
            const auto soon = std::min(Clock::now() + std::chrono::milliseconds(50), deadline);
            if (finished.wait_until(lock, soon, [&] { return running == 0; })) break;
        }
        if (Clock::now() - started >= FIRST_ANSWER && has_answer()) give();
    }
    stop = true;
    threads.clear();  // Waits for them.
    give();
}

}  // namespace

int main() {
    if (nice(5) == -1) {  // The bots play on a clock, so they go first. It does not matter if that fails.
    }
    try {
        analyse(read_question(std::cin));
    } catch (const std::exception& error) {
        std::cerr << "analysis: " << error.what() << std::endl;
        return 1;
    }
}
