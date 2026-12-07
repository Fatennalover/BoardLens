"""Choose occasional alternatives while keeping the engine's preferred move most often."""
import hashlib
import random

import chess


CANDIDATES = 5
_VALUES = {chess.PAWN: 100, chess.KNIGHT: 320, chess.BISHOP: 330,
           chess.ROOK: 500, chess.QUEEN: 900}
_MATE = 100_000


def _gain(board, move):
    capture = 100 if board.is_en_passant(move) else _VALUES.get(board.piece_type_at(move.to_square), 0)
    promotion = _VALUES[move.promotion] - 100 if move.promotion else 0
    return capture + promotion


def _center(square):
    file, rank = chess.square_file(square), chess.square_rank(square)
    return min(file, 7 - file) + min(rank, 7 - rank)


def _tactical_value(board, move):
    """Screen alternatives from engines that only return one move."""
    piece = board.piece_type_at(move.from_square)
    positional = 0
    if piece in (chess.PAWN, chess.KNIGHT, chess.BISHOP):
        positional = 5 * (_center(move.to_square) - _center(move.from_square))
    elif board.is_castling(move):
        positional = 20
    gain = _gain(board, move) + positional
    after = board.copy(stack=False)
    after.push(move)
    if after.is_checkmate():
        return _MATE
    loss = 0
    for reply in after.legal_moves:
        loss = max(loss, _gain(after, reply))
        if after.gives_check(reply):
            after.push(reply)
            mate = after.is_checkmate()
            after.pop()
            if mate:
                return -_MATE
    return gain - loss


def _weight(loss, tactical):
    if -35 <= loss <= 35:
        return 1.
    if 35 < loss <= 90:
        return .45
    if tactical and 90 < loss <= 190:
        return .12
    if tactical and 190 < loss <= 320:
        return .045
    return 0.


def choose(board, lines, engine_id, rating, *, policy=False, rng=None):
    """Return an existing engine line or a tactically screened legal move."""
    preferred = lines[0]
    if rng is None:
        seed = hashlib.sha256(f"{board.fen()}|{engine_id}|{rating}".encode()).digest()
        rng = random.Random(seed)
    if rng.random() >= .20:
        return preferred

    legal = list(board.legal_moves)
    if len(legal) < 2:
        return preferred
    tactical = board.is_check() or any(board.is_capture(move) for move in legal)
    candidates = lines[1:CANDIDATES]
    if policy and candidates:
        return rng.choices([preferred, *candidates], weights=[.5, 1., .5, .25, .125][:len(candidates) + 1])[0]

    base = preferred.get("score")
    if base is not None and base.is_mate():
        return preferred
    if base is not None and any("score" in line for line in candidates):
        value = base.pov(board.turn).score()
        scored = [(line, line["score"].pov(board.turn).score())
                  for line in candidates if "score" in line and not line["score"].is_mate()]
    else:
        root = preferred["pv"][0]
        value = _tactical_value(board, root)
        if abs(value) == _MATE:
            return preferred
        scored = [({"pv": [move]}, _tactical_value(board, move)) for move in legal if move != root]
        scored.sort(key=lambda candidate: abs(value - candidate[1]))

    choices = [preferred]
    weights = [.5]
    for line, score in scored:
        weight = _weight(value - score, tactical)
        if weight:
            choices.append(line)
            weights.append(weight)
            if len(choices) == CANDIDATES:
                break
    return rng.choices(choices, weights=weights)[0]
