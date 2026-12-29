#include "board.hpp"

#include <charconv>
#include <stdexcept>
#include <vector>

namespace chess {

namespace {

// Random numbers whose combination makes up Board::key. Fixed, so that every process agrees.
struct Keys {
    Squares piece[2][6][64], en_passant[8], black_to_move;

    Keys() {
        Squares state = 2026;
        const auto next = [&state] {  // The splitmix64 generator.
            Squares value = state += 0x9e3779b97f4a7c15;
            value = (value ^ value >> 30) * 0xbf58476d1ce4e5b9;
            value = (value ^ value >> 27) * 0x94d049bb133111eb;
            return value ^ value >> 31;
        };
        for (auto& color : piece)
            for (auto& kind : color)
                for (Squares& square : kind) square = next();
        for (Squares& file : en_passant) file = next();
        black_to_move = next();
    }
};
const Keys KEYS;

Squares step(int square, int files, int ranks) {
    const int file = file_of(square) + files, rank = rank_of(square) + ranks;
    return file < 0 || file > 7 || rank < 0 || rank > 7 ? 0 : only(rank * 8 + file);
}

Squares ray(int square, int files, int ranks) {
    Squares squares = 0;
    for (int distance = 1; distance < 8; ++distance) squares |= step(square, files * distance, ranks * distance);
    return squares;
}

int parse_count(const std::string& text, int least) {
    int number = 0;
    const char* end = text.data() + text.size();
    const auto [stop, error] = std::from_chars(text.data(), end, number);
    if (error != std::errc{} || stop != end || number < least) throw std::invalid_argument("Bad move counter in FEN.");
    return number;
}

}  // namespace

Tables::Tables() {
    for (int square = 0; square < 64; ++square) {
        knight[square] = king[square] = 0;
        for (const int a : {-1, 1})
            for (const int b : {-2, 2}) knight[square] |= step(square, a, b) | step(square, b, a);
        for (int files = -1; files <= 1; ++files)
            for (int ranks = -1; ranks <= 1; ++ranks)
                if (files || ranks) king[square] |= step(square, files, ranks);
        pawn[WHITE][square] = step(square, -1, 1) | step(square, 1, 1);
        pawn[BLACK][square] = step(square, -1, -1) | step(square, 1, -1);

        const Squares row = ray(square, 1, 0) | ray(square, -1, 0);
        file[square] = ray(square, 0, 1) | ray(square, 0, -1);
        diagonal[square] = ray(square, 1, 1) | ray(square, -1, -1);
        antidiagonal[square] = ray(square, 1, -1) | ray(square, -1, 1);

        for (int to = 0; to < 64; ++to) {
            between[square][to] = line[square][to] = 0;
            for (const Squares whole : {row, file[square], diagonal[square], antidiagonal[square]})
                if (whole & only(to)) line[square][to] = whole | only(square);
        }
        for (int files = -1; files <= 1; ++files)
            for (int ranks = -1; ranks <= 1; ++ranks) {
                if (!files && !ranks) continue;
                Squares passed = 0;
                for (int distance = 1; distance < 8; ++distance) {
                    const Squares next = step(square, files * distance, ranks * distance);
                    if (!next) break;
                    between[square][first(next)] = passed;
                    passed |= next;
                }
            }
    }
    for (int from = 0; from < 8; ++from)
        for (int occupied = 0; occupied < 256; ++occupied) {
            int reached = 0;
            for (const int direction : {-1, 1})
                for (int to = from + direction; to >= 0 && to < 8; to += direction) {
                    reached |= 1 << to;
                    if (occupied >> to & 1) break;
                }
            rank[from][occupied] = static_cast<std::uint8_t>(reached);
        }
}

const Tables TABLES;

std::string square_name(int square) {
    return {static_cast<char>('a' + file_of(square)), static_cast<char>('1' + rank_of(square))};
}

int parse_square(std::string_view name) {
    if (name.size() != 2 || name[0] < 'a' || name[0] > 'h' || name[1] < '1' || name[1] > '8') return NO_SQUARE;
    return (name[1] - '1') * 8 + (name[0] - 'a');
}

Piece parse_piece(std::string_view letter) {
    const auto index = letter.size() == 1 ? PIECE_LETTERS.find(letter[0]) : std::string_view::npos;
    return index == std::string_view::npos ? NO_PIECE : static_cast<Piece>(index);
}

Board::Board(std::string_view fen) : Board() {
    std::vector<std::string> fields(1);
    for (const char letter : fen) {
        if (letter != ' ') fields.back() += letter;
        else if (!fields.back().empty()) fields.emplace_back();
    }
    if (fields.back().empty()) fields.pop_back();
    if (fields.size() < 2 || fields.size() > 6) throw std::invalid_argument("A FEN has two to six parts.");

    int rank = 7, file = 0;
    for (const char letter : fields[0]) {
        if (letter == '/') {
            if (file != 8 || rank == 0) throw std::invalid_argument("Bad rows in FEN.");
            --rank;
            file = 0;
        } else if (letter >= '1' && letter <= '8') {
            file += letter - '0';
        } else {
            const bool white = letter >= 'A' && letter <= 'Z';
            const char lower = static_cast<char>(white ? letter - 'A' + 'a' : letter);
            const Piece piece = parse_piece({&lower, 1});
            if (piece == NO_PIECE || file > 7) throw std::invalid_argument("Bad piece in FEN.");
            put(rank * 8 + file++, piece, white ? WHITE : BLACK);
        }
        if (file > 8) throw std::invalid_argument("Bad rows in FEN.");
    }
    if (rank != 0 || file != 8) throw std::invalid_argument("Bad rows in FEN.");
    if (count(of(WHITE, KING)) != 1 || count(of(BLACK, KING)) != 1)
        throw std::invalid_argument("Both sides need one king.");
    if (of(WHITE, PAWN) >> 56 || of(BLACK, PAWN) & 255)
        throw std::invalid_argument("A pawn cannot stand on its last rank.");

    if (fields[1] != "w" && fields[1] != "b") throw std::invalid_argument("Bad turn in FEN.");
    if (fields[1] == "b") {
        turn = BLACK;
        key ^= KEYS.black_to_move;
    }
    if (attackers(king(other(turn)), turn, occupied()))
        throw std::invalid_argument("The player who just moved is in check.");

    // Part 3 is castling, which this game does not have.
    if (fields.size() > 3 && fields[3] != "-") {
        const int square = parse_square(fields[3]);
        if (square == NO_SQUARE) throw std::invalid_argument("Bad en passant square in FEN.");
        const int back = turn == WHITE ? 8 : -8;
        const bool jumped = rank_of(square) == (turn == WHITE ? 5 : 2) &&
                            of(other(turn), PAWN) & only(square - back) &&
                            !(occupied() & (only(square) | only(square + back)));
        if (jumped) allow_en_passant(square);
    }
    if (fields.size() > 4) halfmoves = parse_count(fields[4], 0);
    if (fields.size() > 5) fullmoves = parse_count(fields[5], 0);
}

std::string Board::position() const {
    std::string text;
    for (int rank = 7; rank >= 0; --rank) {
        int empty = 0;
        for (int file = 0; file < 8; ++file) {
            const int square = rank * 8 + file;
            if (at[square] == NO_PIECE) {
                ++empty;
                continue;
            }
            if (empty) text += static_cast<char>('0' + empty);
            empty = 0;
            const char letter = PIECE_LETTERS[at[square]];
            text += static_cast<char>(colors[WHITE] & only(square) ? letter - 'a' + 'A' : letter);
        }
        if (empty) text += static_cast<char>('0' + empty);
        if (rank) text += '/';
    }
    text += turn == WHITE ? " w - " : " b - ";
    return text + (en_passant == NO_SQUARE ? "-" : square_name(en_passant));
}

std::string Board::fen() const {
    return position() + ' ' + std::to_string(halfmoves) + ' ' + std::to_string(fullmoves);
}

bool Board::cannot_mate(Color color) const {
    constexpr Squares DARK = 0xaa55aa55aa55aa55;
    const Squares own = colors[color], enemy = colors[other(color)];
    if (own & (pieces[PAWN] | pieces[ROOK] | pieces[QUEEN])) return false;
    if (own & pieces[KNIGHT])  // A lone knight can only mate if an enemy piece is in the king's way.
        return count(own) <= 2 && !(enemy & ~pieces[KING] & ~pieces[QUEEN]);
    if (own & pieces[BISHOP]) {
        const bool one_shade = !(pieces[BISHOP] & DARK) || !(pieces[BISHOP] & ~DARK);
        return one_shade && !pieces[PAWN] && !pieces[KNIGHT];
    }
    return true;
}

Piece Board::move(int from, int to, Piece promotion) {
    const Color us = turn;
    const Piece piece = at[from];
    Piece captured = at[to];
    const int en_passant_before = en_passant;

    if (captured != NO_PIECE) remove(to);
    if (piece == PAWN && to == en_passant_before) {
        captured = PAWN;
        remove(us == WHITE ? to - 8 : to + 8);
    }
    remove(from);
    put(to, promotion == NO_PIECE ? piece : promotion, us);
    halfmoves = piece == PAWN || captured != NO_PIECE ? 0 : halfmoves + 1;
    pass_turn();
    if (piece == PAWN && (to - from == 16 || from - to == 16)) allow_en_passant((from + to) / 2);
    return captured;
}

void Board::place(int square, Piece piece) {
    if (at[square] != NO_PIECE) remove(square);
    put(square, piece, turn);
    pass_turn();
}

void Board::put(int square, Piece piece, Color color) {
    at[square] = piece;
    pieces[piece] |= only(square);
    colors[color] |= only(square);
    key ^= KEYS.piece[color][piece][square];
}

void Board::remove(int square) {
    const Color color = colors[WHITE] & only(square) ? WHITE : BLACK;
    key ^= KEYS.piece[color][at[square]][square];
    pieces[at[square]] ^= only(square);
    colors[color] ^= only(square);
    at[square] = NO_PIECE;
}

void Board::pass_turn() {
    if (en_passant != NO_SQUARE) key ^= KEYS.en_passant[file_of(en_passant)];
    en_passant = NO_SQUARE;
    if (turn == BLACK) ++fullmoves;
    turn = other(turn);
    key ^= KEYS.black_to_move;
}

void Board::allow_en_passant(int square) {
    for_each(TABLES.pawn[other(turn)][square] & of(turn, PAWN), [&](int from) {
        if (en_passant == NO_SQUARE && en_passant_is_safe(from, square)) {
            en_passant = static_cast<std::uint8_t>(square);
            key ^= KEYS.en_passant[file_of(square)];
        }
    });
}

bool Board::en_passant_is_safe(int from, int to) const {
    const Squares captured = only(turn == WHITE ? to - 8 : to + 8);
    const Squares after = (occupied() ^ only(from) ^ captured) | only(to);
    return !(attackers(king(turn), other(turn), after) & ~captured);
}

}  // namespace chess
