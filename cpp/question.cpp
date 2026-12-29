#include "question.hpp"

#include <algorithm>
#include <istream>
#include <sstream>

namespace engine {

using namespace chess;
using rules::Kind;

Question read_question(std::istream& input) {
    Question question;
    for (std::string line; std::getline(input, line);) {
        std::istringstream values(line);
        std::string name, rest;
        values >> name >> std::ws;
        if (name == "fen" || name == "earlier") {
            std::getline(values, rest);
            if (name == "fen") question.state.board = Board(rest);
            else question.positions.push_back(rest);
        } else if (name == "points") {
            values >> question.state.points[WHITE] >> question.state.points[BLACK];
        } else if (name == "white" || name == "black") {
            auto& pocket = question.state.pockets[name == "white" ? WHITE : BLACK];
            values >> pocket[KNIGHT] >> pocket[BISHOP] >> pocket[ROOK] >> pocket[QUEEN];
        } else if (name == "seconds") {
            values >> question.seconds;
        } else if (name == "threads") {
            values >> question.threads;
        } else if (name == "level") {
            values >> question.level;
        } else if (name == "seed") {
            values >> question.seed;
        } else {
            throw std::invalid_argument("Unknown line: " + line);
        }
        if (values.fail()) throw std::invalid_argument("Cannot read: " + line);
    }
    question.threads = std::clamp(question.threads, 1, 64);
    return question;
}

std::vector<Option> options_in(const Question& question) {
    const Position start(question.state);
    std::vector<Option> options;
    rules::Actions actions;
    rules::legal_actions(question.state, actions);
    const auto add = [&](Action action) {
        options.push_back({action, start});
        options.back().after.apply(action);
    };
    for (const Action action : actions) {
        if (action.kind == Kind::BUY || action.kind == Kind::ROLL) continue;
        add(action);
        const std::string position = options.back().after.state.board.position();
        options.back().draws = action.kind == Kind::MOVE && std::ranges::find(question.positions, position) != question.positions.end();
    }
    std::ranges::stable_sort(options, {}, [](const Option& option) { return option.after.judge(); });
    for (const Action action : actions)
        if (action.kind == Kind::BUY) add(action);
    for (const Action action : actions)
        if (action.kind == Kind::ROLL)
            for (const Piece piece : {KNIGHT, BISHOP, ROOK, QUEEN})
                if (rules::ROLL_WEIGHTS[piece] > 0) add(Action::roll(piece));
    return options;
}

std::string described(Action action) {
    const std::string piece = action.piece == NO_PIECE ? "" : std::string{PIECE_LETTERS[action.piece]};
    if (action.kind == Kind::MOVE)
        return R"("type": "move", "uci": ")" + square_name(action.from) + square_name(action.to) + piece + '"';
    if (action.kind == Kind::ROLL) return R"("type": "roll")";
    if (action.kind == Kind::BUY) return R"("type": "buy", "piece": ")" + piece + '"';
    return R"("type": "place", "piece": ")" + piece + R"(", "square": ")" + square_name(action.to) + '"';
}

std::string described(Action action, const Board& board) {
    if (action.kind != Kind::PLACE) return described(action);
    const int fee = board.at[action.to] == NO_PIECE ? rules::EMPTY_SQUARE_FEE : 0;
    return described(action) + R"(, "fee": )" + std::to_string(fee);
}

}  // namespace engine
