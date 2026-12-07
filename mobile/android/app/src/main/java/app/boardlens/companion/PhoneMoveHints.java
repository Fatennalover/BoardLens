package app.boardlens.companion;

import android.graphics.Color;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** Converts a legal engine continuation into the hints used by both mobile overlays. */
final class PhoneMoveHints {
  record Arrow(String move, int color, int ply) {
    String cssColor() {
      return String.format(Locale.ROOT, "#%06x", color & 0xffffff);
    }
  }

  static List<String> variation(ChessPosition board, PhoneEngine.Line line, int plies) {
    List<String> moves = new ArrayList<>();
    LocalEngines.extend(board, line, moves, plies);
    return moves;
  }

  static List<Arrow> arrows(ChessPosition board, PhoneEngine.Result result,
                            PhoneSettings settings, boolean whiteBottom) {
    if (result == null || !board.fen().equals(result.fen())
        || settings.onlyMine() && board.white != whiteBottom) return List.of();
    List<Arrow> arrows = new ArrayList<>();
    int rank = 0;
    for (PhoneEngine.Line line : result.lines()) {
      if (!board.legal().contains(line.move())) continue;
      if (rank >= settings.moves()) break;
      int color = Color.parseColor(settings.arrowColor(rank));
      List<String> path = rank == 0 && settings.predict()
          ? variation(board, line, settings.predictionPlies()) : List.of(line.move());
      float[] hue = new float[3];
      Color.colorToHSV(color, hue);
      for (int ply = 0; ply < path.size(); ply++) {
        int shade = ply == 0 ? color
            : Color.HSVToColor(new float[]{(hue[0] + ply * 137.5f) % 360, .55f, 1f});
        arrows.add(new Arrow(path.get(ply), shade, path.size() > 1 ? ply + 1 : 0));
      }
      rank++;
    }
    return arrows;
  }
}
