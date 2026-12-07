package app.boardlens.companion;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Random;

/** Occasional alternatives from the engine's ranking or a short tactical check. */
final class HumanVariation {
  static final int CANDIDATES = 5;
  private static final int MATE = 100_000;

  private record Candidate(PhoneEngine.Line line, int score) {}

  static PhoneEngine.Line choose(ChessPosition board, List<PhoneEngine.Line> lines, String engine,
                                 int rating, boolean policy) {
    long seed = (board.fen() + "|" + engine + "|" + rating).hashCode();
    return choose(board, lines, policy, new Random(seed * 0x9E3779B97F4A7C15L));
  }

  static PhoneEngine.Line choose(ChessPosition board, List<PhoneEngine.Line> lines, boolean policy,
                                 Random random) {
    PhoneEngine.Line preferred = lines.get(0);
    if (random.nextDouble() >= .20) return preferred;

    List<String> legal = board.legal();
    if (legal.size() < 2) return preferred;
    List<PhoneEngine.Line> alternatives = lines.subList(1, Math.min(CANDIDATES, lines.size()));
    List<PhoneEngine.Line> choices = new ArrayList<>();
    List<Double> weights = new ArrayList<>();
    choices.add(preferred);
    weights.add(.5);
    if (policy && !alternatives.isEmpty()) {
      double weight = 1.;
      for (var line : alternatives) {
        choices.add(line);
        weights.add(weight);
        weight *= .5;
      }
      return sample(choices, weights, random);
    }
    if (preferred.mate() != null) return preferred;
    int direction = board.white ? 1 : -1;
    int reference;
    List<Candidate> scored = new ArrayList<>();
    if (preferred.cp() != null && alternatives.stream().anyMatch(line -> line.cp() != null || line.mate() != null)) {
      reference = preferred.cp() * direction;
      for (var line : alternatives) {
        if (line.cp() != null && line.mate() == null) scored.add(new Candidate(line, line.cp() * direction));
      }
    } else {
      reference = tacticalValue(board, preferred.move());
      if (Math.abs(reference) == MATE) return preferred;
      for (String move : legal) {
        if (move.equals(preferred.move())) continue;
        var line = new PhoneEngine.Line(move, null, null, 0, List.of(move));
        scored.add(new Candidate(line, tacticalValue(board, move)));
      }
      scored.sort(Comparator.comparingInt(candidate -> Math.abs(reference - candidate.score())));
    }
    boolean tactical = board.inCheck(board.white) || legal.stream().anyMatch(move -> capture(board, move) > 0);
    for (var candidate : scored) {
      double weight = weight(reference - candidate.score(), tactical);
      if (weight == 0) continue;
      choices.add(candidate.line());
      weights.add(weight);
      if (choices.size() == CANDIDATES) break;
    }
    return sample(choices, weights, random);
  }

  private static PhoneEngine.Line sample(List<PhoneEngine.Line> choices, List<Double> weights, Random random) {
    double target = random.nextDouble() * weights.stream().mapToDouble(Double::doubleValue).sum();
    for (int i = 0; i < choices.size() - 1; i++) {
      target -= weights.get(i);
      if (target < 0) return choices.get(i);
    }
    return choices.get(choices.size() - 1);
  }

  private static double weight(int loss, boolean tactical) {
    if (loss < -35 || loss > 320) return 0;
    if (loss <= 35) return 1.;
    if (loss <= 90) return .45;
    if (tactical) return loss <= 190 ? .12 : .045;
    return 0;
  }

  private static int tacticalValue(ChessPosition board, String move) {
    ChessPosition after = board.play(move);
    List<String> replies = after.legal();
    if (replies.isEmpty() && after.inCheck(after.white)) return MATE;
    int loss = 0;
    for (String reply : replies) {
      loss = Math.max(loss, gain(after, reply));
      ChessPosition next = after.play(reply);
      if (next.inCheck(next.white) && next.legal().isEmpty()) return -MATE;
    }
    int from = ChessPosition.square(move.substring(0, 2)), to = ChessPosition.square(move.substring(2, 4));
    char piece = Character.toLowerCase(board.b[from]);
    int positional = switch (piece) {
      case 'p', 'n', 'b' -> 5 * (center(to) - center(from));
      case 'k' -> Math.abs(to - from) == 2 ? 20 : 0;
      default -> 0;
    };
    return gain(board, move) - loss + positional;
  }

  private static int center(int square) {
    int file = square % 8, rank = square / 8;
    return Math.min(file, 7 - file) + Math.min(rank, 7 - rank);
  }

  private static int gain(ChessPosition board, String move) {
    return capture(board, move) + (move.length() > 4 ? value(move.charAt(4)) - 100 : 0);
  }

  private static int capture(ChessPosition board, String move) {
    int to = ChessPosition.square(move.substring(2, 4));
    char piece = board.b[ChessPosition.square(move.substring(0, 2))];
    if (to == board.ep && Character.toLowerCase(piece) == 'p' && board.b[to] == '.') return 100;
    return value(board.b[to]);
  }

  private static int value(char piece) {
    return switch (Character.toLowerCase(piece)) {
      case 'p' -> 100;
      case 'n' -> 320;
      case 'b' -> 330;
      case 'r' -> 500;
      case 'q' -> 900;
      default -> 0;
    };
  }
}
