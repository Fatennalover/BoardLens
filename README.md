<p align="center"><img src="docs/brand/banner.png" alt="BoardLens" width="660"></p>
<p align="center"><strong>Your best move. On every screen.</strong><br>Open-source chess analysis software for desktop and Android.</p>
<p align="center"><a href="#download--start"><strong>Download BoardLens</strong></a> · <a href="#features">Features</a> · <a href="#phone--tablet">Mobile</a> · <a href="docs/ENGINES.md">Engines</a></p>
<p align="center"><img alt="License GPL-3.0" src="https://img.shields.io/badge/license-GPL--3.0-57368d?style=flat-square"> <img alt="Mac and Windows" src="https://img.shields.io/badge/desktop-macOS%20%7C%20Windows-57368d?style=flat-square"> <img alt="Android companion" src="https://img.shields.io/badge/mobile-Android%20companion%20%2B%20phone%20scanner-c4a1f2?style=flat-square"></p>

BoardLens sees a supported chessboard on your computer, follows its moves and brings engine recommendations, explanations and click-through arrows to your screen. Prefer a clean desktop? Put the interface on your phone while your computer keeps scanning and thinking.

No paid AI subscription is required. Normal recognition and engine analysis run locally after setup. You choose the engine, strength, thinking budget and how much guidance appears.

## See it in action

### Read a textured board on desktop

Use **Capture → Open screenshot…** to analyze a complete board image. The blue textured board and gray pieces below are supported by the desktop and Android screen readers.

<img src="desktop/tests/fixtures/chesscom-blue-textured.webp" alt="Blue textured chessboard with gray pieces" width="192">

![BoardLens on macOS after reading the textured board, with a numbered Stockfish continuation](docs/images/desktop-mac.png)

### Game review

Open **Review game** to analyze your recorded moves with Stockfish or another configured engine. Select a move to see the position and evaluation, or select **Play out from here** for an engine continuation. For an imported screenshot, move history starts at the position in the image.

![BoardLens Game review with a clickable move list, evaluation and an arrow showing checkmate](docs/images/desktop-game-review.png)

### Android 1.9.21

<p align="center"><img src="docs/images/android-practice.png" alt="Android Practice board with a side-to-move picker and a Stockfish arrow" width="280"> <img src="docs/images/android-game-review.png" alt="Android Game Review with a selectable engine continuation" width="280"></p>

Open **Practice and review** to play on an editable board or import a screenshot. On **Phone screen**, tap **Open in Practice** to copy your last scan and its recorded moves. Choose **Side to move**, use **Auto suggest** for arrows, and open **Review game** to step through played moves or generate an engine continuation.

<p align="center"><img src="docs/images/android-menu.png" alt="Android board source menu" width="280"> <img src="docs/images/android-browser-reader.png" alt="Android Browser Reader with a detected board and floating menu" width="280"></p>
<p align="center"><img src="docs/images/android-phone-screen.png" alt="Android phone-screen analysis controls" width="220"> <img src="docs/images/android-engine-settings.png" alt="Android engine settings" width="220"> <img src="docs/images/android-companion-setup.png" alt="Android computer companion setup" width="220"></p>

Screens captured from the Android app in an emulator.

**Phone analysis** uses the companion’s visual style and appears in its menu. It reads a supported visible board in another Android app, analyzes locally with Stockfish 19, Maia 2, all three Maia 3 sizes, LC0, or the twelve original Tiny bots, and draws passive arrows that let taps reach the board. It has its own Start, Stop, Scan now, engine limits, candidates, orientation and saved settings. Local analysis needs Android 10+ and an arm64 CPU; its verified 99 MB Stockfish data file downloads only when requested.

**Computer companion** keeps the existing Wi-Fi desktop dashboard as a separate section. Phone screen analysis needs no computer or pairing. Maia models are optional, checksum-verified downloads; the twelve original C# Tiny bots are built into the complete APK. Phone settings never change the desktop engine or game. Models → Test installed engines checks actual execution on your device.

The evaluation provider is independent of the move provider: use Stockfish to score the bar while Maia recommends moves. One-move providers can publish their first move, then predict the opponent's reply and your next move. Non-streaming models must finish their first inference before an early result exists. Predictions are possible continuations, not guaranteed play.

Phone capture is explicit, user-started MediaProjection with an ongoing Stop notification. Display-over-other-apps permission enables touch-through arrows. No Accessibility service, boot receiver, screen recording or autoplay is included. Supported flat piece styles are recognized locally; arbitrary 3D themes are not promised. [Phone mode details →](mobile/android/PHONE-SCREEN.md)


### Move advantage

Open **Move advantage** next to **Moves** on desktop, or tap **Move advantage** in Android Practice, Review, Phone screen, or the built-in browser. In the computer companion, look under **Settings → Move advantage** and check the results in **Analysis**.

Choose a scoring engine and compare up to six moves. Each row shows the move’s estimated result and how much the score changes for the side to move. UCI engines show pawns or mate counts. Maia shows changes in expected score. The comparison has its own engine and move count. Set the count to zero to turn it off.

## Download & start

Open the [latest BoardLens release](https://github.com/Fatennalover/BoardLens/releases/latest) and choose the asset for your device. Browse earlier versions in [Legacy downloads](https://github.com/Fatennalover/BoardLens/releases/tag/legacy-packages-v1).

| Device | Download | Start |
| --- | --- | --- |
| Mac (Apple Silicon) | [BoardLens 2.19.18 ZIP](https://github.com/Fatennalover/BoardLens/releases/latest/download/BoardLens-Mac-AppleSilicon.zip) | Unzip, then open **BoardLens.app**. macOS 14+. |
| Mac (Intel) | [BoardLens 2.19.18 DMG](https://github.com/Fatennalover/BoardLens/releases/latest/download/BoardLens-Mac-Intel.dmg) | Open the disk image and drag **BoardLens** into **Applications**. macOS 14+. |
| Windows 10/11 (64-bit) | [BoardLens 2.19.18 ZIP](https://github.com/Fatennalover/BoardLens/releases/latest/download/BoardLens-Windows-x64.zip) | Extract the entire folder, then open **BoardLens.exe**. Keep Resources beside it. |
| Android | [BoardLens 1.9.21 APK](https://github.com/Fatennalover/BoardLens/releases/latest/download/BoardLens-Companion-Android.apk) | Open **Practice and review** or **Phone screen**. Use **Engine library** to install Stockfish and optional models. |
| iPhone / iPad | Phone browser, or unsigned iOS source ZIP | Open the desktop companion address. Native source needs Xcode and your signing setup. |

The desktop app includes a private Python runtime, recognition models and Stockfish 19. No Terminal or Python installation is required. The first launch prepares its files in your user profile; later launches reuse them. Settings and optional engines remain in the normal BoardLens app-data folder, including when upgrading from the source version. Optional engines download only when selected. The Mac apps are ad-hoc signed, not notarized; Windows is unsigned. [Desktop installation and build details →](docs/DESKTOP-APPS.md)

The source tree includes launchers for macOS, Windows and Linux.
1. Open a complete supported board on your computer.
2. **Board → Read from → Computer screen**; choose a display or all displays.
3. Press **Scan now**, then enable **Auto suggest** to follow moves.
4. Set your engine and limits in **Engine**. Use **Arrows** to control what appears.

## Browser Reader

Open **Browser setup → Download Browser Reader ZIP** in the desktop app, or download `BoardLens-BrowserReader.zip` from the release assets. Extract it. In Chrome or Edge, open the Extensions page, enable **Developer mode**, click **Load unpacked**, and choose the extracted `BrowserReader` folder. In the extension popup, enter the pairing key from BoardLens, connect, and reload the chess tab.

Use **Screen arrows** in BoardLens to show or hide arrows on the connected Chrome or Edge board. The browser evaluation bar and Coach have their own controls.

With **Live screen** and **Auto suggest** on, BoardLens uses the browser board when it can read it and automatically scans the selected display when no readable board is available. Leave **Target lock** off when you want to follow boards across tabs and apps.

## Linux and engine imports

On Linux, extract the source and run `sh "desktop/Start BoardLens.sh"` with Python 3.12 and its venv module installed. The launcher installs the Python dependencies and selects the matching official Linux Stockfish build. Use an X11 session for pixel capture and global keys. The macOS and Windows installers contain native runtimes for their own platforms.

For an engine you already have, select **Engine → Custom UCI** and point to an executable built for your operating system and CPU. The engine library also has an **Import executable** button for Gaia, Rodent and Toby. Keep weights, configs and other engine files with the installation. For LC0 on Linux, install the engine and weights using the [official LC0 instructions](https://lczero.org/play/download/#linux), then select the executable under **Custom UCI**.

In **Engine Library**, select **Final Rodent / Rodent IV** or **Toby**, then click **Download selected**. Rodent builds from verified source on macOS with Apple's Command Line Tools or on Linux with a C++ compiler. Windows uses an imported Rodent executable. Toby runs in Fast mode with Maia‑3 79M and Stockfish on macOS. The Windows and Linux x64 installers use Toby's verified light packages. Toby accepts a time budget and target rating. It provides its first prediction after loading the model.

Ratings describe different things. Tiny Bots use [their tournament ratings](https://github.com/SebLague/Tiny-Chess-Bot-Challenge-Results/blob/main/RatingsList.txt). Maia uses human-game rating bands to condition its move predictions. For unrestricted engines, use a benchmark that specifies the version, hardware and time control, such as the [CCRL 40/15 list](https://computerchess.org.uk/4040/rating_list_all.html).

## Features

| Feature | What you get |
| --- | --- |
| Automatic screen reading | Finds supported flat 2D boards, without manually selecting an area. Monitor selection and all-display discovery. |
| Fresh scan | Scan now cancels stale work and reads the visible position again. |
| Three-board analysis | Up to three independent tracked positions, engine sessions and recommendations. Cards appear or disappear as boards change. |
| Target lock | Keep one board selected while switching apps; missing or covered pixel targets pause. |
| Orientation detection | Detect the bottom color and optionally show suggestions only for your side. Turn overrides handle uncertain positions. |
| Candidate moves | Show 1–10 recommendations when the selected engine supports them. Rank filters, colors and candidate count control the arrows too. |
| Opponent continuations | See the opponent's predicted reply after a candidate, separately labelled from current-turn recommendations. |
| Plain-language moves | Read “Bishop to f4” alongside SAN, continuation lines and move explanations. |
| Evaluation | Signed White-perspective score, advantage text, mate scores and a board-height evaluation bar. It is not a calibrated winning percentage. |
| Passive screen overlay | Candidate and reply arrows let mouse clicks through. Toggle overlays independently of scanning. |
| Steady arrows | Keep calculating while smoothing changing recommendations. Lock move can hold one suggestion until the board changes or you rescan. |
| Threat highlights | Estimated material-risk rings, optional attacked-square dots and legal mate-in-one targets. |
| Engine controls | Manual engine selection, threads, hash memory, supported strength controls, time/depth/adaptive budgets and early results. |
| Playing styles | Balanced, aggressive, defensive and human-like candidate selection where supported. Maia uses trained human-move models. |
| Engine comparison | Compare 2–3 selected providers on the same position. |
| Optional engine library | Choose individual engines, lightweight downloads or larger neural models. No silent switching or model downloads. |
| Named presets | Quick and Deep presets plus your saved engine/arrow configurations. |
| Position history | Previous/Next pauses live tracking; Resume live returns to the current board. |
| Local Practice board | Load/copy FEN, move pieces, undo and manually play one engine move. |
| Screenshot input | Analyze a supported complete board from an image, including phone uploads. |
| Keyboard shortcuts | Custom shortcuts for suggestions, scanning, arrows, history and Stop. Global shortcuts depend on OS permissions. |
| Clean layout | Compact/expanded desktop views, large board and evaluation, full analysis view and adjustable text size. |
| Persistent settings | Preferences save automatically; phone edits sync back to desktop. Copy actions show feedback. |
| Searchable Help | Sectioned offline guides, full questions, related phrases and common typo matching. |
| GitHub updates | Desktop **Board → App → Check for updates**. Android has an update button on its connection screen and in **Controls**. |

### Themes and 3D

- **2D screen scanning** works independently of the browser connection, for supported artwork.
- **Optional browser reader:** Chess.com/Lichess board data is read independently of its piece artwork. Supported Chess.com 3D boards use projected arrow coordinates. Pair the included Chrome/Edge extension under **Optional connections**; keep the chess tab visible. Site changes can require adapter updates.
- **Local 3D chess:** an independent macOS Accessibility reader supports the built-in Chess.app's 64 accessible squares and projected bounds. It does not cover every 3D chess application.
- Browser and Local 3D connections have separate switches and connection/repair status. Standard screen scanning does not require either reader.

### Phone & tablet

Your computer remains the screen reader and engine host. Its window can stay minimized while the phone provides **Boards, Analysis, Settings and Controls**.

- View up to three boards, candidate arrows, evaluation, explanations and engine comparison.
- Change engine/arrow settings and named presets; edits sync and save on the computer.
- Scan, suggest, Stop, pause/resume, browse history and control local Practice positions.
- Set keyboard shortcuts, upload a screenshot, copy a FEN/configuration and search Help.
- Native Android respects system bars, camera cutouts and the keyboard. Automatic update checks open GitHub; Android handles installation.
- Any reachable phone/tablet browser can use the same local companion page. The native iOS wrapper is source-only and unsigned.

**Connect:** desktop **Phone → Enable phone companion**, then enter the displayed computer address and six-digit code on the phone. Use the same trusted local network. Keep the computer awake. Restarting the companion requires its new pairing code.

## Engines

**Stockfish, Maia-3 (5M / 23M / 79M), Maia-2 Rapid, Flounder, Custom UCI**, and twelve optional Tiny Chess Bots. [See engine names, reference ratings and supported controls →](docs/ENGINES.md)

Different engines expose different capabilities. Maia predicts human moves; Tiny bots provide one chosen move without a numerical evaluation or alternative ranked lines. The UI disables unsupported controls.

## Updates

Desktop automatically checks and downloads checksum-verified stable updates, then applies them at the next launch with rollback and preserved user data. Switch this off under **Board → App**. Android automatically checks releases and opens GitHub for installation through Android; it has no custom APK installer or install-packages permission. [Update and release details →](docs/UPDATES.md)

The desktop and Android app versions are tracked separately. Check your distributor's release notes for installation and platform verification.

## What is verified

The validation report records **206 automated desktop tests**, plus packaged app tests on Apple Silicon macOS, Intel macOS and a Windows CI runner. Each packaged test launches the actual GUI app with its private runtime, recognizes a fixture and asks bundled Stockfish for a legal move. Windows verifies no console window. Android 1.8.7 was tested on a Android device: all 19 installed engines returned a legal move, offline arrows accepted taps through the overlay and updated after a move, and the untouched Chess.com analysis board in Chrome produced arrows. This does not establish every native/web game layout; see the [mobile test report](mobile/TEST-REPORT.txt) for coverage and limits. A Windows physical desktop and physical iOS devices have not been tested. The fixed desktop screen-polling target is 75 ms; recognition, engine thinking, display capture and network time still affect end-to-end latency. Current native desktop OS pixel capture has not been reverified; fixture tests are not proof of capture permission/behavior.

Pixel reads need a clear board and cannot always recover turn, castling or en-passant history. Use exact FEN or a supported direct reader when that metadata matters. Threat checks and engine explanations are estimates. Use assistance where your game mode permits it.

## Build & contribute

See [CONTRIBUTING.md](CONTRIBUTING.md). The source is organized into `desktop/` and `mobile/`; branding and real UI screenshots are in `docs/`.

GPL-3.0-or-later. Bundled recognition models, artwork and other components retain their notices in [desktop/THIRD-PARTY.txt](desktop/THIRD-PARTY.txt). BoardLens is not affiliated with Chess.com, Lichess or the engine authors.

### Clearer controls and permissions

- **Show moves while thinking** displays the first useful result before the engine finishes.
- **Prediction length** counts individual moves (plies). A three-ply line is your move, a possible opponent reply, then your response.
- **Reply time budget** limits extra prediction passes. Maia 2 and all Maia 3 model sizes use one pass per position; this is not a pretend search-depth setting. A running pass can finish after the budget. Tiny bots retain their coded search and accept a clock budget.
- **Manual** means individual settings; named presets remember a chosen engine and its controls.
- The Mac permission page pauses screen reading when required access is missing. Source updates preserve the installed native host and saved choices.
- The new context classifier extends tested piece artwork and uses projected board coordinates for arrows. Coverage is experimental; see [actual recognition results](docs/recognition/README.md). Hidden or indistinguishable pieces cannot be reconstructed from a screenshot.

### Mac installation

Unzip the Apple Silicon download and move **BoardLens.app** into **Applications**. On Intel Macs, open the DMG, drag **BoardLens** into **Applications**, then eject the installer. Settings stay in your user profile when you replace the app.

Accessibility is checked quietly on launch. Only the local 3D reader needs it; ordinary 2D screen reading uses Screen Recording, and global shortcuts use the native hotkey system. Restoring saved settings never opens an Accessibility request. Use **Board → App → Permissions** for an explicit permission action.

### Mac permission recovery and quicker startup

The Mac build now starts from its bundled runtime instead of unpacking Python
on first launch. Isolated local checks showed the window in 2.7 seconds on a
fresh bootstrap and 1.6 seconds on repeat; timing varies by computer. The engine
still uses your selected thinking limit.

The permission page can be dismissed with **Use app without scanning**. Live
scanning stays paused while required macOS access is denied. Restoring saved
settings does not open OS prompts. Developer ID builds use a stable signing
identity; builds marked ad hoc can require renewed access after a native update.
If an older entry is switched on but access remains denied, remove the old
BoardLens entry, add Applications → BoardLens.app, enable it and reopen the app.
Source updates preserve the installed native host. See [installer details](desktop/packaging/INSTALLER.md).

## Coach

Coach has its own engine, starting with Stockfish, and its own thinking time, depth, and suggestion count. Select a move to preview it in violet and its likely reply with a dashed teal arrow. Selecting it again or changing the position clears the preview. A checkmate or stalemate has no reply.

On desktop, open the **Coach** tab. In Chrome or Edge, pair Browser Reader with BoardLens and enable **Show Coach on the page** from the extension menu. On Android, open **Coach** from Phone screen, Practice, Game Review, or the built-in browser. Coach runs locally on Android.

The board has an analysis options bar with Only my color, Lock move, Steady arrows and Arrows. The Moves tab uses available browser history and confirmed positions to name recognized openings using the [Lichess CC0 opening dataset](https://github.com/lichess-org/chess-openings/tree/3ba6b20d31b2e6125cb0e6a2e792f400717d9d39).

## Release configuration

Set the `repository` field in [release-channel.json](desktop/chess_helper/assets/engines/release-channel.json) to the GitHub organization and repository that will host the release, in `owner/repo` form. A build without this setting can use its bundled Browser Reader, installed models and upstream engine downloads. Automatic updates and publisher-hosted optional model downloads require a configured repository and their matching assets. Use the distributor's signing identity when packaging public installers.
