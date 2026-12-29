#include "question.hpp"

#include <algorithm>
#include <istream>
#include <sstream>

namespace engine {

using namespace chess;
using rules::Kind;

namespace {

Action read_action(std::istream& values) {
    std::string kind, first, second;
    values >> kind >> first;
    if (kind == "move" && first.size() >= 4)
        return Action::move(parse_square(first.substr(0, 2)), parse_square(first.substr(2, 2)), parse_piece(first.substr(4)));
    const Piece piece = parse_piece(first);
    if (kind == "buy") return Action::buy(piece);
    if (kind == "roll") return Action::roll(piece);
    values >> second;
    return Action::place(piece, parse_square(second));
}

}  // namespace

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
        } else if (name == "played") {
            question.played = read_action(values);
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
    const std::string text = described(action) + R"(, "notation": ")" + rules::notation(board, action) + '"';
    if (action.kind != Kind::PLACE) return text;
    const int fee = board.at[action.to] == NO_PIECE ? rules::EMPTY_SQUARE_FEE : 0;
    return text + R"(, "fee": )" + std::to_string(fee);
}

}  // namespace engine
