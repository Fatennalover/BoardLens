package app.boardlens.companion;

import org.junit.Test;
import static org.junit.Assert.assertEquals;

public class MaiaVariationTest {
  @Test public void samplesPlausibleMovesAndTrimsTheRareTail() {
    float[] ranking = {log(.55), log(.25), log(.16), log(.04)};
    assertEquals(0, MaiaLocal.sampleIndex(ranking, .2));
    assertEquals(1, MaiaLocal.sampleIndex(ranking, .9));
    assertEquals(1, MaiaLocal.sampleIndex(ranking, .999));
  }

  @Test public void keepsTheDominantChoiceWhenTheModelIsConfident() {
    float[] ranking = {log(.99), log(.009), log(.001)};
    assertEquals(0, MaiaLocal.sampleIndex(ranking, .999));
    assertEquals(0, MaiaLocal.sampleIndex(new float[]{0}, .999));
  }

  private static float log(double probability) {
    return (float) Math.log(probability);
  }
}
