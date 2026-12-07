package app.boardlens.companion;

import java.util.HashSet;
import java.util.List;
import java.util.Random;
import java.util.Set;
import org.junit.Test;

import static org.junit.Assert.*;

public class HumanVariationTest {
  private static PhoneEngine.Line line(String move, Integer score, Integer mate) {
    return new PhoneEngine.Line(move, score, mate, 0, List.of(move));
  }

  @Test public void scoredMovesUseTheSideToMoveAndExcludeForcedMateLosses() {
    ChessPosition board = new ChessPosition(ChessPosition.START_FEN).play("e2e4");
    var preferred = line("e7e5", 0, null);
    var alternate = line("c7c5", 25, null);
    var inaccurate = line("d7d6", 75, null);
    var mate = line("g7g5", null, 2);
    var choices = List.of(preferred, alternate, inaccurate, mate);
    Set<PhoneEngine.Line> selected = new HashSet<>();
    Random random = new Random(42);
    for (int trial = 0; trial < 100; trial++) {
      selected.add(HumanVariation.choose(board, choices, false, random));
    }
    assertEquals(Set.of(preferred, alternate, inaccurate), selected);
  }

  @Test public void aSingleMoveBotGetsLegalAlternativesWithNoMateInOne() {
    ChessPosition board = new ChessPosition(ChessPosition.START_FEN);
    for (String move : List.of("e2e4", "e7e5", "f1c4", "b8c6", "d1h5")) board = board.play(move);
    var preferred = line("g7g6", null, null);
    Set<String> selected = new HashSet<>();
    Random random = new Random(42);
    for (int trial = 0; trial < 100; trial++) {
      selected.add(HumanVariation.choose(board, List.of(preferred), false, random).move());
    }
    assertTrue(selected.size() > 1);
    for (String move : selected) {
      assertTrue(board.legal().contains(move));
      ChessPosition next = board.play(move);
      for (String reply : next.legal()) {
        ChessPosition after = next.play(reply);
        assertFalse(after.inCheck(after.white) && after.legal().isEmpty());
      }
    }
  }
}
