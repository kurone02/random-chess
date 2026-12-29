// The computer opponent. It is only told what a human player in its seat would see, so the
// other player's points and pieces in hand count as none.
//
// It reads one position from its input (see question.hpp) and prints one action as JSON. A
// roll or purchase does not end the turn, so after one of those it has to be asked again.
#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <iostream>
#include <map>
#include <mutex>
#include <random>
#include <stop_token>
#include <thread>

#include "question.hpp"
#include "search.hpp"

namespace {

using namespace engine;
using rules::Kind;

struct Level {
    int depth;  // Turns to look ahead, where one turn is one player's action.
    std::uint64_t budget;  // How many positions it may look at, so that it is as strong on any computer.
    int noise;  // Up to this much random error in judging a choice, in 1/100 pawn.
    double blunder;  // Chance of playing something completely random.
};
constexpr std::uint64_t ANY = ~std::uint64_t{0};
const std::map<std::string, Level> LEVELS{
    {"easy", {1, ANY, 100, 0.08}},
    {"medium", {2, ANY, 10, 0}},
    {"hard", {DEEPEST, 15'000, 0, 0}},
    {"impossible", {DEEPEST, ANY, 0, 0}},  // Only the time limit stops it.
};

constexpr std::size_t MEMORY = std::size_t{1} << 20;  // Buckets of 64 bytes: 64 MB, if all are used.

// What the bot can decide on. A roll is one choice with several outcomes.
struct Choice {
    std::vector<const Option*> outcomes;
    double score = 0;
};

std::vector<Choice> choices_in(const std::vector<Option>& options) {
    std::vector<Choice> choices;
    for (const Option& option : options) {
        const bool same_roll = option.action.kind == Kind::ROLL && !choices.empty() &&
                               choices.back().outcomes[0]->action.kind == Kind::ROLL;
        if (!same_roll) choices.emplace_back();
        choices.back().outcomes.push_back(&option);
    }
    return choices;
}

// Exact if it is more than alpha, else only a limit.
double score_of(Search& search, const Choice& choice, int depth, int alpha) {
    const Option& option = *choice.outcomes[0];
    if (option.draws) return 0;  // Going back to an earlier position heads for a draw.
    if (!option.spends()) return -search.score(option.after, depth - 1, -INFINITE, -alpha, 1);
    if (option.action.kind == Kind::BUY) return search.score(option.after, depth, alpha, INFINITE, 0);
    double sum = 0, chances = 0;
    for (const Option* outcome : choice.outcomes) {
        const double chance = rules::ROLL_WEIGHTS[outcome->action.piece];
        sum += chance * std::clamp(search.score(outcome->after, depth, -INFINITE, INFINITE, 0), -LOST, LOST);
        chances += chance;
    }
    return sum / chances;
}

Action choose(const Question& question, const Level& level) {
    const std::vector<Option> options = options_in(question);
    if (options.empty()) throw std::invalid_argument("The game is over in this position.");
    std::vector<Choice> choices = choices_in(options);
    std::mt19937_64 random(question.seed);
    if (std::bernoulli_distribution(level.blunder)(random)) {
        const auto ending = std::ranges::count_if(options, [](const Option& option) { return !option.spends(); });
        return options[std::uniform_int_distribution<std::ptrdiff_t>(0, ending - 1)(random)].action;
    }
    // Equally good choices should not always be played in the same order.
    std::ranges::shuffle(choices, random);
    std::ranges::stable_sort(choices, {}, [](const Choice& choice) {
        const Option& option = *choice.outcomes[0];
        return option.spends() ? INFINITE : option.after.judge();
    });

    std::atomic<bool> stop = false;
    const std::jthread timer([&](std::stop_token done) {
        std::mutex mutex;
        std::unique_lock lock(mutex);
        std::condition_variable_any().wait_for(
            lock, done, std::chrono::milliseconds(static_cast<long>(question.seconds * 1000)), [] { return false; });
        stop = true;
    });
    Memory memory(MEMORY);
    Search search(memory, stop, question.state.board);
    search.budget = level.budget;
    std::uniform_real_distribution<double> noise(0, level.noise);

    const auto by_score = [](const Choice& a, const Choice& b) { return a.score > b.score; };
    for (int depth = 1; depth <= level.depth; ++depth) {
        std::size_t finished = 0;
        int alpha = -INFINITE;
        try {
            for (Choice& choice : choices) {
                const double score = score_of(search, choice, depth, alpha);
                choice.score = score;
                if (level.noise) choice.score += noise(random);  // Only exact scores can take that...
                else alpha = std::max(alpha, static_cast<int>(score));  // ...which rules out this cut.
                ++finished;
            }
        } catch (const Stopped&) {
        }
        // The previous favourite was searched first, so a partial round can only improve on it.
        std::stable_sort(choices.begin(), choices.begin() + static_cast<std::ptrdiff_t>(finished), by_score);
        if (finished < choices.size() || std::abs(choices[0].score) > CERTAIN) break;
    }
    return choices[0].outcomes[0]->action;
}

}  // namespace

int main() {
    try {
        const Question question = read_question(std::cin);
        const auto level = LEVELS.find(question.level);
        if (level == LEVELS.end()) throw std::invalid_argument("There is no level called " + question.level);
        std::cout << '{' << described(choose(question, level->second)) << '}' << std::endl;
    } catch (const std::exception& error) {
        std::cerr << "bot: " << error.what() << std::endl;
        return 1;
    }
}
