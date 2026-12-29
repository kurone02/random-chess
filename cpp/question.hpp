// What the engine programs are asked, and what can be answered.
#pragma once

#include <iosfwd>
#include <optional>
#include <string>
#include <vector>

#include "judgement.hpp"

namespace engine {

struct Question {
    State state;
    std::vector<std::string> positions;  // That could come up again.
    double seconds = 1;
    int threads = 1;
    std::string level;  // Only for bots.
    std::optional<Action> played;  // Only for analysis: to be judged as well.
    std::uint64_t seed = 0;  // Only for bots: the same seed gives the same choices, if time does not matter.
};

// Every line is a name and its values. Only the first is needed:
//     fen <FEN>
//     points <White's> <Black's>
//     white <knights> <bishops> <rooks> <queens>     in hand, and the same for black
//     earlier <first four fields of the FEN>         once per position that could come up again
//     seconds <how long to think>
//     threads <how many>
//     played move <UCI> | place <piece> <square> | buy <piece> | roll <piece that came up>
//     level <of the bot>
//     seed <number>
// Throws std::invalid_argument for anything else.
Question read_question(std::istream& input);

// Something to judge: an action that ends the turn, or having spent points.
struct Option {
    Action action;
    Position after;  // For spending, it is still the same player's turn.
    bool draws = false;
    bool spends() const { return action.kind == rules::Kind::BUY || action.kind == rules::Kind::ROLL; }
};

// First what ends the turn, best looking first. Then buying. What depends on luck comes last:
// an option for every piece that a roll may bring.
std::vector<Option> options_in(const Question& question);

// The inside of a JSON object. With the board, it includes the notation and what placing costs.
std::string described(Action action);
std::string described(Action action, const Board& board);

}  // namespace engine
