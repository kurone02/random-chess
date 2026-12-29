// Makes the rules usable from Python as the module `rules`. Colors are "w" and "b", and
// pieces are the letters n, b, r and q, as everywhere in the backend.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <map>

#include "rules.hpp"

namespace py = pybind11;
using namespace rules;

namespace {

const std::array<std::string, 2> COLORS{"w", "b"};
constexpr std::array POCKET{chess::KNIGHT, chess::BISHOP, chess::ROOK, chess::QUEEN};

std::string letter(Piece piece) { return std::string{chess::PIECE_LETTERS[piece]}; }

// A price list as a dict, without the pieces that have no price.
template <class Number>
py::dict by_piece(const std::array<Number, 6>& values) {
    py::dict result;
    for (std::size_t piece = 0; piece < values.size(); ++piece)
        if (values[piece] > 0) result[py::str(letter(static_cast<Piece>(piece)))] = values[piece];
    return result;
}

using Points = std::map<std::string, int>;
using Pockets = std::map<std::string, std::map<std::string, int>>;

Game load(const std::string& fen, const Points& points, const Pockets& pockets, std::vector<std::string> positions) {
    State state;
    state.board = Board(fen);
    for (std::size_t color = 0; color < 2; ++color) {
        state.points[color] = points.at(COLORS[color]);
        for (const auto& [name, held] : pockets.at(COLORS[color])) {
            const Piece piece = chess::parse_piece(name);
            if (std::ranges::find(POCKET, piece) == POCKET.end() || held < 0)
                throw std::invalid_argument("Bad pieces in hand.");
            state.pockets[color][piece] = held;
        }
    }
    return Game(state, std::move(positions));
}

// Python keeps the order in dicts, and these are stored, so it should always be the same.
py::dict points_of(const Game& game) {
    return py::dict(py::arg("w") = game.state.points[0], py::arg("b") = game.state.points[1]);
}

py::dict pockets_of(const Game& game) {
    py::dict pockets;
    for (std::size_t color = 0; color < 2; ++color) {
        py::dict pocket;
        for (const Piece piece : POCKET) pocket[py::str(letter(piece))] = game.state.pockets[color][piece];
        pockets[py::str(COLORS[color])] = pocket;
    }
    return pockets;
}

}  // namespace

PYBIND11_MODULE(rules, module) {
    module.doc() = "The rules of Random Chess.";
    py::register_exception<IllegalAction>(module, "IllegalAction");

    module.attr("START_FEN") = START_FEN;
    module.attr("START_POINTS") = py::dict(py::arg("w") = START_POINTS[0], py::arg("b") = START_POINTS[1]);
    module.attr("POINTS_PER_TURN") = POINTS_PER_TURN;
    module.attr("ROLL_PRICE") = ROLL_PRICE;
    module.attr("EMPTY_SQUARE_FEE") = EMPTY_SQUARE_FEE;
    module.attr("CAPTURE_POINTS") = by_piece(CAPTURE_POINTS);
    module.attr("BUY_PRICES") = by_piece(BUY_PRICES);
    module.attr("ROLL_WEIGHTS") = by_piece(ROLL_WEIGHTS);

    // For following a stored game: the position as repetition compares it...
    module.def("position", [](const std::string& fen) { return Board(fen).position(); }, py::arg("fen"));
    // ...and whether the action that led to it means that no earlier one can come back.
    module.def("is_final", [](const std::string& action, const std::string& fen) {
        return is_final(action == "place" ? Kind::PLACE : Kind::MOVE, Board(fen));
    }, py::arg("action"), py::arg("fen"));

    py::class_<Game>(module, "Game")
        .def(py::init<>())
        .def(py::init(&load), py::arg("fen"), py::arg("points"), py::arg("pockets"),
             py::arg("positions") = std::vector<std::string>{})
        .def("move", &Game::move, py::arg("uci"))
        .def("place", &Game::place, py::arg("piece"), py::arg("square"))
        .def("buy", &Game::buy, py::arg("piece"))
        .def("check_roll", &Game::check_roll)
        .def("roll", &Game::roll, py::arg("piece"))
        .def("notation", &Game::notation, py::arg("kind"), py::arg("piece"), py::arg("target"))
        .def("legal_moves", &Game::legal_moves)
        .def("placeable_squares", &Game::placeable_squares)
        .def("empty_squares", &Game::empty_squares)
        .def("cannot_mate", [](const Game& game, const std::string& color) {
            return game.state.board.cannot_mate(color == COLORS[0] ? chess::WHITE : chess::BLACK);
        }, py::arg("color"))
        .def_property_readonly("fen", [](const Game& game) { return game.state.board.fen(); })
        .def_property_readonly("turn", [](const Game& game) { return COLORS[game.state.board.turn]; })
        .def_property_readonly("check", [](const Game& game) { return game.state.board.is_check(); })
        .def_property_readonly("points", &points_of)
        .def_property_readonly("pockets", &pockets_of)
        .def_readonly("positions", &Game::positions)
        .def_property_readonly("winner", [](const Game& game) -> py::object {
            if (game.result != Outcome::CHECKMATE) return py::none();
            return py::str(COLORS[chess::other(game.state.board.turn)]);
        })
        .def_property_readonly("end_reason", [](const Game& game) -> py::object {
            if (game.result == Outcome::PLAYING) return py::none();
            return py::str(std::string(describe(game.result)));
        });
}
