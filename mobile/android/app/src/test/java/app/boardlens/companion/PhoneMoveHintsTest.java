package app.boardlens.companion;

import android.app.Application;
import java.util.Arrays;
import java.util.List;
import java.util.stream.Collectors;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;

import static org.junit.Assert.*;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, application = Application.class)
public final class PhoneMoveHintsTest {
  @Test public void drawsTheFullLegalLineAndKeepsOtherSuggestions() {
    var settings = new PhoneSettings(RuntimeEnvironment.getApplication(), "hint-test");
    settings.p.edit().putBoolean("onlyMine", true).putInt("moves", 2)
        .putInt("prediction_plies", 4).commit();
    var board = new ChessPosition(ChessPosition.START_FEN);
    var lead = new PhoneEngine.Line("e2e4", null, null, 0,
        List.of("e2e4", "e7e5", "g1f3", "b8c6", "f1b5"));
    var alternative = new PhoneEngine.Line("d2d4", null, null, 0, List.of("d2d4", "d7d5"));
    var result = new PhoneEngine.Result(board.fen(), "Fixture", List.of(lead, alternative));

    var arrows = PhoneMoveHints.arrows(board, result, settings, true);
    assertEquals(List.of("e2e4", "e7e5", "g1f3", "b8c6", "d2d4"),
        arrows.stream().map(PhoneMoveHints.Arrow::move).collect(Collectors.toList()));
    assertEquals(Arrays.asList(1, 2, 3, 4, 0),
        arrows.stream().map(PhoneMoveHints.Arrow::ply).collect(Collectors.toList()));
    assertEquals(4, arrows.subList(0, 4).stream().map(PhoneMoveHints.Arrow::cssColor).distinct().count());
    assertTrue(PhoneMoveHints.arrows(board, result, settings, false).isEmpty());
    assertTrue(PhoneMoveHints.arrows(board.play("e2e4"), result, settings, true).isEmpty());

    settings.p.edit().putInt("prediction_plies", 2).commit();
    assertEquals(3, PhoneMoveHints.arrows(board, result, settings, true).size());
    settings.p.edit().putBoolean("predict", false).commit();
    assertEquals(2, PhoneMoveHints.arrows(board, result, settings, true).size());
  }
}
