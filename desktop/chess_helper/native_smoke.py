"""Opt-in packaged-app verification, isolated by the launcher's self-test mode."""
import json,os,sys,time
from pathlib import Path
import chess,cv2
from PySide6.QtCore import QTimer

def begin(app,window,path):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);started=time.monotonic();report={'version':__import__('chess_helper').__version__,'python':sys.executable,'application':app.applicationName(),'icon_loaded':not app.windowIcon().isNull(),'tty':bool(sys.stdout and sys.stdout.isatty()),'runtime_in_bundle':bool(os.environ.get('BOARDLENS_BUNDLED_RUNTIME'))}
    if sys.platform=='darwin':
        from Foundation import NSBundle
        import Quartz
        report['mac_bundle']=NSBundle.mainBundle().bundleIdentifier()
        report['mac_host']=NSBundle.mainBundle().executablePath()
        report['screen_access']=bool(Quartz.CGPreflightScreenCaptureAccess())
    if os.name=='nt':
        import ctypes
        report['console_window']=int(ctypes.windll.kernel32.GetConsoleWindow() or 0)
    try:
        from .recognition import Recognizer,position_from_read
        fixture=Path(__file__).parent.parent/'tests/fixtures/chesscom-italian-white.png';read=Recognizer().scan(cv2.imread(str(fixture)))
        assert read is not None,'Bundled board model did not recognize the fixture'
        report['recognized_fen']=position_from_read(read)[0].board_fen()
        textured=cv2.imread(str(fixture.with_name('chesscom-blue-textured.webp')))
        frame=cv2.copyMakeBorder(textured,120,136,237,359,cv2.BORDER_CONSTANT,value=(71,47,23))
        boards=Recognizer().scan_all(frame)
        assert len(boards)==1 and position_from_read(boards[0])[0].fen()==chess.STARTING_FEN, 'Textured board recognition failed'
        report['blue_textured_board']=True
        window.source.setCurrentIndex(0);window.seconds.setValue(.15);window.threads.setValue(1)
        window.new_game()
        window.maia_variation.setChecked(True)
        window.overlay_enabled.setChecked(True)
        window.predict_continuations.setChecked(True)
        window.prediction_plies.setValue(4)
        window.prediction_seconds.setValue(5)
        assert window.move_button.text() == 'Play suggestion'
        window.suggest()
    except Exception as error:report['error']=str(error)
    timer=QTimer(window)
    first_move = None
    def finish():
        nonlocal first_move
        ready=window.result and window.job is None
        if not report.get('error') and not ready and time.monotonic()-started<60:return
        if ready:
            result=window.result;move=chess.Move.from_uci(result['lines'][0]['move']);report.update(move=move.uci(),legal_move=move in window.tracker.board.legal_moves,engine=result['engine'])
            try:
                assert result.get('recommendation_type') == 'Human variation', 'Human variation did not reach Stockfish'
                position = window.tracker.board.copy()
                variation = result['lines'][0]['pv_moves']
                requested = 4 if first_move is None else 6
                assert len(variation) == requested, f'Look ahead did not complete all {requested} moves'
                for uci in variation:
                    position.push_uci(uci)
                if first_move is None:
                    first_move = move
                    window.lookahead_button.click()
                    assert window.lookahead_dialog.isVisible(), 'Look ahead toolbar popup did not open'
                    assert window.prediction_plies.isVisible(), 'Look ahead move selector was hidden'
                    window.prediction_plies.setValue(6)
                    return
                assert move == first_move, 'Changing Look ahead replaced the first move'
                assert window.lookahead_dialog.isVisible(), 'Look ahead closed while updating the line'
                window.lookahead_dialog.accept()
                report['lookahead_popup'] = True
                for compact in (True, False):
                    window.toggle_compact(compact)
                    plies = [arrow['lookahead_ply'] for arrow in window.board_view.arrows if 'lookahead_ply' in arrow]
                    assert plies == list(range(1, 7)), 'Compact layout hid Look ahead arrows'
                report['human_variation'] = {'enabled': True, 'plies': len(variation), 'compact_arrows': True}
            except Exception as error:
                report['error'] = f'Human variation self-test: {error}'
            if sys.platform=='darwin' and os.environ.get('BOARDLENS_VERIFY_EVAL_OVERLAY'):
                try:
                    from AppKit import NSWorkspace
                    from PySide6.QtCore import QRect
                    from PySide6.QtGui import QGuiApplication
                    from .eval_overlay import EvaluationOverlay
                    workspace=NSWorkspace.sharedWorkspace();before=workspace.frontmostApplication().processIdentifier()
                    panel=EvaluationOverlay();panel._native_mac=True
                    try:
                        panel.set_score(QRect(100,100,400,400),True,100,None,QGuiApplication.primaryScreen())
                        panel.animation.stop();panel.fraction=.7;panel._redraw()
                        report['evaluation_overlay']=dict(panel._native_panel.diagnostics(),visible=panel.isVisible(),focus_unchanged=before==workspace.frontmostApplication().processIdentifier())
                        assert report['evaluation_overlay']['visible'] and report['evaluation_overlay']['focus_unchanged']
                    finally:panel.close()
                except Exception as error:report['error']='Evaluation overlay self-test: '+str(error)
        elif not report.get('error'):report['error']='Engine self-test timed out: '+window.status_label.text()
        report['elapsed']=round(time.monotonic()-started,3);temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(report,indent=2));temporary.replace(path);timer.stop();window.close();app.exit(1 if report.get('error') else 0)
    timer.timeout.connect(finish);timer.start(100);finish()
