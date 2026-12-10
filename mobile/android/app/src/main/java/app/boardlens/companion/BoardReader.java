package app.boardlens.companion;

import ai.onnxruntime.*;
import android.content.Context;
import android.graphics.*;
import java.nio.FloatBuffer;
import java.util.*;

/** Local pixels only. No images leave the phone. Recognizes tested artwork locally; ambiguous or occluded positions are rejected. */
final class BoardReader implements AutoCloseable {
  record Read(Rect rect, String placement, boolean whiteBottom, float confidence, BoardGeometry geometry) {
    Read(Rect r,String p,boolean b,float c){this(r,p,b,c,BoardGeometry.rectangle(r.left,r.top,r.right,r.bottom));}
  }

  private record Tiles(char[] symbols, float[] confidence, float minimum, float mean) {
    boolean reliable() {
      return minimum >= .70f && mean >= .90f && plausible(symbols);
    }

    boolean agreesWith(Tiles original) {
      for (int i = 0; i < symbols.length; i++) {
        if (original.confidence[i] >= .90f && symbols[i] != original.symbols[i]) return false;
      }
      return true;
    }
  }

  String diagnostic = "";
  private final OrtEnvironment env = OrtEnvironment.getEnvironment();
  private final OrtSession session;
  private final ContextPieces context;
  private final RankLabels rankLabels;
  private BoardGeometry tracked;
  private boolean contextualTrack;

  BoardReader(Context c) throws Exception {
    try (var in = c.getAssets().open("models/chess-tiles-v2.onnx");
        var options = new OrtSession.SessionOptions()) {
      options.setIntraOpNumThreads(1);
      session = env.createSession(Streams.read(in, 2000000), options);
    }
    rankLabels=new RankLabels(c);context=new ContextPieces(c);
  }

  Read track(Bitmap image,Rect previous,String orientation)throws Exception{
    if(previous==null)return null;
    // Do not run the full context model on each animation of a known 2D board.
    // Discovery verifies the 2D geometry once. A changed tracked frame still
    // needs the full tile read and legal-position confirmation in ScreenService.
    if(tracked!=null)return contextualTrack?context.classify(image,tracked,orientation):classifyFlat(image,previous,orientation);
    return classify(image,previous,orientation);
  }
  void resetTracking(){tracked=null;contextualTrack=false;}

  private static boolean fresh(Set<String> tried,Rect r){return tried.add(r.left+":"+r.top+":"+r.right+":"+r.bottom);}
  Read read(Bitmap image, Rect previous, String orientation) throws Exception {
    Set<String> tried=new HashSet<>();
    List<Rect> contextual=new ArrayList<>();
    if(previous!=null){fresh(tried,previous);Read known=track(image,previous,orientation);if(known!=null)return known;}
    if(image.getWidth()==image.getHeight()){
      Rect whole=new Rect(0,0,image.getWidth(),image.getHeight());
      if(fresh(tried,whole)){Read read=classify2D(image,whole,orientation);if(read!=null)return read;contextual.add(whole);}
    }
    // Exhaust the inexpensive 2D candidates before running a full 64-square
    // context inference on false grids. Keep every context fallback available.
    for(Rect r:GradientBoards.detectFast(image))if(fresh(tried,r)){Read read=classify2D(image,r,orientation);if(read!=null)return read;contextual.add(r);}
    for(Rect r:GradientBoards.detect(image))if(fresh(tried,r)){Read read=classify2D(image,r,orientation);if(read!=null)return read;contextual.add(r);}
    for(Rect r:detect(image))if(fresh(tried,r)){Read read=classify2D(image,r,orientation);if(read!=null)return read;contextual.add(r);}
    for(Rect candidate:contextual){Rect r=squareBounds(candidate,image.getWidth(),image.getHeight());if(r==null)continue;BoardGeometry g=BoardGeometry.rectangle(r.left,r.top,r.right,r.bottom);Read read=context.classify(image,g,orientation);if(read!=null){tracked=g;contextualTrack=true;diagnostic="";return read;}}
    for(Rect r:detectRectangular(image))if(fresh(tried,r)){BoardGeometry g=BoardGeometry.rectangle(r.left,r.top,r.right,r.bottom);Read read=context.classify(image,g,orientation);if(read!=null){tracked=g;contextualTrack=true;return read;}}
    for(Rect r:GradientBoards.detectProjected(image))if(fresh(tried,r)){BoardGeometry g=BoardGeometry.rectangle(r.left,r.top,r.right,r.bottom);Read read=context.classify(image,g,orientation);if(read!=null){tracked=g;contextualTrack=true;return read;}}
    for(BoardGeometry g:ProjectedBoards.detect(image)){Read read=context.classify(image,g,orientation);if(read!=null){tracked=g;contextualTrack=true;return read;}}
    tracked=null;return null;
  }

  static Rect squareBounds(Rect candidate,int width,int height){
    int side=Math.round((candidate.width()+candidate.height())/2f);
    int tolerance=Math.max(2,Math.round(side*.003f));
    if(side<160||Math.abs(candidate.width()-candidate.height())>tolerance||candidate.left < -tolerance||candidate.top < -tolerance||candidate.right>width+tolerance||candidate.bottom>height+tolerance)return null;
    side=Math.min(side,Math.min(width,height));
    int x=Math.max(0,Math.min(width-side,Math.round((candidate.left+candidate.right-side)/2f)));
    int y=Math.max(0,Math.min(height-side,Math.round((candidate.top+candidate.bottom-side)/2f)));
    return new Rect(x,y,x+side,y+side);
  }

  Read classify(Bitmap image, Rect candidate, String orientation)throws Exception{
    Rect r=squareBounds(candidate,image.getWidth(),image.getHeight());if(r==null)return null;
    BoardGeometry geometry=BoardGeometry.rectangle(r.left,r.top,r.right,r.bottom);
    Read flat=classify2D(image,r,orientation);if(flat!=null)return flat;
    Read read=context.classify(image,geometry,orientation);if(read!=null){tracked=geometry;contextualTrack=true;diagnostic="";}return read;
  }
  private Read classify2D(Bitmap image,Rect candidate,String orientation)throws Exception{
    Rect r=squareBounds(candidate,image.getWidth(),image.getHeight());if(r==null)return null;
    BoardGeometry geometry=BoardGeometry.rectangle(r.left,r.top,r.right,r.bottom);Read flat=classifyFlat(image,r,orientation);
    if(flat!=null&&context.verifyFlat(image,geometry,flat)){tracked=geometry;contextualTrack=false;diagnostic="";return flat;}return null;
  }

  private Read classifyFlat(Bitmap image, Rect r,String orientation)throws Exception{
    Bitmap crop = Bitmap.createBitmap(image, r.left, r.top, r.width(), r.height()),
        small = Bitmap.createScaledBitmap(crop, 256, 256, true);
    int[] pixels = new int[65536];
    small.getPixels(pixels, 0, 256, 0, 0, 256, 256);
    double gridScore = checker(pixels, 256, 256, 0, 0, 256);
    if (small != crop) small.recycle();
    if (crop != image) crop.recycle();
    if (gridScore < .90) {
      diagnostic = "grid=" + gridScore;
      return null;
    }
    Tiles tiles = classifyTiles(pixels, false);
    if (!tiles.reliable() && tiles.mean >= .85f && hasBlueSquares(pixels)) {
      // The blue channel reduces the texture's contrast while keeping the gray pieces visible.
      Tiles retry = classifyTiles(pixels, true);
      if (retry.reliable() && retry.agreesWith(tiles)) tiles = retry;
    }
    if (!tiles.reliable()) {
      diagnostic = "min=" + tiles.minimum + ", mean=" + tiles.mean + ", symbols=" + new String(tiles.symbols);
      return null;
    }
    char[] chars = tiles.symbols;
    int wp = 0, bp = 0;
    float wy = 0, by = 0;
    for (int i = 0; i < 64; i++) {
      char c = chars[i];
      if (c == 'P') {
        wp++;
        wy += i / 8;
      }
      if (c == 'p') {
        bp++;
        by += i / 8;
      }
    }
    boolean bottom = true;
    if (orientation.equals("White at bottom")) bottom = true;
    else if (orientation.equals("Black at bottom")) bottom = false;
    else if (wp > 0 && bp > 0) bottom = wy / wp > by / bp;
    else {
      int w = 0, b = 0;
      for (int i = 0; i < 64; i++) {
        if (chars[i] == 'K') w = i / 8;
        if (chars[i] == 'k') b = i / 8;
      }
      bottom = w > b;
    }
    Boolean labeled=orientation.equals("Auto")?rankLabels.read(image,r):null;
    if(labeled!=null)bottom=labeled;
    StringBuilder placement = new StringBuilder();
    for (int row = 0; row < 8; row++) {
      int empty = 0;
      for (int col = 0; col < 8; col++) {
        char c = chars[bottom ? row * 8 + col : 63 - row * 8 - col];
        if (c == '.') empty++;
        else {
          if (empty > 0) {
            placement.append(empty);
            empty = 0;
          }
          placement.append(c);
        }
      }
      if (empty > 0) placement.append(empty);
      if (row < 7) placement.append('/');
    }
    diagnostic = "";
    return new Read(new Rect(r), placement.toString(), bottom, tiles.mean);
  }

  private Tiles classifyTiles(int[] pixels, boolean blueChannel) throws OrtException {
    float[] input = new float[64 * 1024];
    for (int y = 0; y < 256; y++) {
      for (int x = 0; x < 256; x++) {
        int pixel = pixels[y * 256 + x];
        float level = blueChannel ? Color.blue(pixel)
            : Color.red(pixel) * .299f + Color.green(pixel) * .587f + Color.blue(pixel) * .114f;
        int tile = (7 - y / 32) * 8 + x / 32;
        input[tile * 1024 + y % 32 * 32 + x % 32] = level / 255f;
      }
    }
    char[] symbols = new char[64];
    float[] confidence = new float[64];
    float sum = 0, minimum = 1;
    String labels = ".KQRBNPkqrbnp";
    try (OnnxTensor tensor = OnnxTensor.createTensor(env, FloatBuffer.wrap(input), new long[] {64, 1024});
        OrtSession.Result output = session.run(Collections.singletonMap("tiles", tensor))) {
      float[][] probabilities = (float[][]) output.get(0).getValue();
      for (int i = 0; i < 64; i++) {
        float[] tile = probabilities[i];
        int best = 0;
        for (int j = 1; j < labels.length(); j++) if (tile[j] > tile[best]) best = j;
        int square = (7 - i / 8) * 8 + i % 8;
        symbols[square] = labels.charAt(best);
        confidence[square] = tile[best];
        sum += tile[best];
        minimum = Math.min(minimum, tile[best]);
      }
    }
    return new Tiles(symbols, confidence, minimum, sum / 64);
  }

  private static boolean hasBlueSquares(int[] pixels) {
    int blueCorners = 0;
    int[] offsets = {4, 27};
    for (int row = 0; row < 8; row++) {
      for (int col = 0; col < 8; col++) {
        for (int y : offsets) {
          for (int x : offsets) {
            int pixel = pixels[(row * 32 + y) * 256 + col * 32 + x];
            if (Color.blue(pixel) - Color.red(pixel) >= 30) blueCorners++;
          }
        }
      }
    }
    return blueCorners > 128;
  }

  static boolean plausible(char[] shown){
    int white=0,black=0,wp=0,bp=0,wk=-1,bk=-1;
    for(int i=0;i<64;i++){char ch=shown[i];if(ch=='.')continue;if(Character.isUpperCase(ch))white++;else black++;if(ch=='P')wp++;if(ch=='p')bp++;if((ch=='P'||ch=='p')&&(i<8||i>=56))return false;if(ch=='K'){if(wk>=0)return false;wk=i;}if(ch=='k'){if(bk>=0)return false;bk=i;}}
    return white<=16&&black<=16&&wp<=8&&bp<=8&&wk>=0&&bk>=0&&(Math.abs(wk/8-bk/8)>1||Math.abs(wk%8-bk%8)>1);
  }

  private static int distance(int a, int b) {
    int r = Color.red(a) - Color.red(b),
        g = Color.green(a) - Color.green(b),
        bl = Color.blue(a) - Color.blue(b);
    return r * r + g * g + bl * bl;
  }

  static double checker(int[] pixels, int w, int h, int x, int y, int size) {
    if (size < 160 || x < 0 || y < 0 || x + size > w || y + size > h) return 0;
    int[][] samples = new int[2][32];
    int[] count = {0, 0};
    int[] all = new int[64];
    for (int row = 0; row < 8; row++)
      for (int col = 0; col < 8; col++) {
        int[] colors = new int[4];
        int n = 0;
        for (float yy : new float[] {.13f, .87f})
          for (float xx : new float[] {.13f, .87f}) {
            int py = y + (int) ((row + yy) * size / 8),
                px = x + (int) ((col + xx) * size / 8),
                red = 0,
                green = 0,
                blue = 0;
            for (int dy = -1; dy <= 1; dy++)
              for (int dx = -1; dx <= 1; dx++) {
                int c = pixels[(py + dy) * w + px + dx];
                red += Color.red(c);
                green += Color.green(c);
                blue += Color.blue(c);
              }
            colors[n++] = Color.rgb(red / 9, green / 9, blue / 9);
          }
        ;
        int[] rr = new int[4], gg = new int[4], bb = new int[4];
        for (int i = 0; i < 4; i++) {
          rr[i] = Color.red(colors[i]);
          gg[i] = Color.green(colors[i]);
          bb[i] = Color.blue(colors[i]);
        }
        Arrays.sort(rr);
        Arrays.sort(gg);
        Arrays.sort(bb);
        int color = Color.rgb((rr[1] + rr[2]) / 2, (gg[1] + gg[2]) / 2, (bb[1] + bb[2]) / 2);
        all[row * 8 + col] = color;
        int p = (row + col) % 2;
        samples[p][count[p]++] = color;
      }
    int[] center = new int[2];
    for (int p = 0; p < 2; p++) {
      int[] rr = new int[32], gg = new int[32], bb = new int[32];
      for (int i = 0; i < 32; i++) {
        rr[i] = Color.red(samples[p][i]);
        gg[i] = Color.green(samples[p][i]);
        bb[i] = Color.blue(samples[p][i]);
      }
      Arrays.sort(rr);
      Arrays.sort(gg);
      Arrays.sort(bb);
      center[p] = Color.rgb(rr[16], gg[16], bb[16]);
    }
    int contrast = distance(center[0], center[1]);
    if (contrast < 64) return 0;
    double limit = Math.max(400, contrast * .1024);
    int good=0;int[] rows=new int[8],cols=new int[8];
    for(int row=0;row<8;row++)for(int col=0;col<8;col++){
      int at=all[row*8+col],expected=center[(row+col)%2],other=center[1-(row+col)%2];
      if(distance(at,expected)<limit&&distance(at,expected)<distance(at,other)){good++;rows[row]++;cols[col]++;}
    }
    if(rows[0]<6||rows[7]<6||cols[0]<6||cols[7]<6)return 0;
    return good/64.;
  }

  static List<Rect> detect(Bitmap image) {return detect(image,false);}
  static List<Rect> detectRectangular(Bitmap image){return detect(image,true);}
  private static List<Rect> detect(Bitmap image,boolean rectangular) {
    float scale = Math.min(1f, 1200f / Math.max(image.getWidth(), image.getHeight()));
    Bitmap small =
        Bitmap.createScaledBitmap(
            image,
            Math.round(image.getWidth() * scale),
            Math.round(image.getHeight() * scale),
            false);
    int w = small.getWidth(), h = small.getHeight();
    int[] pix = new int[w * h];
    small.getPixels(pix, 0, w, 0, 0, w, h);
    if (small != image) small.recycle();
    Map<Integer, Integer> counts = new HashMap<>();
    for (int y = 0; y < h; y += 3)
      for (int x = 0; x < w; x += 3) {
        int c = pix[y * w + x],
            bin = (Color.red(c) / 20) * 169 + (Color.green(c) / 20) * 13 + Color.blue(c) / 20;
        counts.merge(bin, 1, Integer::sum);
      }
    List<Integer> colors = new ArrayList<>(counts.keySet());
    colors.sort((a, b) -> Integer.compare(counts.get(b), counts.get(a)));
    Map<String, int[]> votes = new HashMap<>();
    byte[] mask = new byte[w * h];
    int[] queue = new int[w * h];
    for (int index = 0; index < Math.min(16, colors.size()); index++) {
      int bin = colors.get(index),
          r = bin / 169 * 20 + 10,
          g = bin / 13 % 13 * 20 + 10,
          b = bin % 13 * 20 + 10;
      for (int i = 0; i < pix.length; i++) {
        int c = pix[i];
        mask[i] =
            (byte)
                (Math.abs(Color.red(c) - r) <= 24
                        && Math.abs(Color.green(c) - g) <= 24
                        && Math.abs(Color.blue(c) - b) <= 24
                    ? 1
                    : 0);
      }
      for (int start = 0; start < pix.length; start++) {
        if (mask[start] != 1) continue;
        int head = 0, tail = 1;
        queue[0] = start;
        mask[start] = 0;
        int minX = w, maxX = 0, minY = h, maxY = 0;
        while (head < tail) {
          int at = queue[head++], xx = at % w, yy = at / w;
          minX = Math.min(minX, xx);
          maxX = Math.max(maxX, xx);
          minY = Math.min(minY, yy);
          maxY = Math.max(maxY, yy);
          for (int side = 0; side < 4; side++) {
            int n =
                switch (side) {
                  case 0 -> xx > 0 ? at - 1 : -1;
                  case 1 -> xx < w - 1 ? at + 1 : -1;
                  case 2 -> yy > 0 ? at - w : -1;
                  default -> yy < h - 1 ? at + w : -1;
                };
            if (n >= 0 && mask[n] == 1) {
              mask[n] = 0;
              queue[tail++] = n;
            }
          }
        }
        int tw = maxX - minX + 1, th = maxY - minY + 1, cell = Math.round((tw + th) / 2f);
        if (tw < 20
            || tw > Math.min(w, h) / 5
            || tw / (float) th < (rectangular?.65:.94)
            || tw / (float) th > (rectangular?1.4:1.06)
            || tail < tw * th * .42) continue;
        for (int row = 0; row < 8; row++) {
          int yy = minY - row * (rectangular?th:cell);
          if (yy < 0 || yy + 8 * (rectangular?th:cell) > h) continue;
          for (int col = 0; col < 8; col++) {
            int xx = minX - col * (rectangular?tw:cell);
            if (xx < 0 || xx + 8 * (rectangular?tw:cell) > w) continue;
            String key =
                Math.round(xx / 4f) + ":" + Math.round(yy / 4f) + ":" + Math.round((rectangular?tw:cell)/2f)+":"+Math.round((rectangular?th:cell)/2f);
            int[] v = votes.get(key);
            if (v == null) votes.put(key, new int[] {1,xx,yy,(rectangular?tw:cell)*8,(rectangular?th:cell)*8});
            else v[0]++;
          }
        }
      }
    }
    List<int[]> order = new ArrayList<>(votes.values());
    order.sort((a, b) -> Integer.compare(b[0], a[0]));
    List<Rect> found = new ArrayList<>();
    for (int i = 0; i < Math.min(70, order.size()); i++) {
      int[] v = order.get(i);
      if(rectangular){if(ProjectedBoards.checker(image,BoardGeometry.rectangle(v[1]/scale,v[2]/scale,(v[1]+v[3])/scale,(v[2]+v[4])/scale))<.82)continue;}else if(checker(pix,w,h,v[1],v[2],v[3])<.86)continue;
      Rect r =
          new Rect(
              Math.round(v[1] / scale),
              Math.round(v[2] / scale),
              Math.round((v[1] + v[3]) / scale),
              Math.round((v[2] + v[4]) / scale));
      boolean duplicate = false;
      for (Rect p : found)
        if (Math.abs(p.left - r.left) < r.width() * .1 && Math.abs(p.top - r.top) < r.width() * .1)
          duplicate = true;
      if (!duplicate) found.add(r);
      if (found.size() >= 5) break;
    }
    return found;
  }

  public void close() throws OrtException {
    session.close();context.close();
  }
}
