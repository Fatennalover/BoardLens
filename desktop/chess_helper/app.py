from __future__ import annotations

import html
from copy import deepcopy
import os
import threading
import time
import sys
from pathlib import Path

import chess
from PySide6.QtCore import QObject, QSignalBlocker, QTimer, Qt, Signal, QRect
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QShortcut, QFont, QTextOption
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QGridLayout,
    QFormLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QDoubleSpinBox, QScrollArea, QSpinBox, QSplitter,
    QTabWidget, QTextBrowser, QVBoxLayout, QWidget, QStackedWidget, QToolButton, QMenu)

from . import engine_profiles
from . import __version__
from .toggle import ToggleButton as QCheckBox
from .capture import BoardRegion, bgr_pixmap, capture, screen_key
from .coach import CoachPane
from .coach_engine import CoachAnalysis, CoachSettings
from .controls import Hotkeys
from .core import (DEFAULT_KEYS, MAX_LOOKAHEAD_PLIES, PositionTracker, SearchSettings, board_from_symbols,
                   can_send_move, data_dir, evaluation_text, find_engine, load_settings, ordered_symbols,
                   save_settings, simple_move, validate_keys)
from .engine import EngineJob, EngineSession, describe_continuation, prediction_status
from .live import LiveWorker
from .multiboard import MultiBoards
from .phone import PhoneCompanion
from . import engine_config,engine_library
from .hints import LiveHintFilter, merge_locked_suggestions, ready_to_lock
from .recognition import Recognizer, position_from_read
from .overlay import BoardOverlay, COACH_PREVIEW_COLOR, COACH_REPLY_COLOR, DEFAULT_OVERLAP_COLOR
from .foreground import foreground_kind
from .vision import Templates
from .widgets import BoardView, EvalBar, BoardArea
from .screen_images import ScreenImages
from .screen_settings import ScreenSettings
from .analysis_presets import AnalysisPresets
from .target_lock import TargetLock
from .branding import BrandBanner, app_icon
from .ui_controls import ResponsiveScrollArea
from .studio import ArrowColorButton, WORKSPACE_STYLE
from .openings import load_openings, opening_name, played_moves
from .threats import DEFAULT_COLORS, ThreatUpdates, presentation as threat_presentation


SCREEN_REFRESH_MS = 45
ANALYSIS_STYLE = "h2 {font-size:25px;margin:4px 0 12px;} h3 {font-size:20px;margin:17px 0 6px;} p {margin:5px 0 9px;} small {font-size:14px;}"


class EngineSignals(QObject):
    complete = Signal(int, object, str)
    progress = Signal(int, object)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self._ready = False
        self._applying_preset=False
        self._compact = False
        self._compact_geometry = None
        self._expanded_geometry = None
        self._white_bottom = True
        self._live_token = 0
        self._scan_busy = False
        self._capture_retry_at = 0.
        self._monitoring = False
        self._scan_again = False
        self._overlay_grace_until = 0.
        self._force_full_scan = False
        self._reviewing = False
        self._history = []
        self._history_index = -1
        self.engine_session = EngineSession()
        self._last_read = None
        self._last_read_at = 0
        self._screen_confirmed = False
        self._stable_key = None
        self._stable_frames = 0
        self._position_locked = False
        self._pending_screen_move = None
        self._lost_frames = 0
        self._scan_number = 0
        self._last_discovery_at = time.monotonic()
        self._turn_known = False
        self.game_ended=False;self._ended_placement=None
        from .game_end import ResultWatcher
        self.result_watcher=ResultWatcher(self);self.result_watcher.found.connect(self.accept_result_observation)
        self._recognizer = Recognizer()
        self.overlay = BoardOverlay()
        from .eval_overlay import EvaluationOverlay
        self.screen_eval = EvaluationOverlay()
        self.live_worker = LiveWorker(self)
        self.live_worker.signals.completed.connect(self.live_finished)
        self.setWindowTitle(f"BoardLens {__version__} · Live screen analysis")
        self.setWindowIcon(app_icon())
        self.resize(1400, 900)
        self.setMinimumSize(1180, 740)
        self.setStyleSheet(WORKSPACE_STYLE)
        self.settings = load_settings()
        saved_color = self.settings.get("overlap_arrow_color")
        overlap = QColor(saved_color) if isinstance(saved_color, str) else QColor()
        self.overlap_color = overlap.name() if overlap.isValid() else DEFAULT_OVERLAP_COLOR
        self._opening_position = object()
        self._opening_index = None
        self._moves_position = object()
        self.screen_eval.set_user_rect(self.settings.get("screen_eval_geometry"))
        self.screen_eval.geometry_changed.connect(lambda _:self.queue_autosave())
        self.tracker = PositionTracker()
        self.templates = Templates()
        try:
            template_path = data_dir() / "templates.npz"
            if template_path.exists():
                self.templates = Templates.load(template_path)
        except (OSError, ValueError, KeyError):
            pass
        self.region = None
        self.snapshot = None
        self._screenshot_position = None
        self.screen_images = ScreenImages(self)
        self.game_review = None
        self.result = None
        self._pinned_result = None
        self.hint_filter=LiveHintFilter()
        self.job = None
        self.generation = 0
        self.last_observation = None
        self.stable_count = 0
        self.last_requested_fen = None
        self.closing = False
        self.engine_signals = EngineSignals(self)
        self.engine_signals.complete.connect(self.engine_finished)
        self.engine_signals.progress.connect(self.engine_progress)
        self.hotkeys = Hotkeys(self)
        self.hotkeys.action.connect(self.dispatch)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(SCREEN_REFRESH_MS)
        self.multi = MultiBoards(self)
        self.phone = PhoneCompanion(self)
        self.browser_reader=None
        self._scan_route=None;self._last_external_route=None;self._native_enabled=False
        from .native_chess import NativeChessReader
        self.native_reader=NativeChessReader()
        self.live_worker.provider=self.direct_reads
        self.live_worker.supplement=self.background_reads
        self.live_worker.observer=self.observe_result_frame
        self.analysis_presets=AnalysisPresets(self);self.target_lock=TargetLock()
        from .engine_overlays import EngineOverlays
        self.extra_engines=EngineOverlays(self)
        self.threat_updates = ThreatUpdates(self)
        self.threat_updates.changed.connect(self.threats_ready)
        self._build_ui()
        if sys.platform == 'darwin' and not os.environ.get('BOARDLENS_TEST_MODE'):
            from .permissions import Permissions
            self.permissions = Permissions(self)
        from .evaluation import Evaluations
        self.evaluations=Evaluations(self);self.evaluations.changed.connect(self.evaluation_changed)
        self.analysis_presets.refresh_presets()
        self.reader_timer=QTimer(self);self.reader_timer.setInterval(45);self.reader_timer.timeout.connect(self.publish_reader_hints);self.reader_timer.start()
        self.multipv.valueChanged.connect(self.recommendation_preset)
        self.restore()
        self.multipv.valueChanged.connect(lambda: self.engine_settings_changed(release_move=False))
        for field in (self.seconds, self.depth, self.threads, self.hash_mb):
            field.valueChanged.connect(self.engine_settings_changed)
        self.mode.currentTextChanged.connect(self.engine_settings_changed)
        self.engine_path.editingFinished.connect(self.engine_settings_changed)
        self.refresh_monitors()
        QGuiApplication.instance().screenAdded.connect(self.refresh_monitors)
        QGuiApplication.instance().screenRemoved.connect(self.monitors_changed)
        self.refresh_board()
        self.show_welcome()
        self._ready = True
        self.maia_warm_timer = QTimer(self, singleShot=True, interval=220)
        self.maia_warm_timer.timeout.connect(self.warm_selected_maia)
        self.engine_kind.currentIndexChanged.connect(lambda: self.maia_warm_timer.start())
        self.maia_warm_timer.start()
        QTimer.singleShot(350, self.load_opening_index)
        self.bind_autosave()
        self.turn.currentIndexChanged.connect(self.turn_changed)
        self.rebuild_local_keys()
        self.status("Ready. Live screen finds and follows visible chessboards automatically.")
        if not os.environ.get("BOARDLENS_TEST_MODE"):
            saved_monitor=self.settings.get("monitor_key")
            self.monitor.setCurrentIndex(max(0,self.monitor.findData(saved_monitor)) if saved_monitor else self.monitor.findData("*"))
            self.source.setCurrentIndex(max(0,min(1,int(self.settings.get("source_index",1)))))
            self.global_keys.setChecked(bool(self.settings.get("global_keys", True)))
            if self.phone_auto.isChecked():
                self.phone_button.setChecked(True);self.toggle_phone(True)

    def bind_autosave(self):
        self.autosave_timer=QTimer(self);self.autosave_timer.setSingleShot(True);self.autosave_timer.setInterval(500)
        self.autosave_timer.timeout.connect(lambda:self.save(quiet=True))
        names=('seconds','depth','multipv','threads','hash_mb','arrow_count','engine_skill','engine_elo','human_elo','phone_port','source','monitor','mode','orientation','turn','engine_kind','playing_style','strength_mode','compare_a','compare_b','compare_c','screen_eval_enabled','browser_eval_enabled','overlay_enabled','arrow_labels','show_white','show_black','show_reply','rank_best','rank_second','rank_others','only_my_color','early_suggestions','global_keys','stick_to_move','steady_arrows','always_top','phone_auto','browser_reader_button','native_reader_button','dashed_reply','threats_enabled','threat_attacks','threat_mates','lock_target','eval_engine','eval_seconds','eval_depth','eval_human_elo','maia_variation','predict_continuations','prediction_plies','prediction_seconds')
        for name in names:
            field=getattr(self,name)
            signal=field.valueChanged if isinstance(field,(QSpinBox,QDoubleSpinBox)) else field.currentIndexChanged if isinstance(field,QComboBox) else field.toggled
            signal.connect(self.queue_autosave)
        for field in (self.engine_path,self.custom_engine):field.editingFinished.connect(self.queue_autosave)
        for field in self.key_fields.values():field.editingFinished.connect(self.apply_keys)

    def queue_autosave(self,*_):
        if self._ready and not self.closing and not self._applying_preset and hasattr(self,'autosave_timer'):self.autosave_timer.start()

    def moveEvent(self,event):
        super().moveEvent(event);self.queue_autosave()

    def resizeEvent(self,event):
        super().resizeEvent(event);self.queue_autosave()

    def toggle_compact(self, enabled):
        self._compact = enabled
        self.compact_button.setChecked(enabled)
        self.compact_button.setText("Expand" if enabled else "Compact")
        self.arrange_position_controls()
        self.capture_label.hide()
        self.layout_board_toolbar()
        self.brand.set_compact(enabled)
        self.board_summary.setVisible(enabled)
        self.analysis_panel.setVisible(not enabled)
        self.compact_moves.setVisible(enabled and not self.editable_position)
        self.full_analysis_button.setVisible(not enabled and self.workspace_stack.currentIndex() in (0, 1))
        self.board_page_button.setVisible(not enabled)
        self.setMinimumSize(530 if enabled else 920, 720)
        self.splitter.setOrientation(Qt.Orientation.Vertical if enabled else Qt.Orientation.Horizontal)
        self.board_panel.setMinimumWidth(0 if enabled else 430)
        self.analysis_panel.setMinimumWidth(0 if enabled else 350)
        if enabled:
            if self.workspace_stack.currentWidget() is self.settings_page:
                self.workspace_stack.setCurrentIndex(0)
            self.settings_dialog.layout().insertWidget(0,self.settings_tabs)
        else:
            self.settings_dialog.hide()
            self.settings_page.layout().addWidget(self.settings_tabs)
            self.splitter.setSizes([670,490])
        self.settings_tabs.show()
        self.board_area.arrange()
        self.refresh_coach()
        if self._ready:
            self.repaint_board_visuals()
            self.publish_reader_hints()

    def layout_board_toolbar(self):
        grid = self.workspace_toolbar.layout()
        options = self.analysis_options_bar.layout()
        while grid.count():
            grid.takeAt(0)
        if self._compact:
            options.removeWidget(self.lookahead_button)
            actions = (self.suggest_button, self.live_button, self.stop_button, self.lookahead_button)
            for column, button in enumerate(actions):
                grid.setColumnStretch(column, 1)
                grid.addWidget(button, 0, column)
            grid.addWidget(self.quick_source, 1, 0)
            grid.addWidget(self.quick_scan_button, 1, 1)
            grid.addWidget(self.quick_arrow_count, 1, 2, 1, 2)
        else:
            if options.indexOf(self.lookahead_button) < 0:
                options.addWidget(self.lookahead_button, 1)
            controls = (self.quick_source, self.quick_arrow_count, None, self.suggest_button, self.live_button,
                        self.stop_button, self.quick_scan_button)
            for column, button in enumerate(controls):
                grid.setColumnStretch(column, int(button is None))
                if button is not None:
                    grid.addWidget(button, 0, column)

    def open_moves(self):
        if self.editable_position:
            self.open_game_review()
            return
        board = self.tracker.board
        visible = self._reviewing or self._screen_confirmed
        dialog = QDialog(self)
        dialog.setWindowTitle("Moves")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(self.opening_label.text() or "Opening unavailable"))
        history = QTextBrowser()
        history.setPlainText((played_moves(board) or "No moves tracked yet.") if visible
                             else "Waiting for a confirmed board.")
        layout.addWidget(history)
        self._button("Done", dialog.accept, layout)
        dialog.resize(420, 460)
        dialog.exec()

    def open_game_review(self, start_at=None):
        if not self.editable_position:
            return
        from .game_review import GameReview
        board = self.tracker.board
        if self.game_review is not None:
            if self.game_review.matches(board):
                self.game_review.reopen(start_at)
                return
            self.game_review.close()
        review = GameReview(self, board, start_at)
        self.game_review = review
        review.finished.connect(lambda _: self._release_review(review))
        review.show()

    def _release_review(self, review):
        if self.game_review is review:
            self.game_review = None

    def review_move_link(self, url):
        if self.editable_position and url.scheme() == "move" and url.path().isdecimal():
            self.open_game_review(int(url.path()))

    def load_opening_index(self):
        try:
            self._opening_index = load_openings()
        except OSError:
            return
        self._opening_position = object()
        self.refresh_move_log()

    def refresh_move_log(self, *_):
        if not hasattr(self, "analysis_tabs"):
            return
        board = self.tracker.board
        visible = self.editable_position or self._reviewing or self._screen_confirmed
        key = (board.fen(), tuple(board.move_stack)) if visible else None
        if key != self._opening_position:
            name = opening_name(board, self._opening_index) if visible else ""
            self.opening_label.setText(name)
            self.opening_label.setVisible(visible and bool(name))
            self.moves_opening.setText(name or "Opening unavailable")
            self._opening_position = key
        moves_key = (key, self.editable_position)
        if self.analysis_tabs.currentIndex() == 1 and self._moves_position != moves_key:
            if self.editable_position and board.move_stack:
                moves = played_moves(board, lambda index, san: (
                    f'<a style="color:#d8c1ff" href="move:{index}">{html.escape(san)}</a>'))
                self.moves_log.setHtml(f'<pre style="font-family:inherit;line-height:150%">{moves}</pre>')
            else:
                self.moves_log.setPlainText((played_moves(board) or "No moves tracked yet.") if visible
                                             else "Waiting for a confirmed board.")
            self._moves_position = moves_key

    def window_screen(self):
        rectangle=self.frameGeometry()
        return max(QGuiApplication.screens(),key=lambda screen:
                   screen.availableGeometry().intersected(rectangle).width()*screen.availableGeometry().intersected(rectangle).height())

    def user_toggle_compact(self,enabled):
        # Native windowHandle.screen() can lag a cross-display move. Choose from
        # the actual rectangle and retain the current position when resizing.
        available=self.window_screen().availableGeometry()
        rectangle=QRect(self.geometry())
        if enabled:
            self._expanded_geometry=self.geometry()
            target=self._compact_geometry
            width,height=620,min(900,available.height()-40)
        else:
            self._compact_geometry=self.geometry()
            target=self._expanded_geometry
            width,height=min(1400,available.width()-24),min(900,available.height()-40)
        if target is not None:width,height=target.width(),target.height()
        self.toggle_compact(enabled)
        rectangle.setWidth(min(max(width,self.minimumWidth()),available.width()-20))
        rectangle.setHeight(min(max(height,self.minimumHeight()),available.height()-40))
        rectangle.moveLeft(max(available.left()+4,min(rectangle.left(),available.right()-rectangle.width()-4)))
        rectangle.moveTop(max(available.top()+26,min(rectangle.top(),available.bottom()-rectangle.height()-8)))
        self.setGeometry(rectangle)
        if self._monitoring:
            QTimer.singleShot(0, self.request_scan)

    def show_all_boards(self, enabled):
        self.workspace_stack.setCurrentIndex(1 if enabled and self.multi.count>1 else 0)
        self.update_workspace_navigation(self.workspace_stack.currentIndex())
        if enabled and self.multi.count>1:
            self.toggle_compact(False)
            screen=self.window_screen()
            g=screen.availableGeometry()
            self.resize(min(1760,g.width()-24),min(960,g.height()-40))
            self.move(max(g.x(),min(self.x(),g.right()-self.width())),max(g.y(),min(self.y(),g.bottom()-self.height())))
            self.multi.layout_cards()

    def engine_settings_changed(self, *_, release_move=True, keep_result=False):
        if self._applying_preset:return
        self.mark_custom_preset()
        self.invalidate(release_move=release_move, keep_result=keep_result)
        self.multi.settings_changed(release_move=release_move, keep_result=keep_result)
        self.update_engine_summary()
        if hasattr(self, "move_advantage"):
            self.move_advantage.refresh()

    def update_workspace_navigation(self, index):
        board_page = index in (0, 1)
        self.workspace_toolbar.setVisible(board_page)
        self.analysis_options_bar.setVisible(board_page)
        self.board_navigation.setVisible(board_page and self.multi.count > 1)
        self.boards_button.setChecked(index == 1)
        self.focus_button.setChecked(index == 0)
        self.board_page_button.setChecked(board_page)
        self.settings_button.setChecked(index == 3)
        self.full_analysis_button.setVisible(board_page and not self._compact)
        self.refresh_coach()

    def open_settings(self):
        if self.lookahead_dialog.isVisible():
            self.lookahead_dialog.reject()
        if not self._compact:
            self.workspace_stack.setCurrentWidget(self.settings_page)
            self.settings_tabs.setFocus()
            return
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def open_engine_settings(self):
        self.settings_tabs.setCurrentWidget(self.engine_settings_page)
        self.engine_settings_page.verticalScrollBar().setValue(0)
        self.open_settings()
        self.engine_kind.setFocus()

    def open_lookahead_settings(self):
        if not self.lookahead_dialog.isVisible():
            self.lookahead_dialog.layout().insertWidget(0, self.prediction_controls)
            self.prediction_group.hide()
            self.prediction_controls.show()
        self.lookahead_dialog.show()
        self.lookahead_dialog.raise_()
        self.lookahead_dialog.activateWindow()
        self.prediction_plies.setFocus()

    def restore_lookahead_controls(self):
        self.prediction_group.layout().addWidget(self.prediction_controls)
        self.prediction_controls.show()
        self.prediction_group.show()

    def arrange_position_controls(self):
        editable = self.editable_position
        self.fen_panel.setVisible(editable)
        self.position_button.setVisible(editable)
        self.local_turn_row.setVisible(editable)
        self.review_button.setVisible(editable)
        self.compact_moves.setVisible(self._compact and not editable)
        self.compact_advantage.setVisible(self._compact)
        for button in (self.previous_button, self.next_button, self.resume_button):
            button.setVisible(self.source.currentIndex() == 1 and self.board_stack.currentIndex() == 0)

    def show_move_advantage(self):
        self.toggle_compact(False)
        self.analysis_tabs.setCurrentWidget(self.move_advantage)

    def show_coach(self):
        self.user_toggle_compact(False)
        self.analysis_tabs.setCurrentWidget(self.coach)

    def start_live(self, compact=False):
        if self.source.currentIndex() != 1:
            return
        self.update_foreground()
        if hasattr(self, 'permissions') and not self.permissions.ensure_capture():
            return
        self._reviewing = False
        self._monitoring = True
        self._capture_retry_at = 0.
        self.update_history_controls()
        self.live_button.setChecked(True)
        self._screen_confirmed = False
        self._stable_key = None
        self._stable_frames = 0
        self.last_requested_fen = None
        if self._last_read is None:self.show_empty_board()
        self.status("Searching "+self.monitor_description()+" for a chessboard…")
        QTimer.singleShot(50, self.request_scan)

    def request_scan(self, force=False):
        if self.closing or self._reviewing or (not self._monitoring and not force):
            return
        self.update_foreground()
        if hasattr(self, 'permissions') and not self.permissions.ensure_capture():
            return
        now = time.monotonic()
        if not force and now < self._capture_retry_at:
            return
        if self._scan_busy:
            if force:self._scan_again = True
            return
        if self.target_lock.active and not self.target_lock.target.get('source') and not self.target_lock.pixel_visible():
            self.live_finished(self._live_token,None,'Locked board is covered.');return
        self._scan_busy = True
        self._scan_number += 1
        pixel_primary = self.region and not self.region.screen_name.startswith(('browser:', 'native:'))
        full_scan = self._force_full_scan or self._lost_frames >= 2 or not pixel_primary or now-self._last_discovery_at>=3
        if full_scan:self._last_discovery_at=now
        self._force_full_scan = False
        token = self._live_token
        if self.overlay._native_mac:
            specs=[]
            selected=self.monitor.currentData()
            for screen in QGuiApplication.screens():
                key=screen_key(screen)
                if selected not in (None,'*',key):
                    continue
                if not full_scan and selected=='*' and self.region and self._lost_frames<3 and key not in {r.screen_name for r in self.multi.regions()}:
                    continue
                geometry=screen.geometry()
                masks=[w.frameGeometry().getRect() for w in QApplication.topLevelWidgets()
                       if not getattr(w,'is_board_overlay',False) and w.isVisible() and not w.isMinimized()]
                specs.append({'key':key,'name':screen.name(),'geometry':geometry.getRect(),
                              'width':round(geometry.width()*screen.devicePixelRatio()),
                              'height':round(geometry.height()*screen.devicePixelRatio()),'masks':masks,
                              'owner_pid':os.getpid()})
            if self.region and not full_scan:
                regions=self.multi.regions()
                specs=[request for spec in specs for request in ([dict(spec,crop=(region.x,region.y,region.size))
                       for region in regions if (region.screen_name,region.screen_width,region.screen_height)
                       ==(spec['key'],spec['width'],spec['height'])] or [spec])]
            # All panels stay excluded throughout visibility changes.
            excluded={wid for panel in self.multi.overlays() if (wid:=panel.capture_window_id())}
            from .mac_capture import capture_frames
            manual = () if self.target_lock.active else tuple(self.multi.manual_regions)
            self.live_worker.submit(token, lambda cancelled: capture_frames(specs, excluded, cancelled),
                                    tuple(self.multi.regions()), self.screen_settings.quality(), manual)
            return
        self.capture_scan(force,token,full_scan)

    def capture_scan(self, force, token, full_scan=False):
        if self.closing or token != self._live_token:
            return
        frames = []
        selected = self.monitor.currentData()
        try:
            for screen in QGuiApplication.screens():
                key = screen_key(screen)
                if selected not in (None, "*", key):
                    continue
                image = capture(screen)
                geometry = screen.geometry()
                # Ignore our own mirror; otherwise a screen reader can lock onto
                # its own preview instead of the target app.
                for window in QApplication.topLevelWidgets():
                    if getattr(window,"is_board_overlay",False) or not window.isVisible() or window.isMinimized():
                        continue
                    rect = window.frameGeometry().intersected(geometry)
                    if rect.isEmpty():
                        continue
                    x0 = max(0, int((rect.x()-geometry.x())*image.shape[1]/geometry.width()))
                    y0 = max(0, int((rect.y()-geometry.y())*image.shape[0]/geometry.height()))
                    x1 = min(image.shape[1], round((rect.right()+1-geometry.x())*image.shape[1]/geometry.width()))
                    y1 = min(image.shape[0], round((rect.bottom()+1-geometry.y())*image.shape[0]/geometry.height()))
                    image[y0:y1,x0:x1] = (24,30,36)
                regions=[r for r in self.multi.regions() if (r.screen_name,r.screen_width,r.screen_height)==(key,image.shape[1],image.shape[0])]
                if regions and not full_scan:
                    for region in regions:
                        frames.append((key,screen.name(),region.crop(image),
                                       (region.x,region.y,region.size,image.shape[1],image.shape[0])))
                else:frames.append((key, screen.name(), image))
            if not frames:
                raise ValueError("The selected monitor is unavailable.")
            self._scan_busy = True
            manual = () if self.target_lock.active else tuple(self.multi.manual_regions)
            self.live_worker.submit(self._live_token, frames, tuple(self.multi.regions()),
                                    self.screen_settings.quality(), manual)
        except Exception as exc:
            self.live_finished(token, None, str(exc))
        finally:
            self.update_visuals()

    def live_finished(self, token, answer, error):
        if self.closing or token != self._live_token:
            return
        self._scan_busy = False
        if self._scan_again:
            self._scan_again = False
            self._force_full_scan = True
            self.request_scan(force=True)
            return
        if self._reviewing:
            return
        if error:
            self._capture_retry_at = time.monotonic() + .2
            self._force_full_scan = True
            self._stable_key = None
            self._stable_frames = 0
        else:
            self._capture_retry_at = 0.
        answers=answer if isinstance(answer,list) else [answer] if answer else []
        answers=self.target_lock.filter(answers)
        answer=self.multi.accept(answers)
        if error or answer is None:
            self._lost_frames+=1
            self._screen_confirmed = False
            self.move_advantage.refresh()
            self.refresh_coach()
            self._pending_screen_move=None
            self._overlay_grace_until=0.
            self.overlay.hide();self.screen_eval.hide()
            if self.target_lock.active:
                self.status('Locked board unavailable · keeping its last position. Return to it or unlock.')
                if self._last_read is None:self.show_empty_board('Waiting for the locked board')
            elif error:
                self.status(f"Screen scan interrupted · retrying automatically. {error}")
            elif not self.game_ended:
                if self._last_read is None:
                    self.show_empty_board("No board detected yet")
                    self.status("Watching "+self.monitor_description()+" · no complete board detected yet")
                else:
                    self.status("Board obscured or unavailable · showing the last confirmed position")
            return
        key, name, read, width, height = answer
        d = read.detection
        previous_region = self.region
        previous_bottom = self.white_bottom
        continuing=bool(self._position_locked and self.region
                        and self.region.screen_name==key
                        and abs(self.region.x-d.x)+abs(self.region.y-d.y)<max(self.region.size,d.size)*.5)
        self._lost_frames=0
        self._overlay_grace_until=0.
        self.region = BoardRegion(key, width, height, d.x, d.y, d.size)
        connector=bool(getattr(read,"source_id",None))
        if (continuing or self._position_locked and self._last_read is None) and not connector and read.symbols != ordered_symbols(chess.Board(),read.white_bottom):
            # Track orientation through pawnless endings and screen flips using
            # legal positions, instead of guessing from the kings' locations.
            matches=[]
            for bottom in (read.white_bottom,not read.white_bottom):
                probe=PositionTracker(self.tracker.board)
                state,_=probe.update(read.symbols,bottom)
                if state=='unmatched':state,_=probe.reconcile(read.symbols,bottom)
                if state!='unmatched':
                    matches.append(bottom);break
            if matches:read.white_bottom=matches[0]
        if not connector and self.orientation.currentIndex() != 0:
            read.white_bottom = self.orientation.currentIndex() == 1
        self._white_bottom = read.white_bottom
        previous_read = self._last_read
        previous_id = getattr(previous_read, 'game_identity', None)
        game_id = getattr(read, 'game_identity', None)
        same_game = not (previous_id and game_id and previous_id != game_id)
        self._last_read = read
        self._last_read_at = time.monotonic()
        self.region_label.setText("Board found on "+name)
        placement_key = (key, game_id, tuple(read.symbols), read.white_bottom, getattr(read,'exact_fen',None))
        if (placement_key == self._stable_key and self._screen_confirmed and self.region == previous_region
                and read.white_bottom == previous_bottom and previous_read is not None
                and all(getattr(previous_read, field, None) == getattr(read, field, None)
                        for field in ('desktop_rect','points','move_history','game_result'))
                and (self.job is not None or self.last_requested_fen == self.tracker.board.fen())):
            self.region_label.setText("Board detected on "+name)
            return
        needed = 1 if getattr(read,'exact_fen',None) else self.screen_settings.frames.value()
        if placement_key == self._stable_key:
            self._stable_frames += 1
        else:
            self.preview(read.image)
            self._stable_key, self._stable_frames = placement_key, 1
            self._candidate_continuing = continuing and same_game
            self._screen_confirmed = False
            self._pending_screen_move=None
            self.overlay.hide()
            if not self._candidate_continuing:
                self.screen_eval.hide()
            if self._stable_frames<needed:
                self.status("Board found. Checking the next frame…")
                QTimer.singleShot(24,self.request_scan)
                return
        if self._stable_frames < needed:
            return
        self._screen_confirmed = True
        self.region_label.setText("Board detected on "+name)
        try:
            if getattr(read, 'exact_fen', None):
                exact_fen = read.exact_fen
                history = getattr(read, 'move_history', None)
                if self.tracker.board.fen() != exact_fen or (history and self.tracker.board.move_stack != history.move_stack):
                    state, move = self.tracker.update_exact(
                        chess.Board(exact_fen), history,
                        continuing=self._candidate_continuing and same_game,
                    )
                else:
                    state, move = "same", None
                self._turn_known = True
            else:
                state, move = self.tracker.update(read.symbols, read.white_bottom)
            if state == "unmatched":
                state, move = self.tracker.reconcile(read.symbols, read.white_bottom)
            if state == "unmatched" or (not self._position_locked and self.turn.currentIndex()):
                turn_override = None if self.turn.currentIndex() == 0 else self.turn.currentIndex() == 1
                previous=self.tracker.board if getattr(self,"_candidate_continuing",continuing) else None
                try:
                    board, self._turn_known = position_from_read(read,turn_override,previous)
                except ValueError:
                    # Puzzle sequences can reuse the exact rectangle for a
                    # different position, before any move is highlighted.
                    if previous is None or self._stable_frames < 3:
                        raise
                    old_symbols = ordered_symbols(previous, read.white_bottom)
                    changed_squares = sum(old != new for old, new in zip(old_symbols, read.symbols))
                    replaced = changed_squares >= 8 and read.confidence.min() >= .8
                    if read.turn_hint is None and not replaced:
                        raise
                    board, self._turn_known = position_from_read(read,turn_override)
                    if replaced:
                        self._candidate_continuing = False
                    else:
                        board.castling_rights &= previous.castling_rights

                self.tracker = PositionTracker(board)
                self.invalidate(preserve_eval=True)
            elif state == "moved":
                self._turn_known = True
                self.invalidate(preserve_eval=True)
            elif read.symbols == ordered_symbols(chess.Board(), read.white_bottom):
                self._turn_known = True
            self._position_locked = True
            placement = self.tracker.board.board_fen()
            # A confirmed move supersedes a result banner tied to an earlier position.
            if self.game_ended and placement != self._ended_placement:
                self.game_ended=False
            if (getattr(read,'exact_fen',None) and not getattr(read,'game_result',None) and
                    (not same_game or (getattr(previous_read,'game_result',None)
                                       and getattr(read,'practice_id',None) and self.tracker.board.ply()<=1))):
                self.game_ended=False
            if getattr(read,'game_result',None):
                self.refresh_board()
                self.remember_position()
                self.visible_game_end(self.tracker.board.fen(),read.game_result)
            if self.game_ended:
                self.overlay.hide();self.screen_eval.hide();return
            was_empty=self.board_stack.currentIndex()==1
            self.refresh_board()
            if was_empty and self.result and self.result.get("fen")==self.tracker.board.fen():self.render_result(self.result)
            self.remember_position()
            if self.tracker.board.is_game_over():
                self.overlay.hide();self.update_screen_evaluation();self.multi.update_primary()
                self.status(f"Game over · {self.tracker.board.result()} — still watching for a new board")
                return
            if not self._turn_known:
                self.status("Confirm whose turn it is in Board settings to start analysis.")
            elif self.job is None and self.last_requested_fen != self.tracker.board.fen():
                self.suggest(from_poll=True)
            elif self.job is None:
                self.status("Live · watching for the next move")
            self.update_visuals()
        except ValueError as exc:
            self._screen_confirmed = False
            self.move_advantage.refresh()
            self.status(f"Waiting for a complete position… {exc}")

    def observe_result_frame(self, token, frame, reads):
        region, confirmed = self.region, self._last_read
        if (self.closing or self.game_ended or not self._screen_confirmed
                or region is None or confirmed is None or token != self._live_token):
            return
        key,name,image=frame[:3]
        if key != region.screen_name or not any(
                (read.detection.x, read.detection.y, read.detection.size) == (region.x, region.y, region.size)
                and read.symbols == confirmed.symbols for read in reads):
            return
        crop_region = region
        if len(frame)==4:
            crop_region = BoardRegion(key, image.shape[1], image.shape[0], 0, 0, region.size)
        context = (token, region, self.tracker.board.fen())
        self.result_watcher.offer(image, crop_region, context)

    def accept_result_observation(self, context, message):
        token, region, fen = context
        if (token == self._live_token and region == self.region
                and self._screen_confirmed and not self._reviewing):
            self.visible_game_end(fen, message)

    def visible_game_end(self,fen,message):
        if self.closing or not self._monitoring or fen!=self.tracker.board.fen():return
        self.game_ended=True;self._ended_placement=self.tracker.board.board_fen()
        self.move_advantage.refresh()
        self.invalidate(preserve_eval=True, release_move=True);self.overlay.hide();self.screen_eval.hide()
        self.simple_label.setText('Game ended · '+message)
        self.predicted_line.hide()
        self.set_analysis_html('<h2>Game ended</h2><p>'+html.escape(message)+'</p><p>Still watching for a new game. Scan now resumes analysis of this board.</p>',fen)
        self.status('Game over · '+message)

    def turn_changed(self, *_):
        if self._last_read is None or self.source.currentIndex() != 1:
            return
        try:
            turn = None if self.turn.currentIndex() == 0 else self.turn.currentIndex() == 1
            board, known = position_from_read(self._last_read, turn)
            self.tracker = PositionTracker(board)
            self._turn_known = known
            self._position_locked = True
            self.invalidate(preserve_eval=True)
            self.refresh_board()
        except ValueError as exc:
            self.status(str(exc))

    def _button(self, text, handler, parent_layout=None, checkable=False):
        button = QPushButton(text)
        button.setCheckable(checkable)
        button.clicked.connect(handler)
        if isinstance(parent_layout, QFormLayout):
            parent_layout.addRow(button)
        elif parent_layout is not None:
            parent_layout.addWidget(button)
        return button

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(8)
        self.brand = BrandBanner()
        layout.addWidget(self.brand)

        top = QHBoxLayout()
        self.board_page_button = self._button("Board", lambda: self.workspace_stack.setCurrentIndex(0), top, True)
        self.settings_button = self._button("Settings", self.open_settings, top, True)
        self.engine_settings_button = self._button("Engine settings", self.open_engine_settings, top)
        self.reader_setup_button = self._button("Browser setup", self.reader_setup, top)
        top.addStretch()
        self.full_analysis_button = self._button("Full analysis", self.open_full_analysis, top)
        self.compact_button = self._button("Compact", self.user_toggle_compact, top, True)
        self._button("Help", self.help, top)
        layout.addLayout(top)

        toolbar = QWidget()
        self.workspace_toolbar = toolbar
        toolbar.setObjectName("workspaceToolbar")
        actions = QGridLayout(toolbar)
        actions.setContentsMargins(12, 5, 12, 5)
        self.quick_source = QComboBox()
        self.quick_source.setAccessibleName("Board source")
        self.quick_arrow_count = QSpinBox()
        self.quick_arrow_count.setAccessibleName("Suggestions for the current turn")
        self.quick_arrow_count.setToolTip("Choose how many alternative moves to show for the current turn. Use Look ahead to set the length of the predicted line.")
        self.quick_arrow_count.setRange(1, 10)
        self.quick_arrow_count.setSuffix(" suggestions")
        self.quick_arrow_count.setSpecialValueText("1 suggestion")
        self.quick_arrow_count.setMinimumWidth(168)
        self.quick_arrow_count.setKeyboardTracking(False)
        self.quick_arrow_count.valueChanged.connect(self.recommendation_preset)
        self.always_top = QCheckBox("Stay on top")
        self.always_top.toggled.connect(self.set_always_top)
        self.suggest_button = self._button("Suggest", self.suggest)
        self.suggest_button.setObjectName("primary")
        self.live_button = self._button("Auto suggest", self.toggle_live, checkable=True)
        self.move_button = self._button("Play best", self.play_best)
        stop = self._button("Stop", self.stop)
        self.stop_button = stop
        stop.setObjectName("stop")
        self.quick_scan_button = self._button("Scan now", self.scan_or_open)
        layout.addWidget(toolbar)
        self.analysis_options_bar = QWidget()
        self.analysis_options_bar.setObjectName("analysisOptionsBar")
        self.analysis_options_bar.setAccessibleName("Analysis options")
        options = QHBoxLayout(self.analysis_options_bar)
        options.setContentsMargins(6, 4, 6, 4)
        options.setSpacing(6)
        self.only_my_color = QPushButton("Only my color")
        self.only_my_color.setCheckable(True)
        self.only_my_color.toggled.connect(self.my_color_changed)
        options.addWidget(self.only_my_color)
        self.only_my_color.setToolTip("The color at the bottom is yours. Waits during the opponent's turn.")
        self.stick_to_move = QPushButton("Lock moves")
        self.stick_to_move.setCheckable(True)
        self.stick_to_move.toggled.connect(self.stick_move_changed)
        options.addWidget(self.stick_to_move)
        self.stick_to_move.setToolTip("Keep the displayed suggestions for this position. Change the position, press Scan now, or turn off Lock moves to release them.")
        self.steady_arrows = QPushButton("Steady arrows")
        self.steady_arrows.setCheckable(True)
        self.steady_arrows.setChecked(True)
        self.steady_arrows.toggled.connect(self.steady_changed)
        options.addWidget(self.steady_arrows)
        self.steady_arrows.setToolTip("Keep calculating while filtering out brief changes in the suggested move.")
        self.quick_arrows = self._button("Arrows", lambda enabled: self.overlay_enabled.setChecked(enabled), options, True)
        self.quick_arrows.setChecked(True)
        self.capture_actions = QPushButton("Capture")
        self.capture_actions.setMenu(self.screen_images.menu(self.capture_actions))
        options.addWidget(self.capture_actions)
        layout.addWidget(self.analysis_options_bar)
        self.player_label = QLabel("Your color: White · bottom of board")
        self.player_label.setStyleSheet("color:#c6bed9;")
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        self.splitter = split
        layout.addWidget(split, 1)
        tabs = QTabWidget()
        self.settings_tabs = tabs
        tabs.setMinimumWidth(280)
        self.settings_dialog = QDialog(self)
        self.settings_dialog.setWindowTitle("BoardLens · Settings")
        self.settings_dialog.resize(580,720)
        settings_layout=QVBoxLayout(self.settings_dialog)
        settings_layout.addWidget(tabs)
        self._button("Done",self.settings_dialog.hide,settings_layout)
        source = QWidget()
        src = QVBoxLayout(source)
        self.source = QComboBox()
        self.source.addItems(["Practice board", "Computer screen", "Screenshot"])
        self.quick_source.addItems(["Practice", "Live screen", "Screenshot"])
        self.quick_source.currentIndexChanged.connect(self.source.setCurrentIndex)
        self.source.currentIndexChanged.connect(self.quick_source.setCurrentIndex)
        self.source.currentIndexChanged.connect(self.source_changed)
        src.addWidget(QLabel("Read from"))
        src.addWidget(self.source)
        src.addWidget(self.always_top)
        self.monitor = QComboBox()
        self.monitor.currentIndexChanged.connect(self.monitor_changed)
        self.monitor_label=QLabel("Display to read");src.addWidget(self.monitor_label)
        src.addWidget(self.monitor)
        self.target_board=QComboBox();self.target_board.addItem('Board 1',0);self.target_board.hide();src.addWidget(self.target_board)
        self.lock_target=QCheckBox('Keep this board selected');self.lock_target.setToolTip('Keep following this target when you switch apps. Covered pixel boards pause; direct readers can keep reading in the background.');self.lock_target.toggled.connect(self.target_lock_changed);src.addWidget(self.lock_target)
        self.target_status=QLabel('Automatic board selection');self.target_status.setStyleSheet('font-size:13px;color:#c6bed9;');self.target_status.setWordWrap(True);src.addWidget(self.target_status)
        self.open_screenshot_button=self._button("Open screenshot…", self.open_image, src)
        self.region_label = QLabel("No screen board selected")
        self.region_label.setWordWrap(True)
        src.addWidget(self.region_label)
        self.orientation = QComboBox()
        self.orientation.addItems(["Detect bottom color", "White at bottom", "Black at bottom"])
        self.orientation.currentIndexChanged.connect(self.orientation_changed)
        src.addWidget(self.orientation)
        self.style_label = QLabel("Built-in AI recognition · no calibration")
        self.style_label.setWordWrap(True)
        self.style_label.hide()
        self.scan_button = self.quick_scan_button
        form = QFormLayout()
        self.turn = QComboBox()
        self.turn.addItems(["Detect turn", "White", "Black"])
        self.turn.setToolTip("Use this if joining a game halfway through and there is no last-move highlight.")
        form.addRow("Side to move", self.turn);self.position_turn_form=form
        self.castling = QLineEdit("-")
        self.castling.setPlaceholderText("KQkq or -")
        self.castling.hide()
        src.addLayout(form)
        self.auto_queen = QCheckBox("Target board auto-promotes to queen")
        self.auto_queen.hide()
        self.reader_options=QWidget();reader_layout=QVBoxLayout(self.reader_options);reader_layout.setContentsMargins(0,4,0,4);reader_layout.setSpacing(12)
        self.readers_toggle=self._button("Optional connections ▸",lambda enabled:self.reader_options.setVisible(enabled),src,True)
        self.readers_toggle.toggled.connect(self.reader_options.setVisible)
        self.readers_toggle.toggled.connect(lambda enabled:self.readers_toggle.setText("Optional connections ▾" if enabled else "Optional connections ▸"))
        self.reader_options.hide()
        browser_group=QGroupBox("Browser connection");self.browser_connection_group=browser_group;browser_group.hide();browser_layout=QVBoxLayout(browser_group);browser_layout.setSpacing(9)
        self.browser_reader_button=QCheckBox("Use browser extension");self.browser_reader_button.setToolTip("Off: scan the screen normally. On: prefer the connected extension for Chess.com and Lichess, including 2D boards. Other apps keep using screen scanning.")
        self.browser_connection_details=QWidget();details=QVBoxLayout(self.browser_connection_details);details.setContentsMargins(0,0,0,0);details.setSpacing(8)
        self.browser_reader_status=QLabel("Browser connection off");self.browser_reader_status.setWordWrap(True);self.browser_reader_status.setStyleSheet("color:#cfb9fb;font-size:13px;");details.addWidget(self.browser_reader_status)
        self.browser_reader_key=QLineEdit();self.browser_reader_key.setReadOnly(True);self.browser_reader_key.setEchoMode(QLineEdit.EchoMode.Password);self.browser_reader_key.setPlaceholderText("Pairing key");self.browser_reader_key.setAccessibleName('Private browser pairing key')
        details.addWidget(self.browser_reader_key)
        self._button("Copy pairing key",lambda:self.copy_text(self.browser_reader_key.text()),details)
        self._button("Connection setup…",self.reader_setup,details)
        browser_layout.addWidget(self.browser_connection_details);self.browser_connection_details.hide()
        self.browser_reader_button.toggled.connect(browser_group.setVisible);self.browser_reader_button.toggled.connect(self.browser_connection_details.setVisible);self.browser_reader_button.toggled.connect(self.toggle_browser_reader)
        reader_layout.addWidget(browser_group)
        self.native_connection_group=QGroupBox("Local 3D chess");native_layout=QVBoxLayout(self.native_connection_group)
        self.native_reader_button=QCheckBox("Read local 3D chess");self.native_reader_button.toggled.connect(self.native_access_changed);native_layout.addWidget(self.native_reader_button)
        self.native_connection_status=QLabel('Ready · open your local 3D chess board');self.native_connection_status.setWordWrap(True);self.native_connection_status.setStyleSheet('color:#cfb9fb;font-size:13px;');native_layout.addWidget(self.native_connection_status);self.native_connection_status.hide()
        self.native_reader_button.toggled.connect(self.native_connection_status.setVisible);self.native_connection_group.setVisible(sys.platform=='darwin');reader_layout.addWidget(self.native_connection_group)
        src.addWidget(self.reader_options)
        self.connection_hint=QLabel('Screen scan · no extension needed');self.connection_hint.setWordWrap(True);self.connection_hint.setStyleSheet('font-size:13px;color:#c6bed9;');src.addWidget(self.connection_hint)
        self.screen_setup=QGroupBox('Computer screen');screen_layout=QVBoxLayout(self.screen_setup);screen_layout.setSpacing(9)
        for widget in (self.monitor_label,self.monitor,self.target_board,self.lock_target,self.target_status,self.region_label,self.browser_reader_button,self.connection_hint,self.readers_toggle,self.reader_options):
            src.removeWidget(widget);screen_layout.addWidget(widget)
        src.insertWidget(4,self.screen_setup)
        self.screen_settings = ScreenSettings()
        self.screen_settings.changed.connect(self.recognition_settings_changed)
        screen_layout.addWidget(self.screen_settings)
        resources = QFormLayout()
        self.parallel_boards = QSpinBox()
        self.parallel_boards.setRange(1,self.multi.searches.capacity)
        self.parallel_boards.setValue(self.multi.searches.workers)
        self.parallel_boards.setToolTip('Concurrent searches for extra boards. Other boards wait in the queue.')
        self.parallel_boards.valueChanged.connect(self.board_worker_limit_changed)
        resources.addRow('Parallel board searches',self.parallel_boards)
        screen_layout.addLayout(resources)
        app_settings=QGroupBox('App');app_settings_layout=QVBoxLayout(app_settings)
        from .updater import auto_enabled,set_auto_enabled
        self.auto_updates=QCheckBox('Automatic updates');self.auto_updates.setChecked(auto_enabled());self.auto_updates.setToolTip('Check and download quietly; apply the verified update on next launch.')
        self.auto_updates.toggled.connect(set_auto_enabled);app_settings_layout.addWidget(self.auto_updates)
        self._button('Check for updates',self.open_updates,app_settings_layout)
        if sys.platform == 'darwin':
            self._button('Permissions', lambda: self.permissions.open() if hasattr(self, 'permissions') else None, app_settings_layout)
        src.addWidget(app_settings)
        src.addStretch()
        tabs.addTab(self._scroll(source), "Board")
        engine = QWidget()
        eng = QVBoxLayout(engine)
        self.engine_files=QWidget();files=QVBoxLayout(self.engine_files);files.setContentsMargins(0,0,0,0)
        self.engine_path = QLineEdit(find_engine())
        self.engine_path.setPlaceholderText("Choose a Stockfish / UCI executable")
        self.engine_kind=QComboBox();self.engine_kind.addItems(engine_config.ENGINE_NAMES)
        eng.addWidget(QLabel("Analysis engine"));eng.addWidget(self.engine_kind)
        profile_row=QHBoxLayout()
        self.engine_profile_label=QLabel();self.engine_profile_label.setWordWrap(True)
        profile_row.addWidget(self.engine_profile_label,1)
        self._button("Engine details…",lambda:self.show_engine_profile(engine_config.entry(self)),profile_row)
        eng.addLayout(profile_row)
        for index,entry in enumerate(engine_library.ENTRIES):
            self.engine_kind.setItemData(index,engine_profiles.description(entry.identity),Qt.ItemDataRole.ToolTipRole)
        saved_settings = QHBoxLayout()
        self.preset_combo=QComboBox();self.preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);self.preset_combo.setMinimumContentsLength(10);self.preset_combo.addItem('Manual',None);self.preset_combo.setToolTip('Load a saved engine and analysis configuration. Manual uses your current settings.');self.preset_combo.currentIndexChanged.connect(self.preset_selected)
        saved_settings.addWidget(QLabel("Saved settings"))
        saved_settings.addWidget(self.preset_combo, 1)
        self._button('Manage saved settings…', self.manage_presets, saved_settings)
        eng.addLayout(saved_settings)
        self._button("Engine library…",self.open_engine_library,eng)
        self._button("Arrow engines…",self.extra_engines.edit,eng)
        evaluation_box=QGroupBox('Evaluation bar');evaluation_form=QFormLayout(evaluation_box)
        self.eval_engine=QComboBox()
        for index,item in enumerate(engine_library.ENTRIES):
            if item.kind!='tiny':
                self.eval_engine.addItem(item.label,index)
                self.eval_engine.setItemData(self.eval_engine.count()-1,engine_profiles.description(item.identity),Qt.ItemDataRole.ToolTipRole)
        self.eval_seconds=QDoubleSpinBox();self.eval_seconds.setRange(.1,30);self.eval_seconds.setValue(.3);self.eval_seconds.setSingleStep(.1);self.eval_seconds.setSuffix(' s')
        self.eval_depth=QSpinBox();self.eval_depth.setRange(1,40);self.eval_depth.setValue(18)
        self.eval_human_elo=QSpinBox();self.eval_human_elo.setRange(600,2600);self.eval_human_elo.setValue(1500)
        self.screen_eval_enabled=QCheckBox('Screen evaluation');self.screen_eval_enabled.setToolTip('Drag the bar to move it. Drag its lower-right corner to resize. Works with pixel scanning and the browser extension.')
        self.screen_eval_enabled.toggled.connect(self.update_visuals)
        evaluation_form.addRow(self.screen_eval_enabled)
        self.browser_eval_enabled=QCheckBox('Browser evaluation');self.browser_eval_enabled.setChecked(True)
        self.browser_eval_enabled.setToolTip('Show a separate bar inside the browser reader, including when the desktop screen bar is off.')
        evaluation_form.addRow(self.browser_eval_enabled)
        reset_bar=QPushButton("Reset bar position");reset_bar.clicked.connect(lambda:(self.screen_eval.reset_position(),self.update_visuals()));evaluation_form.addRow(reset_bar)
        evaluation_form.addRow('Evaluation engine',self.eval_engine)
        evaluation_details=QPushButton('Evaluator details…')
        evaluation_details.clicked.connect(lambda:self.show_engine_profile(engine_library.selected(self.eval_engine.currentData())))
        evaluation_form.addRow(evaluation_details)
        evaluation_form.addRow('Think time',self.eval_seconds);evaluation_form.addRow('Depth cap',self.eval_depth);evaluation_form.addRow('Human rating',self.eval_human_elo)
        for field in (self.eval_engine,self.eval_seconds,self.eval_depth,self.eval_human_elo):
            (field.currentIndexChanged if isinstance(field,QComboBox) else field.valueChanged).connect(self.evaluation_settings_changed)

        self.engine_capabilities=QLabel();self.engine_capabilities.setWordWrap(True);eng.addWidget(self.engine_capabilities)
        files.addWidget(QLabel("Stockfish executable"))
        files.addWidget(self.engine_path)
        self._button("Browse engine…", self.browse_engine, files)
        self._button("Install official Stockfish", self.install_engine, files)
        self.custom_engine=QLineEdit();self.custom_engine.setPlaceholderText("Custom UCI executable")
        files.addWidget(QLabel("Custom UCI executable"));files.addWidget(self.custom_engine)
        self._button("Browse custom engine…",self.browse_custom_engine,files)
        strength=QFormLayout();strength.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows);self.engine_strength_form=strength
        self.strength_mode=QComboBox();self.strength_mode.addItems(["Full strength","Skill level","Elo rating"])
        strength.addRow("Stockfish strength",self.strength_mode)
        self.engine_skill=QSpinBox();self.engine_skill.setRange(0,20);self.engine_skill.setValue(20);self.engine_skill.setSuffix(" / 20")
        strength.addRow("Engine skill",self.engine_skill)
        self.engine_elo=QSpinBox();self.engine_elo.setRange(1320,3190);self.engine_elo.setValue(1500)
        strength.addRow("Stockfish Elo",self.engine_elo)
        self.human_elo=QSpinBox();self.human_elo.setRange(600,2600);self.human_elo.setValue(1500)
        strength.addRow("Human target rating",self.human_elo)
        self.maia_variation = QCheckBox("Human variation")
        self.maia_variation.setToolTip("Allow occasional alternatives suited to the position. Maia-2 and Maia-3 use the target rating.")
        self.maia_variation.toggled.connect(self.engine_configuration_changed)
        strength.addRow(self.maia_variation)
        self.playing_style=QComboBox();self.playing_style.addItems(["Balanced","Aggressive","Defensive","Human-like","Maximum strength"])
        self.playing_style.setToolTip("Balanced keeps the engine's native choice. Other supported styles rerank close candidates; these are not guaranteed playing personalities. Tiny bots keep their coded style.")
        strength.addRow("Playing style",self.playing_style);eng.addLayout(strength)
        controls = QFormLayout();controls.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows);self.engine_limit_form=controls
        self.mode = QComboBox()
        self.mode.addItems(["Time", "Depth", "Time + depth", "Adaptive"])
        controls.addRow("Analysis limit", self.mode)
        self.seconds = QDoubleSpinBox()
        self.seconds.setRange(.1, 300)
        self.seconds.setSingleStep(.5)
        self.seconds.setSuffix(" s")
        self.seconds.setToolTip("Time budget per position. Tiny bots use their own clock strategy and may finish early. Maia is a single inference pass.")
        controls.addRow("Time budget", self.seconds)
        self.depth = QSpinBox()
        self.depth.setRange(1, 60)
        self.depth.setToolTip("Search depth cap for engines that support UCI depth. Tiny bots and Maia do not expose a depth setting.")
        controls.addRow("Search depth", self.depth)
        self.multipv = QSpinBox()
        self.multipv.setRange(1, 10)
        self.multipv.hide()  # The board toolbar owns the visible Suggestions control.
        self.threads = QSpinBox()
        self.threads.setRange(1, max(1, os.cpu_count() or 2))
        self.threads.setToolTip("Threads per board. Each detected board has an independent Stockfish search.")
        controls.addRow("CPU threads", self.threads)
        self.hash_mb = QSpinBox()
        self.hash_mb.setRange(16, 4096)
        self.hash_mb.setSingleStep(64)
        self.hash_mb.setSuffix(" MB")
        controls.addRow("Hash memory", self.hash_mb)
        self.interval = QSpinBox()
        self.interval.setRange(SCREEN_REFRESH_MS, SCREEN_REFRESH_MS)
        self.interval.setSuffix(" ms")
        self.interval.valueChanged.connect(self.timer.setInterval)
        self.interval.hide()
        search_group = QGroupBox("Search and recommendations")
        search_layout = QVBoxLayout(search_group)
        search_layout.addLayout(controls)
        self.limit_label = QLabel()
        self.limit_label.setWordWrap(True)
        search_layout.addWidget(self.limit_label)
        eng.insertWidget(2, search_group)
        self.seconds.valueChanged.connect(self.update_limit_label)
        self.depth.valueChanged.connect(self.update_limit_label)
        self.early_suggestions = QCheckBox("Show moves while thinking")
        self.early_suggestions.setChecked(True)
        self.early_suggestions.toggled.connect(self.visual_settings_changed)
        eng.addWidget(self.early_suggestions)
        self.prediction_group = QGroupBox("Look ahead")
        prediction_home = QVBoxLayout(self.prediction_group)
        self.prediction_controls = QWidget()
        prediction_home.addWidget(self.prediction_controls)
        prediction_form = QFormLayout(self.prediction_controls)
        prediction_form.setContentsMargins(0, 0, 0, 0)
        prediction_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.predict_continuations=QCheckBox('Predict replies');self.predict_continuations.setChecked(True);self.predict_continuations.toggled.connect(self.prediction_controls_changed);prediction_form.addRow(self.predict_continuations)
        self.prediction_plies=QSpinBox();self.prediction_plies.setRange(1,MAX_LOOKAHEAD_PLIES);self.prediction_plies.setValue(3);self.prediction_plies.setSuffix(' moves')
        self.prediction_plies.setToolTip("Each move by either side counts as one. The suggested move is included.")
        self.prediction_seconds=QDoubleSpinBox();self.prediction_seconds.setRange(.1,60);self.prediction_seconds.setValue(3);self.prediction_seconds.setSingleStep(.1);self.prediction_seconds.setSuffix(' s');self.prediction_seconds.setKeyboardTracking(False)
        self.prediction_seconds.setToolTip("Time allowed for extra moves after the initial suggestion. A model prediction already in progress can finish after this budget.")
        prediction_form.addRow('Predicted line length',self.prediction_plies);prediction_form.addRow('Reply time budget',self.prediction_seconds)
        color = QColor(self.settings.get("lookahead_arrow_color", "#c7a5ff"))
        self.lookahead_color = ArrowColorButton(color.name() if color.isValid() else "#c7a5ff", "Look ahead arrow color")
        self.lookahead_color.color_changed.connect(self.change_lookahead_style)
        prediction_form.addRow("Arrow color", self.lookahead_color)
        self.lookahead_my_numbers = QCheckBox("Number only my moves")
        self.lookahead_my_numbers.setToolTip("Number the moves for the color at the bottom. Opponent replies still appear as arrows.")
        self.lookahead_my_numbers.toggled.connect(self.change_lookahead_style)
        prediction_form.addRow(self.lookahead_my_numbers)
        eng.addWidget(self.prediction_group)
        for field in (self.prediction_plies, self.prediction_seconds):
            field.valueChanged.connect(self.prediction_controls_changed)
        refresh_note=QLabel("Screen refresh: 45 ms target.")
        refresh_note.setWordWrap(True)
        self.engine_refresh_note=refresh_note
        eng.addWidget(refresh_note)
        self.mode.currentTextChanged.connect(self.mode_changed)
        note = QLabel("Search limits explained in Help.")
        note.setWordWrap(True)
        self.engine_search_note=note
        eng.addWidget(note)
        eng.addWidget(evaluation_box)
        self.engine_summary=QLabel();self.engine_summary.setWordWrap(True)
        self.engine_summary.setStyleSheet("background:#29203a;border-radius:6px;padding:10px;color:#d0bafa;")
        eng.addWidget(QLabel("Configuration"));eng.addWidget(self.engine_summary)
        self._button("Copy configuration",lambda:self.copy_text(engine_config.configuration(self)),eng)
        self.engine_files_toggle=self._button("Engine files ▸",lambda enabled:self.engine_files.setVisible(enabled),eng,True)
        self.engine_files_toggle.toggled.connect(lambda checked:self.engine_files_toggle.setText("Engine files ▾" if checked else "Engine files ▸"))
        self.engine_files.hide();eng.addWidget(self.engine_files)
        compare=QGroupBox("Engine comparison");compare_form=QFormLayout(compare);compare_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.compare_a=QComboBox();self.compare_a.addItems(engine_config.COMPARE_NAMES)
        self.compare_b=QComboBox();self.compare_b.addItems(engine_config.COMPARE_NAMES);self.compare_b.setCurrentIndex(2)
        self.compare_c=QComboBox();self.compare_c.addItems(["None"]+engine_config.COMPARE_NAMES)
        compare_form.addRow("Engine A",self.compare_a);compare_form.addRow("Engine B",self.compare_b);compare_form.addRow("Engine C",self.compare_c)
        compare_button=QPushButton("Compare engines…");compare_button.clicked.connect(self.open_engine_comparison);compare_form.addRow(compare_button)
        self.compare_toggle=self._button("Compare engines ▸",lambda enabled:compare.setVisible(enabled),eng,True);self.compare_toggle.toggled.connect(lambda enabled:self.compare_toggle.setText("Compare engines ▾" if enabled else "Compare engines ▸"));compare.hide();eng.addWidget(compare)
        self._button("Save now", self.save, eng)
        for field in (self.engine_kind,self.strength_mode,self.playing_style,self.compare_a,self.compare_b,self.compare_c):
            field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);field.setMinimumContentsLength(8)
        for field in (self.engine_kind,self.strength_mode,self.playing_style):field.currentIndexChanged.connect(self.engine_configuration_changed)
        for field in (self.engine_skill,self.engine_elo,self.human_elo):field.valueChanged.connect(self.engine_configuration_changed)
        self.custom_engine.editingFinished.connect(self.engine_configuration_changed)
        eng.addStretch()
        self.engine_settings_page = self._scroll(engine)
        tabs.addTab(self.engine_settings_page, "Engine")
        keys = QWidget()
        key_layout = QVBoxLayout(keys)
        self.global_keys = QCheckBox("Global shortcuts")
        self.global_keys.toggled.connect(self.enable_hotkeys)
        key_layout.addWidget(self.global_keys)
        self.key_fields = {}
        key_form = QFormLayout()
        names = {"suggest": "Suggest", "move": "Play best", "watch": "Auto suggest", "scan": "Find board", "stop": "Stop", "arrows":"Toggle arrows", "previous":"Previous position", "next":"Next position", "live":"Resume live"}
        for action, default in DEFAULT_KEYS.items():
            field = QLineEdit(default)
            self.key_fields[action] = field
            key_form.addRow(names[action], field)
        key_layout.addLayout(key_form)
        self._button("Apply keybinds", self.apply_keys, key_layout)
        key_note = QLabel("Example: <ctrl>+<alt>+s. Escape stops.")
        key_note.setWordWrap(True)
        key_layout.addWidget(key_note)
        key_layout.addStretch()
        tabs.addTab(self._scroll(keys), "Keys")
        display = QWidget()
        display_layout = QVBoxLayout(display)
        self.overlay_enabled = QCheckBox("Screen arrows")
        self.overlay_enabled.hide()  # The board toolbar owns the visible Screen arrows control.
        self.overlay_enabled.setToolTip("Show arrows on the scanned board and in connected browser tabs.")
        self.arrow_labels = QCheckBox("Rank labels")
        self.show_white = QCheckBox("White moves")
        self.show_black = QCheckBox("Black moves")
        self.show_reply = QCheckBox("Opponent reply")
        self.rank_best = QCheckBox("#1 · Best move")
        self.rank_second = QCheckBox("#2 · Alternative")
        self.rank_others = QCheckBox("#3 and more")
        for field in (self.rank_second, self.rank_others):
            field.setToolTip("Increase Suggestions on the board toolbar and Moves to draw here to use this filter.")
        for field in (self.overlay_enabled,self.show_white,self.show_black,self.show_reply,self.rank_best,self.rank_second,self.rank_others):
            field.setChecked(field is not self.rank_others)
            if field is not self.overlay_enabled:
                display_layout.addWidget(field)
            field.toggled.connect(self.visual_settings_changed)
        display_layout.addWidget(self.arrow_labels)
        self.arrow_labels.toggled.connect(self.visual_settings_changed)
        visual_form=QFormLayout()
        self.arrow_count=QSpinBox()
        self.arrow_count.setRange(1,10)
        self.arrow_count.setValue(2)
        self.arrow_count.valueChanged.connect(self.visual_settings_changed)
        visual_form.addRow("Moves to draw",self.arrow_count)
        self.overlap_arrow_button = ArrowColorButton(self.overlap_color, "Arrow overlap color")
        self.overlap_arrow_button.setToolTip("Choose the color where two arrows overlap.")
        self.overlap_arrow_button.color_changed.connect(self.change_overlap_color)
        visual_form.addRow("Overlap color", self.overlap_arrow_button)
        display_layout.addLayout(visual_form)
        note=QLabel("The #2 and #3 filters require enough suggestions and arrows. Arrows let clicks through.")
        note.setWordWrap(True)
        display_layout.addWidget(note)
        display_layout.addStretch()
        self.threats_enabled=QCheckBox('Threat highlights');self.threat_attacks=QCheckBox('Show attacked squares');self.threat_mates=QCheckBox('Show mate-in-one targets');self.threat_mates.setChecked(True)
        for field in (self.threats_enabled,self.threat_attacks,self.threat_mates):field.toggled.connect(self.visual_settings_changed);display_layout.insertWidget(0,field)
        self.threat_refresh = QSpinBox()
        self.threat_refresh.setRange(50, 2000)
        self.threat_refresh.setSuffix(" ms")
        self.threat_refresh.setSingleStep(50)
        self.threat_refresh.setValue(150)
        self.threat_refresh.setToolTip("Minimum time between new threat checks.")
        self.threat_refresh.valueChanged.connect(self.queue_autosave)
        self.threat_colors = {}
        color_form = QFormLayout()
        color_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        color_form.addRow("Threat refresh interval", self.threat_refresh)
        for key, label in (("attack", "Attacked square"), ("hanging", "Material at risk"),
                           ("multiple", "Multiple attackers"), ("mate", "Mate in one")):
            button = ArrowColorButton(DEFAULT_COLORS[key], label)
            button.color_changed.connect(self.threat_style_changed)
            self.threat_colors[key] = button
            color_form.addRow(label, button)

        self.dashed_reply=QCheckBox("Dashed reply");self.dashed_reply.setChecked(False)
        self.dashed_reply.setToolTip("Cyan shows the opponent reply AFTER your suggested move. Turn this on for a dashed shaft.")
        self.dashed_reply.toggled.connect(self.visual_settings_changed);display_layout.insertWidget(0,self.dashed_reply)
        legend=QLabel("Gold: best · Blue: alternative\nCyan: reply after the best move");legend.setWordWrap(True);display_layout.insertWidget(1,legend)
        move_sections=[('Recommendations',(self.show_white,self.show_black,self.show_reply,self.rank_best,self.rank_second,self.rank_others,self.arrow_labels,self.dashed_reply)),('Threats',(self.threats_enabled,self.threat_attacks,self.threat_mates))]
        for title,fields in move_sections:
            group=QGroupBox(title);column=QVBoxLayout(group);column.setSpacing(8)
            for field in fields:display_layout.removeWidget(field);column.addWidget(field)
            if title == 'Threats':
                column.addLayout(color_form)
            display_layout.insertWidget(0 if title=='Recommendations' else 1,group)
        self.threats_enabled.toggled.connect(self.threats_toggled)
        self.threats_enabled.toggled.connect(lambda enabled:(self.threat_attacks.setEnabled(enabled),self.threat_mates.setEnabled(enabled)))
        self.threat_attacks.setEnabled(False);self.threat_mates.setEnabled(False)
        tabs.addTab(self._scroll(display),"Arrows")
        phone_page=QWidget();phone_layout=QVBoxLayout(phone_page)
        title=QLabel("Phone companion");title.setStyleSheet("font-size:23px;font-weight:600;color:#d0bafa;")
        phone_layout.addWidget(title)
        intro=QLabel("View boards and settings on your phone.")
        intro.setWordWrap(True);phone_layout.addWidget(intro)
        self.phone_port=QSpinBox();self.phone_port.setRange(1024,65535);self.phone_port.setValue(8789)
        phone_form=QFormLayout();phone_form.addRow("Connection port",self.phone_port);phone_layout.addLayout(phone_form)
        self.phone_button=self._button("Enable phone companion",self.toggle_phone,phone_layout,True)
        self.phone_address=QLineEdit();self.phone_address.setReadOnly(True);self.phone_address.setPlaceholderText("Enable to show your computer address")
        phone_layout.addWidget(QLabel("Computer address"));phone_layout.addWidget(self.phone_address)
        self._button("Copy address",lambda:self.copy_text(self.phone_address.text()),phone_layout)
        self.phone_code=QLineEdit();self.phone_code.setReadOnly(True);self.phone_code.setPlaceholderText("Pairing code")
        self.phone_code.setStyleSheet("font-size:25px;font-weight:700;color:#d0bafa;")
        phone_layout.addWidget(QLabel("Pairing code"));phone_layout.addWidget(self.phone_code)
        self.phone_connection_status=QLabel("Companion is off");self.phone_connection_status.setWordWrap(True);phone_layout.addWidget(self.phone_connection_status)
        instructions=QLabel("Same Wi-Fi → open the phone app → enter this address and code. More in Help.")
        instructions.setWordWrap(True);phone_layout.addWidget(instructions)
        self.phone_auto=QCheckBox("Start with BoardLens")
        phone_layout.addWidget(self.phone_auto);phone_layout.addStretch()
        tabs.addTab(self._scroll(phone_page),"Phone")
        for index,tip in enumerate(('Board input and app updates','Analysis engine, limits and presets','Keyboard shortcuts','Arrows and threat highlights','Phone and tablet connection')):tabs.setTabToolTip(index,tip)
        self.local_shortcuts=[]
        QShortcut(QKeySequence("Escape"), self).activated.connect(self.stop)
        middle = QWidget()
        middle.setObjectName("boardPanel")
        self.board_panel = middle
        mid = QVBoxLayout(middle)
        mid.setContentsMargins(16, 12, 16, 12)
        self.position_label = QLabel("White to move")
        position_header=QHBoxLayout()
        self.position_label.setStyleSheet("font-size:16px;font-weight:600;")
        position_header.addWidget(self.position_label,1)
        self.player_label.setStyleSheet("font-size:13px;color:#c6bed9;")
        position_header.addWidget(self.player_label)
        mid.addLayout(position_header)
        self.opening_label = QLabel()
        self.opening_label.setWordWrap(True)
        self.opening_label.setStyleSheet("color:#d0bafa")
        mid.addWidget(self.opening_label)
        self.local_turn_row = QWidget()
        turn_layout = QHBoxLayout(self.local_turn_row)
        turn_layout.setContentsMargins(0, 0, 0, 0)
        turn_layout.addWidget(QLabel("Side to move"))
        self.local_turn = QComboBox()
        self.local_turn.setAccessibleName("Side to move on this board")
        self.local_turn.addItems(["White", "Black"])
        self.local_turn.setToolTip("Changing the side starts a new line from the displayed position.")
        self.local_turn.currentIndexChanged.connect(self.set_local_turn)
        turn_layout.addWidget(self.local_turn, 1)
        mid.addWidget(self.local_turn_row)
        self.board_stack=QStackedWidget()
        self.eval_bar = EvalBar()
        self.board_view = BoardView()
        self.board_view.square_clicked.connect(self.practice_click)
        self.board_area=BoardArea(self.board_view,self.eval_bar)
        self.board_area.setMinimumHeight(0)
        self.board_stack.addWidget(self.board_area)
        self.empty_panel=QWidget()
        empty=QVBoxLayout(self.empty_panel);empty.setContentsMargins(28,24,28,24)
        empty.addStretch()
        self.empty_title=QLabel("Looking for a chessboard")
        self.empty_title.setWordWrap(True)
        self.empty_title.setStyleSheet("font-size:24px;font-weight:600;color:#d0bafa;")
        self.empty_detail=QLabel()
        self.empty_detail.setWordWrap(True)
        self.empty_detail.setStyleSheet("font-size:16px;color:#c6bed9;")
        empty.addWidget(self.empty_title);empty.addSpacing(12);empty.addWidget(self.empty_detail)
        empty.addSpacing(16)
        self.empty_scan_button=self._button("Scan now",self.scan_or_open,empty)
        empty.addStretch()
        self.board_stack.addWidget(self.empty_panel)
        mid.addWidget(self.board_stack,1)
        self.lookahead_button = self._button("Look ahead…", self.open_lookahead_settings, options)
        self.lookahead_button.setToolTip("Set the predicted line length, reply time, arrow color, and numbering.")
        self.lookahead_dialog = QDialog(self)
        self.lookahead_dialog.setWindowTitle("Look ahead")
        lookahead_layout = QVBoxLayout(self.lookahead_dialog)
        self._button("Done", self.lookahead_dialog.accept, lookahead_layout)
        self.lookahead_dialog.finished.connect(self.restore_lookahead_controls)
        for index in range(options.count()):
            options.setStretch(index, 1)
        self.predicted_line = QLabel()
        self.predicted_line.setWordWrap(True)
        self.predicted_line.setWordWrap(True)
        self.predicted_line.setStyleSheet("font-size:13px;color:#d5c4ed;")
        self.predicted_line.setToolTip("The first move is a current suggestion. Each following entry is a predicted reply or response.")
        self.predicted_line.hide()
        mid.addWidget(self.predicted_line)
        self.board_summary = QWidget()
        summary = QVBoxLayout(self.board_summary)
        summary.setContentsMargins(0, 0, 0, 0)
        summary.setSpacing(3)
        mid.addWidget(self.board_summary)
        self.simple_label=QLabel("Best move — waiting for analysis")
        self.simple_label.setWordWrap(True)
        self.simple_label.setStyleSheet("font-size:19px;font-weight:600;color:#e6d7fe;")
        summary.addWidget(self.simple_label)
        self.reply_label=QLabel("")
        self.reply_label.setWordWrap(True)
        summary.addWidget(self.reply_label)
        history=QHBoxLayout()
        self.previous_button=self._button("Previous", self.history_previous, history)
        self.next_button=self._button("Next", self.history_next, history)
        self.resume_button=self._button("Resume live", self.resume_live, history)
        self.compact_moves = self._button("Moves", self.open_moves, history)
        self.compact_advantage = self._button("Advantage", self.show_move_advantage, history)
        self.review_button = self._button("Review game", lambda: self.open_game_review(), history)
        self.position_button = self._button("Position…", lambda: self.position_dialog.exec(), history)
        mid.addLayout(history)
        self.eval_label = QLabel("Evaluation —")
        self.eval_label.setWordWrap(True)
        summary_footer = QHBoxLayout()
        summary_footer.addWidget(self.eval_label, 1)
        self._button("Coach", self.show_coach, summary_footer)
        summary.addLayout(summary_footer)
        self.fen = QLineEdit(chess.STARTING_FEN)
        self.fen.setPlaceholderText("Paste a full FEN")
        self.fen.setToolTip("FEN records pieces, turn, castling, en passant, and move counters.")
        self.fen_panel = QWidget()
        fen_layout = QVBoxLayout(self.fen_panel)
        fen_layout.setContentsMargins(0,0,0,0)
        fen_layout.addWidget(self.fen)
        pos_buttons = QHBoxLayout()
        self._button("Load FEN", self.load_fen, pos_buttons)
        self._button("Copy FEN", self.copy_fen, pos_buttons)
        self._button("New game", self.new_game, pos_buttons)
        self._button("Undo", self.undo, pos_buttons)
        pos_buttons.addWidget(self.move_button)
        fen_layout.addLayout(pos_buttons)
        self.position_dialog = QDialog(self)
        self.position_dialog.setWindowTitle("BoardLens · Practice position")
        self.position_dialog.resize(635, 160)
        position_controls = QVBoxLayout(self.position_dialog)
        position_controls.addWidget(self.fen_panel)
        self._button("Done", self.position_dialog.accept, position_controls)
        split.addWidget(middle)
        right = QWidget()
        right.setObjectName("analysisPanel")
        self.analysis_panel = right
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(15, 12, 15, 12)
        self.lines = QTextBrowser()
        self.lines.setOpenExternalLinks(True)
        self.lines.setObjectName("analysisDocument")
        self.lines.setStyleSheet("font-size:17px;")
        self.lines.setMinimumSize(300,300)
        self.lines.document().setDefaultFont(QFont(QApplication.font().family(),13))
        self.lines.document().setDefaultStyleSheet(ANALYSIS_STYLE)
        self.lines.setLineWrapMode(QTextBrowser.LineWrapMode.WidgetWidth)
        self.lines.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.analysis_tabs = QTabWidget()
        self.analysis_tabs.setObjectName("boardAnalysisTabs")
        self.analysis_tabs.setUsesScrollButtons(False)
        self.analysis_tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.analysis_tabs.addTab(self.lines, "Analysis")
        moves_page = QWidget()
        moves_layout = QVBoxLayout(moves_page)
        self.moves_opening = QLabel()
        self.moves_opening.setWordWrap(True)
        moves_layout.addWidget(self.moves_opening)
        self.moves_log = QTextBrowser()
        self.moves_log.setAccessibleName("Played moves")
        self.moves_log.setOpenLinks(False)
        self.moves_log.anchorClicked.connect(self.review_move_link)
        moves_layout.addWidget(self.moves_log, 1)
        self.analysis_tabs.addTab(moves_page, "Moves")
        from .move_advantage import MoveAdvantage
        self.move_advantage = MoveAdvantage(self)
        self.advantage_engine = self.move_advantage.engine
        self.advantage_count = self.move_advantage.count
        self.advantage_mode = self.move_advantage.mode
        self.advantage_seconds = self.move_advantage.seconds
        self.advantage_depth = self.move_advantage.depth
        self.advantage_gain_arrows = self.move_advantage.show_scores
        self.advantage_positive_only = self.move_advantage.positive_only
        self.analysis_tabs.addTab(self.move_advantage, "Move advantage")
        self.coach_search = CoachAnalysis(self)
        self.coach_search.changed.connect(self.refresh_coach)
        self.browser_coaches = {}
        self.coach = CoachPane(self.suggest_coach, self.open_coach_settings)
        self.coach.preview_changed.connect(self.repaint_board_visuals)
        self.analysis_tabs.addTab(self.coach, "Coach")
        self.analysis_tabs.currentChanged.connect(self.refresh_coach)
        self.board_stack.currentChanged.connect(self.refresh_coach)
        self.settings_page = QWidget()
        settings_page_layout = QVBoxLayout(self.settings_page)
        settings_page_layout.setContentsMargins(20, 12, 20, 8)
        settings_page_layout.setSpacing(12)
        settings_header = QHBoxLayout()
        title = QLabel("Settings")
        title.setObjectName("workspaceTitle")
        settings_header.addWidget(title)
        settings_header.addStretch()
        self.settings_back = self._button("Back to board", lambda: self.workspace_stack.setCurrentIndex(0), settings_header)
        settings_page_layout.addLayout(settings_header)
        self.analysis_tabs.currentChanged.connect(self.refresh_move_log)
        right_layout.addWidget(self.analysis_tabs, 1)
        self.capture_label = QLabel("",right)
        self.capture_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.capture_label.setFixedHeight(150)
        self.capture_label.hide()
        split.addWidget(right)
        split.setSizes([680,420])
        layout.removeWidget(split)
        self.workspace_stack=QStackedWidget()
        self.workspace_stack.addWidget(split)
        self.workspace_stack.addWidget(self.multi.scroll)
        self.full_analysis_page=QWidget()
        full_layout=QVBoxLayout(self.full_analysis_page)
        full_header=QHBoxLayout()
        self._button("Back to boards",self.close_full_analysis,full_header)
        full_header.addStretch()
        self._button("Text −",lambda:self.resize_analysis_text(-1),full_header)
        self._button("Text +",lambda:self.resize_analysis_text(1),full_header)
        full_layout.addLayout(full_header)
        self.full_analysis_browser=QTextBrowser()
        self.full_analysis_browser.setStyleSheet("font-size:16px;")
        self.full_analysis_browser.document().setDefaultFont(QFont(QApplication.font().family(),13))
        self.full_analysis_browser.document().setDefaultStyleSheet(ANALYSIS_STYLE)
        self.full_analysis_browser.setLineWrapMode(QTextBrowser.LineWrapMode.WidgetWidth)
        self.full_analysis_browser.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        full_layout.addWidget(self.full_analysis_browser,1)
        self.workspace_stack.addWidget(self.full_analysis_page)
        self.workspace_stack.addWidget(self.settings_page)
        self.workspace_stack.currentChanged.connect(self.update_workspace_navigation)
        views = QWidget()
        self.board_navigation = views
        nav = QHBoxLayout(views)
        nav.setContentsMargins(0, 0, 0, 0)
        self.boards_button = self._button("All boards", lambda: self.show_all_boards(True), nav, True)
        self.boards_button.setToolTip("Show all detected boards together.")
        self.focus_button = self._button("Focus board", lambda: self.show_all_boards(False), nav, True)
        nav.addStretch()
        views.hide()
        layout.addWidget(views)
        layout.addWidget(self.workspace_stack, 1)
        self.update_history_controls()
        self.status_label = QLabel()
        self.status_label.setObjectName("status")
        self.status_label.setWordWrap(True)
        self.status_label.setMaximumHeight(80)
        layout.addWidget(self.status_label)
        self.copy_notice=QLabel('',self.centralWidget());self.copy_notice.setStyleSheet('background:#d5c2ff;color:#211338;border:1px solid #d6c3ff;border-radius:8px;padding:10px 16px;font-weight:600;');self.copy_notice.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents);self.copy_notice.hide()
        self.copy_notice_timer=QTimer(self);self.copy_notice_timer.setSingleShot(True);self.copy_notice_timer.setInterval(2200);self.copy_notice_timer.timeout.connect(self.copy_notice.hide)
        self.toggle_compact(False)
        self.update_workspace_navigation(0)

    @staticmethod
    def _scroll(widget):
        return ResponsiveScrollArea(widget)

    @property
    def white_bottom(self):
        return self._white_bottom if self.orientation.currentIndex() == 0 else self.orientation.currentIndex() == 1

    @property
    def practice(self):
        return self.source.currentIndex() == 0

    @property
    def editable_position(self):
        return self.practice or (self.source.currentIndex() == 2 and self._screenshot_position is not None)

    def status(self, message):
        if not self.closing:
            if getattr(getattr(self, 'permissions', None), 'blocked', False) and self.source.currentIndex() == 1:
                message = self.permissions.reason + ' permission required · screen reading is paused'
            self.status_label.setText(message)

    def native_access_changed(self,enabled):
        if not enabled or sys.platform!='darwin' or os.environ.get('BOARDLENS_TEST_MODE'):return
        try:
            from .native_chess import accessibility_allowed
            self._native_access_ok=accessibility_allowed()
            if not self._native_access_ok and self._ready:self.status('Local 3D reading needs Accessibility. Open Board → App → Permissions.')
        except Exception as exc:self.status('Could not check local 3D access: '+str(exc))

    def update_foreground(self,kind=None):
        self._native_enabled=self.native_reader_button.isChecked()
        if not self.browser_reader and not self._native_enabled and not self.target_lock.active:return
        route=kind or foreground_kind()
        if route=='self':route=self._last_external_route or self._scan_route or 'browser'
        else:self._last_external_route=route
        if self.target_lock.active:
            route = self.target_lock.route
        elif (route == 'other' and self._scan_route in (None, 'browser') and self.browser_reader
              and self.browser_reader.reads(background_only=True)):
            route = 'browser'
        if self._scan_route is not None and route!=self._scan_route:
            self.live_worker.cancel();self._live_token+=1;self._scan_busy=False
            self._capture_retry_at=0.
            self.region=None;self._last_read=None;self._screen_confirmed=False;self._position_locked=False
            self._stable_key=None;self._stable_frames=0;self._force_full_scan=True;self._lost_frames=0
            self.multi.reset(keep_browser=True);self.invalidate(release_move=True)
            self.status('App changed · finding its board…')
        self._scan_route=route

    def direct_reads(self):
        if self.target_lock.active and not self.target_lock.target.get('source'):return []
        reads=self.browser_reader.reads() if self.browser_reader and self._scan_route=='browser' else []
        if self._native_enabled and self._scan_route=='native':
            reads+=self.native_reader.reads()
            if not reads and self.native_reader.status.startswith('Enable macOS Accessibility'):raise ValueError(self.native_reader.status)
        if self.target_lock.active:
            reads=self.target_lock.filter(reads)
            if not reads:raise ValueError('Locked board unavailable.')
        if not reads and self.browser_reader and self._scan_route == 'browser' and self.browser_reader.suppress_screen_fallback():
            # The focused home feed has thumbnails, rather than an active board.
            return ()
        return reads

    def background_reads(self):
        reader = self.browser_reader
        if reader and self._scan_route != 'browser' and not self.target_lock.active:
            return reader.reads(background_only=True)
        return []

    def toggle_browser_reader(self,enabled):
        if self.browser_reader:
            self.browser_reader.publish({})
            self.browser_reader.close();self.browser_reader=None
        if enabled:
            try:
                from .direct_boards import BrowserReader
                self.browser_reader=BrowserReader();self.browser_reader_key.setText(self.browser_reader.token)
            except OSError as exc:
                self.browser_reader_button.setChecked(False);self.status("Could not start browser reader: "+str(exc));return
        else:self.browser_reader_key.clear()
        self.connection_hint.setText("Browser extension preferred · screen scan is the fallback" if enabled else "Screen scan · no extension needed")
        if not self._ready:return
        if enabled:self.readers_toggle.setChecked(True)
        # Changing readers releases stale observations and arrows, without
        # starting a stopped scanner or cancelling the local 3D reader.
        if self.target_lock.active and self.target_lock.route=='browser':
            self.lock_target.setChecked(False)
        self._live_token+=1;self.live_worker.cancel();self._scan_busy=False;self._scan_again=False
        self.region=None;self._last_read=None;self._last_read_at=0.;self._screen_confirmed=False
        self._stable_key=None;self._stable_frames=0;self._position_locked=False;self._lost_frames=0;self._force_full_scan=True
        self.multi.reset();self.invalidate(release_move=True)
        if self.source.currentIndex()==1:
            self.show_empty_board("Reading with browser extension…" if enabled else "Reading from screen…")
            if self._monitoring:QTimer.singleShot(0,self.request_scan)
        self.queue_autosave()
        self.status("Browser extension enabled · connected 2D/3D boards take priority; screen scan is the fallback." if enabled else "Browser extension off · using normal screen scanning.")

    def reader_setup(self):
        from .browser_setup import BrowserSetup
        dialog = BrowserSetup(self)
        dialog.exec()

    def coach_snapshot(self, board, result, assessment, may_show, *, white_bottom=None):
        moves = []
        if may_show and result and result["fen"] == board.fen():
            count = len(result["lines"])
            if white_bottom is None:
                count = 1 if self.stick_to_move.isChecked() else min(5, self.multipv.value())
            for rank, line in enumerate(result["lines"][:count], 1):
                if white_bottom is None and not self.visible_rank(rank):
                    continue
                move = {key: line.get(key, "") for key in ("san", "score", "description", "insights", "reply_simple")}
                if white_bottom is not None:
                    piece = board.piece_at(chess.Move.from_uci(line["move"]).from_square)
                    preferences = self.coach_search.preferences
                    length = preferences["prediction_plies"] if preferences['show_reply'] else 1
                    variation = line.get("pv_moves", ())[:length]
                    continuation = describe_continuation(board, variation)["pv"] if len(variation) > 2 else ""
                    short = prediction_status(line) if length > 1 else ''
                    move.update(rank=rank, piece=piece.symbol() if piece else "", continuation=continuation,
                                uci=line["move"], reply_uci=line.get("reply_move", "") if length > 1 else "",
                                reply_status="")
                    move['continuation'] = ' · '.join(filter(None,(continuation, short)))
                    if length == 1:
                        move["reply_simple"] = ""
                    elif not move["reply_simple"]:
                        move["reply_status"] = line.get("reply_status") or (
                            "Looking for a reply…" if result.get("provisional") else "Reply unavailable")
                    move["score"] = (evaluation_text(line.get("cp"), line.get("mate"), line.get("white_share"),
                                                    white_bottom=white_bottom) if preferences['show_evaluation'] else '')
                moves.append(move)
        score = assessment.get("score", "")
        if white_bottom is not None:
            score = evaluation_text(assessment.get("cp"), assessment.get("mate"), assessment.get("white_share"),
                                    white_bottom=white_bottom) if self.coach_search.preferences['show_evaluation'] else ''
        return {
            "side": "White" if board.turn else "Black",
            "engine": result.get("engine", "") if moves else "",
            "score": score,
            "evaluator": assessment.get("provider", ""),
            "moves": moves,
            "waiting_for_turn": not may_show,
        }

    def open_coach_settings(self):
        dialog = CoachSettings(self, self.coach_search.preferences)
        if dialog.exec():
            preferences = dialog.preferences()
            if preferences != self.coach_search.preferences:
                self.coach_search.preferences = preferences
                self.suggest_coach()
                self.queue_autosave()
        dialog.deleteLater()

    def suggest_coach(self):
        self.coach_search.follow = True
        self.coach_search.clear()
        if self.source.currentIndex() == 1 and not self._screen_confirmed and not self._reviewing:
            self.start_live(compact=True)
        self.refresh_coach()

    def refresh_coach(self, *_):
        if not self._ready or self.closing:
            return
        search = self.coach_search
        if (self.analysis_tabs.currentWidget() is not self.coach or self._compact
                or self.workspace_stack.currentIndex() != 0):
            self.coach.clear_preview()
            if search.key is not None:
                search.clear()
            return
        board_unavailable = (self.source.currentIndex() == 1 and self._monitoring
                             and not self._screen_confirmed)
        has_confirmed_position = self._position_locked and self._last_read is not None and self._turn_known
        if self.board_stack.currentIndex() != 0 or (board_unavailable and not has_confirmed_position):
            search.clear()
            detail = ("Open a screenshot that shows the whole chessboard." if self.source.currentIndex() == 2
                      else "Keep the whole chessboard visible so Coach can read the position.")
            self.coach.set_guidance(None, title="Waiting for a board", status=detail)
            return
        if self.source.currentIndex() == 1 and not self._reviewing and not self._turn_known:
            search.clear()
            self.coach.set_guidance(None, title="Confirm the turn", status="Choose White or Black in Board settings.")
            return
        board = self.tracker.board
        fen = board.fen()
        if self.game_ended or board.is_game_over():
            search.clear()
            self.coach.set_guidance(fen, title="Game over", status="Open another position to see suggestions.")
            return
        may_show = self.allowed_colors()[0]
        if may_show and (search.follow or self._monitoring and self.live_button.isChecked()):
            search.request(board)
        elif search.key is not None:
            search.clear()
        result = search.result
        assessment = dict(result.get("evaluation", result["lines"][0]), provider=result["engine"]) if result else {}
        snapshot = self.coach_snapshot(board, result, assessment, may_show, white_bottom=self.white_bottom)
        snapshot["position_summary"] = assessment.get("advantage", "")
        if not snapshot["engine"]:
            snapshot["engine"] = engine_library.BY_ID[search.preferences["engine_id"]].label
        status = ""
        can_suggest = False
        if snapshot["waiting_for_turn"]:
            status = "Waiting for your side to move." if self.only_my_color.isChecked() else "Suggestions for this side are hidden."
        elif search.error:
            status = search.error
            can_suggest = True
        elif search.job and not result:
            status = "Looking for moves in this position…"
        elif result and result.get("continuation_pending"):
            status = "Calculating replies…"
        elif result and result.get("provisional"):
            status = "Refining suggestions…"
        elif not result:
            status = "See what you could play next and why it helps."
            can_suggest = True
        if board_unavailable:
            status = "Showing the last confirmed position." + (f" {status}" if status else "")
        move_type = "Human predictions" if result and result.get("evaluation_kind") == "human-game outcome estimate" else ""
        self.coach.set_guidance(fen, snapshot, status=status, perspective="White" if self.white_bottom else "Black",
                                move_type=move_type, can_suggest=can_suggest)

    def publish_reader_hints(self):
        self.browser_reader_status.setText(self.browser_reader.connection_status().replace('Reader','Browser connection') if self.browser_reader else 'Browser connection off')
        if self.native_reader_button.isChecked():
            current=getattr(self._last_read,'source_id','') or ''
            native_status='Connected · local 3D chess board found' if current.startswith('native:') and self._screen_confirmed else ('Accessibility permission needed · see Help' if getattr(self,'_native_access_ok',None) is False else 'Ready · switch to your local 3D chess board')
            self.native_connection_status.setText(native_status)
        if not self.browser_reader:
            self.prune_browser_coaches(set())
            return
        hints={}
        requested=set()
        sources=[(self._last_read,self.tracker,self.board_view.arrows,self.board_view.marks,self._screen_confirmed and self._turn_known,self.result)]
        sources += [(state.read,state.tracker,state.card.view.arrows,state.card.view.marks,
                     state.confirmed and state.known and not state.paused,state.result) for state in self.multi.states]
        if self._monitoring and not self._reviewing and not self.game_ended:
            for read,tracker,arrows,marks,confirmed,result in sources:
                if read and tracker and confirmed and getattr(read,'source_id','').startswith('browser:'):
                    board = tracker.board
                    assessment = self.evaluations.score(board, result)
                    may_show = self.show_white.isChecked() if board.turn else self.show_black.isChecked()
                    if self.only_my_color.isChecked():
                        may_show = board.turn == read.white_bottom
                    count = getattr(read,'coach_moves',None)
                    if count and may_show and not board.is_game_over():
                        requested.add(read.source_id)
                        search = self.browser_coaches.get(read.source_id)
                        if search is None:
                            search = CoachAnalysis(self,self.multi.searches)
                            self.browser_coaches[read.source_id] = search
                        search.preferences = self.coach_search.preferences
                        search.request(board,count)
                        guidance = search.result
                        coach_score = dict(guidance.get('evaluation',guidance['lines'][0]),provider=guidance['engine']) if guidance else {}
                        coach = self.coach_snapshot(board,guidance,coach_score,may_show,white_bottom=read.white_bottom)
                    else:
                        coach = self.coach_snapshot(board,result,assessment,may_show)
                    browser_evaluation = None
                    if self.browser_eval_enabled.isChecked():
                        browser_score = evaluation_text(assessment['cp'], assessment['mate'], assessment.get('white_share'),
                                                        white_bottom=read.white_bottom)
                        browser_evaluation = dict(assessment, score=browser_score,
                                                  perspective='White' if read.white_bottom else 'Black')
                    hints[read.source_id]={'coach':coach,'board_id':getattr(read,'game_identity',None),
                        'fen':getattr(read,'visible_fen',None) or getattr(read,'exact_fen',None) or tracker.board.fen(),
                        'arrows':[{'move':a['move'].uci(),'color':a['color'],'engine':a.get('engine'),
                                   'dashed':a.get('dashed',False),'lookahead_ply':a.get('lookahead_ply'),
                                   'lookahead_label':a.get('label',a.get('lookahead_ply'))}
                                  for a in arrows] if self.overlay_enabled.isChecked() else [],
                        'overlap_color':self.overlap_color,
                        'marks':[dict(m,square=chess.square_name(m['square'])) for m in marks] if self.overlay_enabled.isChecked() else [],
                        'evaluation':browser_evaluation}
        live = self._monitoring and not self._reviewing and not self.game_ended
        self.browser_reader.publish(hints,
            evaluation_visible=live and self.browser_eval_enabled.isChecked(),
            arrows_visible=live and self.overlay_enabled.isChecked())
        self.prune_browser_coaches(requested)

    def prune_browser_coaches(self, requested):
        for identity in set(self.browser_coaches)-requested:
            search = self.browser_coaches.pop(identity)
            search.close_engine()
            search.deleteLater()

    def toggle_phone(self,enabled):
        if not enabled:
            self.phone.close();self.phone_button.setText("Enable phone companion")
            self.phone_port.setEnabled(True);self.phone_address.clear();self.phone_code.clear()
            self.phone_connection_status.setText("Companion is off")
            return
        try:
            addresses,code=self.phone.start(self.phone_port.value())
            self.phone_address.setText(addresses[0]);self.phone_address.setCursorPosition(0)
            self.phone_code.setText(code);self.phone_port.setEnabled(False)
            self.phone_button.setText("Disable phone companion")
            self.phone_connection_status.setText("Ready to pair · use the same Wi-Fi")
        except OSError as exc:
            self.phone_button.setChecked(False)
            self.phone_connection_status.setText(f"Could not open the connection: {exc}. Try another port.")

    def open_full_analysis(self):
        self.workspace_stack.setCurrentIndex(2)

    def close_full_analysis(self):
        self.workspace_stack.setCurrentIndex(1 if self.multi.count>1 else 0)

    def resize_analysis_text(self,amount):
        font=self.lines.document().defaultFont()
        size=font.pixelSize() if font.pixelSize()>0 else round(font.pointSizeF()*96/72)
        size=max(14,min(30,size+2*amount))
        for view in (self.lines,self.full_analysis_browser):
            view.setStyleSheet(f"font-size:{size}px;")
            changed=view.document().defaultFont();changed.setPixelSize(size)
            view.document().setDefaultFont(changed)

    def monitor_description(self):
        key=self.monitor.currentData()
        if key=='*':return "all monitors"
        return self.monitor.currentText().split(' · ')[0].split(': ',1)[-1] or "the selected monitor"

    def show_empty_board(self,title="Looking for a chessboard"):
        self.board_stack.setCurrentIndex(1)
        self.board_view.hide();self.eval_bar.hide()
        screenshot = self.source.currentIndex() == 2
        self.empty_scan_button.setText("Open screenshot…" if screenshot else "Scan now")
        if screenshot:
            self.empty_title.setText("Open a board screenshot")
            self.empty_detail.setText("Choose a clear image of the full chessboard to make an editable copy.")
            self.position_label.setText("Screenshot · no imported board")
        else:
            self.empty_title.setText(title)
            self.region_label.setText("No board detected on "+self.monitor_description())
            self.empty_detail.setText(f"Watching {self.monitor_description()}. Open a complete 2D chessboard there, or choose another monitor in Board settings. The board and evaluation will appear after a clear read.")
            self.position_label.setText("Live screen · no confirmed board")
        self.simple_label.clear();self.reply_label.clear()
        self.predicted_line.hide()
        for widget in (self.simple_label,self.reply_label,self.eval_label,self.previous_button,self.next_button,self.resume_button):widget.hide()
        self.arrange_position_controls()
        self.eval_label.setText("Evaluation — waiting for a board")
        self.player_label.setText("Watching: "+self.monitor_description())
        self.player_label.hide()
        self.opening_label.hide()
        self.refresh_move_log()
        self.show_welcome()
        self.move_advantage.refresh()

    def show_board_surface(self):
        self.board_stack.setCurrentIndex(0)
        self.board_view.show();self.eval_bar.show();self.player_label.show()
        for widget in (self.simple_label,self.eval_label,self.previous_button,self.next_button,self.resume_button):widget.show()
        self.reply_label.setVisible(bool(self.reply_label.text()))
        self.arrange_position_controls()
        self.board_area.arrange()

    def show_welcome(self):
        if self.source.currentIndex()==1 and not self._screen_confirmed and not self._reviewing:
            self.set_analysis_html("<h2>Waiting for a board</h2><p>Live analysis appears here after a position is recognized.</p><p>Use <b>Scan now</b> to refresh. Check <b>Monitor to scan</b> in Board settings if the game is on another display.</p>")
        else:
            self.set_analysis_html("<h2>Ready to analyze</h2><p>Press <b>Suggest</b> for the best move, evaluation and continuations.</p><p>Positive scores favor White; negative scores favor Black. <b>Full analysis</b> gives the text the entire workspace.</p>")

    def set_analysis_html(self,markup,fen=None):
        views=(self.lines,self.full_analysis_browser)
        positions=[v.verticalScrollBar().value() for v in views] if fen and getattr(self,'_analysis_fen',None)==fen else [0,0]
        self._analysis_fen=fen
        self._analysis_html=markup
        for view,position in zip(views,positions):
            view.setHtml(markup)
            view.verticalScrollBar().setValue(position)

    def restore(self):
        for name, default in (("seconds", 1.), ("depth", 18), ("multipv", 3), ("threads", 2), ("hash_mb", 128), ("interval", SCREEN_REFRESH_MS)):
            value = self.settings.get(name, default)
            try:
                getattr(self, name).setValue(float(value) if name == "seconds" else int(value))
            except (TypeError, ValueError, OverflowError):
                getattr(self, name).setValue(default)
        saved_mode = self.settings.get("mode", "Time")
        self.mode.setCurrentText(saved_mode if isinstance(saved_mode, str) else "Time")
        self.mode_changed()
        saved_keys = self.settings.get("keys", {})
        if not isinstance(saved_keys, dict):
            saved_keys = {}
        for name, field in self.key_fields.items():
            field.setText(str(saved_keys.get(name, DEFAULT_KEYS[name])))
        for name in ("screen_eval_enabled","browser_eval_enabled","overlay_enabled","arrow_labels","show_white","show_black","show_reply","rank_best","rank_second","rank_others","only_my_color","early_suggestions","stick_to_move","steady_arrows","maia_variation"):
            field=getattr(self,name)
            field.setChecked(bool(self.settings.get(name,field.isChecked())))
        self.arrow_count.setValue(int(self.settings.get("arrow_count",2)))
        self.phone_port.setValue(int(self.settings.get("phone_port",8789)))
        self.phone_auto.setChecked(bool(self.settings.get("phone_auto",False)))
        self.browser_reader_button.setChecked(bool(self.settings.get("browser_reader_enabled",False)))
        self.native_reader_button.setChecked(bool(self.settings.get("native_reader_enabled",False)))
        self.custom_engine.setText(str(self.settings.get('custom_engine','')))
        for name,default in (('engine_kind',0),('playing_style',0),('strength_mode',0),('compare_a',0),('compare_b',2),('compare_c',0)):
            getattr(self,name).setCurrentIndex(int(self.settings.get(name,default)))
        for name,default in (('engine_skill',20),('engine_elo',1500),('human_elo',1500)):
            getattr(self,name).setValue(int(self.settings.get(name,default)))
        self.dashed_reply.setChecked(bool(self.settings.get('dashed_reply',False)))
        self.orientation.setCurrentIndex(0 if self.only_my_color.isChecked() else int(self.settings.get('orientation_index',0)))
        self.turn.setCurrentIndex(int(self.settings.get('turn_index',0)))
        self.screen_settings.restore(self.settings.get('screen_reading',{}))
        self.timer.setInterval(self.screen_settings.interval.value())
        workers = self.settings.get('parallel_boards')
        if type(workers) is int:
            self.parallel_boards.setValue(workers)
        self.always_top.setChecked(bool(self.settings.get('always_top',False)))
        for name,default in (('threats_enabled',False),('threat_attacks',False),('threat_mates',True)):getattr(self,name).setChecked(bool(self.settings.get(name,default)))
        self.threat_refresh.setValue(self.settings.get("threat_refresh_ms", 150))
        threat_colors = self.settings.get("threat_colors", {})
        if isinstance(threat_colors, dict):
            for key, button in self.threat_colors.items():
                color = QColor(threat_colors.get(key, DEFAULT_COLORS[key]))
                if color.isValid():
                    button.set_color(color)
        self.move_advantage.show_scores.setChecked(bool(self.settings.get("advantage_gain_arrows", self.settings.get("advantage_square_scores", True))))
        self.move_advantage.positive_only.setChecked(bool(self.settings.get("advantage_positive_only", False)))
        score_color = QColor(self.settings.get("advantage_gain_color", self.settings.get("advantage_square_color", "#53c6df")))
        if score_color.isValid():
            self.move_advantage.score_color.set_color(score_color)
        saved_target=self.settings.get('target_lock')
        if int(self.settings.get('source_index',1))==1 and self.target_lock.restore(saved_target):
            try:
                region=BoardRegion(**saved_target['region'])
                if region.size>=80:
                    self.target_lock.target=saved_target;self.region=region;self._scan_route=saved_target['route'];self.lock_target.blockSignals(True);self.lock_target.setChecked(True);self.lock_target.blockSignals(False);self.target_status.setText('Locked target · waiting for a read')
            except (TypeError,ValueError):pass
        for name,default in (('eval_seconds',.3),('eval_depth',18),('eval_human_elo',1500),('prediction_plies',3),('prediction_seconds',3.)):getattr(self,name).setValue(self.settings.get(name,default))
        self.eval_engine.setCurrentIndex(max(0,self.eval_engine.findData(self.settings.get('eval_engine_id',0))))
        self.move_advantage.restore_limits(self.settings)
        self.advantage_engine.setCurrentIndex(max(0, self.advantage_engine.findData(self.settings.get("advantage_engine_id", 0))))
        try:
            self.advantage_count.setValue(int(self.settings.get("advantage_count", 0)))
        except (TypeError, ValueError, OverflowError):
            self.advantage_count.setValue(0)
        self.predict_continuations.setChecked(bool(self.settings.get('predict_continuations',True)))
        self.lookahead_my_numbers.setChecked(bool(self.settings.get('lookahead_my_numbers', False)))
        self.refresh_engine_selectors()
        self.engine_configuration_changed();self.evaluation_settings_changed();self.prediction_controls_changed()
        self.preset_combo.blockSignals(True);self.preset_combo.setCurrentIndex(max(0,self.preset_combo.findData(self.settings.get('active_preset'))));self.preset_combo.blockSignals(False)
        self.source_controls()
        if not os.environ.get('BOARDLENS_TEST_MODE'):
            self.toggle_compact(bool(self.settings.get('compact',False)))
            geometry=self.settings.get('window_geometry')
            if isinstance(geometry,list) and len(geometry)==4 and all(isinstance(v,int) for v in geometry):
                from PySide6.QtCore import QRect
                rectangle=QRect(*geometry)
                if any(screen.availableGeometry().intersects(rectangle) for screen in QGuiApplication.screens()):
                    # Old releases saved expanded mode at the compact width.
                    # Clamp to the actual mode's minimum before restoring it.
                    preferred=1400 if not self._compact and rectangle.width()<1180 else rectangle.width()
                    rectangle.setWidth(max(self.minimumWidth(),preferred))
                    rectangle.setHeight(max(self.minimumHeight(),rectangle.height()))
                    screen=max(QGuiApplication.screens(),key=lambda item:item.availableGeometry().intersected(rectangle).width())
                    g=screen.availableGeometry()
                    rectangle.setWidth(min(rectangle.width(),g.width()-20))
                    rectangle.setHeight(min(rectangle.height(),g.height()-40))
                    rectangle.moveLeft(max(g.left(),min(rectangle.left(),g.right()-rectangle.width())))
                    rectangle.moveTop(max(g.top(),min(rectangle.top(),g.bottom()-rectangle.height())))
                    self.setGeometry(rectangle)

    def save(self, checked=False,quiet=False):
        values = {name: getattr(self, name).value() for name in ("seconds", "depth", "multipv", "threads", "hash_mb", "interval")}
        values['extra_engines']=self.extra_engines.profiles
        values['screen_reading']=self.screen_settings.snapshot()
        values['parallel_boards']=self.parallel_boards.value()
        values['primary_arrow_color']=self.extra_engines.primary_color
        values['overlap_arrow_color'] = self.overlap_color
        values['lookahead_arrow_color'] = self.lookahead_color.color
        values['lookahead_my_numbers'] = self.lookahead_my_numbers.isChecked()
        values['screen_eval_geometry']=list(self.screen_eval.user_rect) if self.screen_eval.user_rect else None
        values.update(source_index=self.source.currentIndex(),orientation_index=self.orientation.currentIndex(),turn_index=self.turn.currentIndex(),always_top=self.always_top.isChecked(),browser_reader_enabled=self.browser_reader_button.isChecked(),native_reader_enabled=self.native_reader_button.isChecked(),phone_port=self.phone_port.value(),phone_auto=self.phone_auto.isChecked(),compact=self._compact,window_geometry=list(self.geometry().getRect()),monitor_key=self.monitor.currentData(),
                      engine=self.engine_path.text().strip(), mode=self.mode.currentText(),
                      keys={name: field.text().strip() for name, field in self.key_fields.items()})
        values.update({name:getattr(self,name).isChecked() for name in
            ("screen_eval_enabled","browser_eval_enabled","overlay_enabled","arrow_labels","show_white","show_black","show_reply","rank_best","rank_second","rank_others","only_my_color","early_suggestions","global_keys","stick_to_move","steady_arrows","maia_variation")})
        values.update({name:getattr(self,name).currentIndex() for name in ('engine_kind','playing_style','strength_mode','compare_a','compare_b','compare_c')})
        values.update({name:getattr(self,name).value() for name in ('engine_skill','engine_elo','human_elo')})
        values.update(eval_engine_id=self.eval_engine.currentData(),eval_seconds=self.eval_seconds.value(),eval_depth=self.eval_depth.value(),eval_human_elo=self.eval_human_elo.value(),predict_continuations=self.predict_continuations.isChecked(),prediction_plies=self.prediction_plies.value(),prediction_seconds=self.prediction_seconds.value())
        values.update(advantage_engine_id=self.advantage_engine.currentData(), advantage_count=self.advantage_count.value(),
                      advantage_mode=self.move_advantage.mode.currentText(),
                      advantage_seconds=self.move_advantage.seconds.value(),
                      advantage_depth=self.move_advantage.depth.value(),
                      advantage_gain_arrows=self.move_advantage.show_scores.isChecked(),
                      advantage_positive_only=self.move_advantage.positive_only.isChecked(),
                      advantage_gain_color=self.move_advantage.score_color.color,
                      threat_refresh_ms=self.threat_refresh.value(),
                      threat_colors={key: button.color for key, button in self.threat_colors.items()})
        values.update(custom_engine=self.custom_engine.text(),dashed_reply=self.dashed_reply.isChecked())
        values.update(arrow_count=self.arrow_count.value(),threats_enabled=self.threats_enabled.isChecked(),threat_attacks=self.threat_attacks.isChecked(),threat_mates=self.threat_mates.isChecked(),target_lock=self.target_lock.target,active_preset=self.preset_combo.currentData())
        values["coach"] = self.coach_search.preferences
        try:
            try:validate_keys(values['keys'])
            except ValueError:values['keys']=self.settings.get('keys',DEFAULT_KEYS)
            save_settings(values);self.settings=values
            if not quiet:self.status("Preferences saved.")
        except OSError as exc:
            self.status(f"Could not save preferences: {exc}")

    def prediction_controls_changed(self,*_):
        for field in (self.prediction_plies,self.prediction_seconds):field.setEnabled(self.predict_continuations.isChecked())
        was_analyzing = self.result is not None or self.job is not None
        self.engine_settings_changed(release_move=False, keep_result=True)
        confirmed = self._monitoring and self._screen_confirmed and self._turn_known
        if (self._ready and not self._applying_preset and not self._reviewing and not self.game_ended
                and (self.editable_position or confirmed) and was_analyzing):
            self.suggest(prediction_only=True)

    def mode_changed(self, *_):
        time_only = engine_config.is_tiny(self) or engine_config.entry(self).kind == 'toby'
        self.seconds.setEnabled((time_only or self.mode.currentText() != "Depth") and not engine_config.is_human(self))
        self.depth.setEnabled(self.mode.currentText() != "Time" and not engine_config.is_human(self) and not time_only)
        self.update_limit_label()

    def update_limit_label(self,*_):
        if not hasattr(self,'limit_label'):return
        mode=self.mode.currentText()
        limit=(f"{self.seconds.value():g} seconds" if mode=='Time' else f"depth {self.depth.value()}" if mode=='Depth' else
               f"{self.seconds.value():g} seconds or depth {self.depth.value()}, whichever comes first")
        if mode=="Adaptive":limit=f"adaptive search, up to {self.seconds.value():g}s and depth {self.depth.value()}"
        if engine_config.is_tiny(self):limit=f"{self.seconds.value():g}s bot clock budget (no depth control)"
        if engine_config.entry(self).kind=='toby':limit=f"{self.seconds.value():g}s Toby search budget"
        self.limit_label.setText("Maia: one prediction pass · no time/depth search. Reply budget applies below." if engine_config.is_human(self) else "Active search limit: "+limit)
        self.update_engine_summary()

    def set_always_top(self, enabled):
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        self.show()

    def refresh_monitors(self, *_):
        previous = self.monitor.currentData()
        self.monitor.blockSignals(True)
        self.monitor.clear()
        for index, screen in enumerate(QGuiApplication.screens()):
            g = screen.geometry()
            self.monitor.addItem(f"{index + 1}: {screen.name()} · {g.width()}×{g.height()}", screen_key(screen))
        self.monitor.addItem("All monitors (find boards)", "*")
        if previous:
            self.monitor.setCurrentIndex(max(0, self.monitor.findData(previous)))
        self.monitor.blockSignals(False)

    def monitors_changed(self, *_):
        self.stop()
        self.region = None
        self.multi.reset()
        self.refresh_monitors()
        self.region_label.setText("Monitor changed — finding the board again")
        if self.source.currentIndex() == 1:
            self.start_live()

    def monitor_changed(self, *_):
        if self._ready and self.source.currentIndex() == 1:
            self.stop()
            self.region = None
            self.multi.reset()
            self.start_live()

    def recognition_settings_changed(self):
        self.timer.setInterval(self.screen_settings.interval.value())
        self.queue_autosave()
        self._force_full_scan = True
        self._stable_key = None
        self._stable_frames = 0
        if self._monitoring:
            self.request_scan(force=True)

    def board_worker_limit_changed(self, workers):
        self.multi.searches.workers = workers
        self.multi.searches.pump()
        self.queue_autosave()

    def source_changed(self, *_):
        self.screen_images.cancel()
        resume_auto = self.live_button.isChecked()
        self.stop()
        self._reviewing = False
        self._history.clear()
        self.multi.reset()
        self._history_index = -1
        self.source_controls()
        self.last_observation = None
        self.stable_count = 0
        self.invalidate(release_move=True)
        self._last_read = None
        self._position_locked = False
        self._turn_known = False
        if self.source.currentIndex() == 1:
            self.show_empty_board()
            if self._ready:
                self.start_live(compact=True)
        elif self.editable_position:
            board = self.tracker.board
            if not self.practice:
                board, self._white_bottom = self._screenshot_position
            self.set_position(board)
            if resume_auto:
                self.live_button.setChecked(True)
            self.status("Practice board ready." if self.practice else "Screenshot board ready.")
        else:
            self.show_empty_board()
            self.status("Open a board screenshot.")

    def orientation_changed(self, *_):
        self.stop()
        self.last_observation = None
        self.stable_count = 0
        self.invalidate()
        self.refresh_board()
        if self._ready and self.source.currentIndex() == 1:
            self.start_live()

    def select_board(self, detect=True):
        self.scan_or_open()

    def scan_or_open(self):
        if self.source.currentIndex() == 2:
            self.open_image()
        else:
            self.scan_now()

    def scan_now(self, checked=False):
        self.game_ended=False;self._ended_placement=None
        if self.source.currentIndex()!=1:
            self.source.setCurrentIndex(1)
        if self._reviewing and self._history:
            self.tracker=PositionTracker(self._history[-1]['board'])
        self._reviewing=False
        self._history_index=len(self._history)-1
        # Invalidate both worker generations before starting discovery. A late
        # observation/search from the previous board cannot overwrite refresh.
        self._live_token+=1
        self.live_worker.cancel()
        self._scan_busy=False
        self._scan_again=False
        self.multi.reset()
        self.invalidate(release_move=True)
        self.show_empty_board("Refreshing from screen…")
        self.region=None
        self._last_read=None
        self._last_read_at=0.
        self._screen_confirmed=False
        self._stable_key=None
        self._stable_frames=0
        self._position_locked=False
        self._lost_frames=0
        self._force_full_scan=True
        self._monitoring=True
        self.live_button.setChecked(True)
        self.update_history_controls()
        self.status("Refreshing · finding and reading the visible board again…")
        self.request_scan(force=True)

    def finish_select(self, screens, detect=True):
        self.scan_now()

    def open_image(self):
        self.screen_images.open()

    def screen(self):
        if not self.region:
            raise ValueError("Find or select a board first.")
        for screen in QGuiApplication.screens():
            if screen_key(screen) == self.region.screen_name:
                return screen
        raise ValueError("The selected monitor is disconnected.")

    def board_image(self):
        if self.source.currentIndex() == 2:
            if self.snapshot is None:
                raise ValueError("Open a screenshot first.")
            return self.snapshot.copy()
        if self.practice:
            raise ValueError("The practice board already has an exact position; no recognition is needed.")
        screen = self.screen()
        rect = self.region.desktop_rect(screen.geometry())
        for window in QApplication.topLevelWidgets():
            if not getattr(window,"is_board_overlay",False) and window.isVisible() and not window.isMinimized() and window.frameGeometry().intersects(rect):
                raise ValueError("Move BoardLens away from the target board so it stays fully visible.")
        return self.region.crop(capture(screen))

    def preview(self, image):
        pixmap = bgr_pixmap(image)
        self.capture_label.setPixmap(pixmap.scaled(150, 150, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def learn(self):
        try:
            self.stop()
            image = self.board_image()
            templates = Templates.learn(image, chess.Board(), self.white_bottom)
            if not templates.complete:
                raise ValueError("Use the full standard starting position so every piece is learned.")
            templates.save(data_dir() / "templates.npz")
            self.templates = templates
            self.style_label.setText("Board style learned and saved")
            self.set_position(chess.Board())
            self.preview(image)
            self.status("Style learned. Verify the mirrored board, then use Read / sync or Auto suggest.")
        except Exception as exc:
            self.status(str(exc))

    def observe(self):
        image = self.board_image()
        self.preview(image)
        read = self._recognizer.read(image, self.white_bottom)
        if not read.reliable:
            raise ValueError("The visible position is changing or covered. Waiting for the next clear frame.")
        return read.symbols

    def sync(self, stable=False):
        symbols = self.observe()
        if symbols == self.last_observation:
            self.stable_count += 1
        else:
            self.last_observation, self.stable_count = symbols, 1
        if stable and self.stable_count < 2:
            raise ValueError("Waiting for a stable board…")
        state, move = self.tracker.update(symbols, self.white_bottom)
        if state == "unmatched":
            raise ValueError("Position is out of sync. Load its FEN or use Import recognized position with the correct turn and rights.")
        if state == "moved":
            self.invalidate()
            self.refresh_board()
        return symbols

    def read_once(self):
        if self.source.currentIndex() == 1:
            self.scan_now()
            return
        try:
            if self.editable_position:
                self.status("The editable board is already synchronized.")
                return
            self.sync()
            self.status("Position synchronized. Check the mirrored board before suggesting moves.")
        except Exception as exc:
            self.invalidate()
            self.status(str(exc))

    def import_recognized(self):
        try:
            self.stop()
            symbols = self.observe()
            board = board_from_symbols(symbols, self.white_bottom, self.turn.currentIndex() != 2, self.castling.text())
            self.set_position(board)
            self.status("Position imported. For en passant or exact move history, paste the full FEN instead.")
        except Exception as exc:
            self.status(str(exc))

    def invalidate(self, preserve_eval=True, release_move=False, keep_result=False):
        fen = self.tracker.board.fen()
        if release_move or (self._pinned_result and self._pinned_result['fen'] != fen):
            self._pinned_result=None
        current = self.result if self.result and self.result.get("fen") == fen else None
        locked = self._pinned_result if self.stick_to_move.isChecked() else None
        self.generation += 1
        self.hint_filter.reset()
        if self.job:
            self.job.cancel()
            self.job = None
        self.result = current if keep_result else None
        self.last_requested_fen = None
        self._overlay_grace_until=0.
        if self.result or locked:
            self.render_result(dict(current or locked, waiting_for_analysis=True))
            return
        if hasattr(self, "board_view"):
            self.simple_label.setText("Best move — waiting for analysis")
            self.reply_label.clear()
            self.predicted_line.hide()
            self.board_view.best_move = None
            self.board_view.arrows = []
            self.overlay.hide()
            self.board_view.update()
            if not preserve_eval:
                self.eval_bar.cp, self.eval_bar.mate, self.eval_bar.white_share = None, None, None
            self.eval_bar.update()
            self.eval_label.setText("Updating evaluation…" if preserve_eval else "Evaluation — waiting for analysis")
            self.refresh_coach()
            if not preserve_eval:
                self.show_welcome()

    def set_position(self, board):
        self.game_ended=False;self._ended_placement=None
        self.invalidate(release_move=True)
        self.tracker = PositionTracker(board)
        self._turn_known = True
        self._position_locked = True
        self.last_observation = None
        self.stable_count = 0
        self.board_view.selected = None
        self.refresh_board()

    def refresh_board(self):
        if self.source.currentIndex() == 2 and not self.editable_position:
            self.show_empty_board()
            return
        if self.editable_position or self._reviewing or self._screen_confirmed:self.show_board_surface()
        else:self.show_empty_board()
        board = self.tracker.board
        self.board_view.set_position(board, self.white_bottom)
        self.move_advantage.refresh()
        self.refresh_move_log()
        self.eval_bar.white_bottom = self.white_bottom
        self.eval_bar.update()
        self.fen.setText(board.fen())
        with QSignalBlocker(self.local_turn):
            self.local_turn.setCurrentIndex(0 if board.turn else 1)
        self.player_label.setText(f"{'White' if self.white_bottom else 'Black'} at bottom")
        side = "White" if board.turn else "Black"
        outcome = board.outcome()
        text = f"Game over · {board.result()}" if outcome else f"{side} to move · move {board.fullmove_number}"
        if outcome:
            self.eval_bar.cp = 100000 if outcome.winner is True else -100000 if outcome.winner is False else 0
            self.eval_bar.mate = self.eval_bar.white_share = None
            self.eval_bar.update()
            self.eval_label.setText(f"Game over · {board.result()}")
        if self.only_my_color.isChecked() and board.turn!=self.white_bottom and not outcome:
            self.simple_label.setText(f"Waiting for your turn · you are {'White' if self.white_bottom else 'Black'}")
            self.reply_label.clear()
        if not outcome and board.is_check():
            text += " · check"
        self.position_label.setText(text)
        if self.source.currentIndex() == 1 and not self._turn_known:
            self.position_label.setText("Confirm the side to move in Board settings")
        self.refresh_coach()

    def set_local_turn(self, index):
        if not self.editable_position:
            return
        old = self.tracker.board
        turn = index == 0
        if old.turn == turn:
            return
        board = old.copy(stack=False)
        board.turn = turn
        board.ep_square = None
        if not board.is_valid():
            with QSignalBlocker(self.local_turn):
                self.local_turn.setCurrentIndex(0 if old.turn else 1)
            self.status("That side cannot move first from this position. Check which king is in check.")
            return
        self.set_position(board)
        self.status(f"{'White' if turn else 'Black'} to move · new line from this position")

    def load_fen(self):
        try:
            board = chess.Board(self.fen.text().strip())
            if not board.is_valid():
                raise ValueError("The FEN describes an invalid position.")
            self.stop()
            self.set_position(board)
            self.status("FEN loaded. Analysis uses its side to move, castling and en passant rights.")
        except ValueError as exc:
            self.status(f"Could not load FEN: {exc}")

    def threats_toggled(self, enabled):
        if not enabled:
            self.threat_updates.discard_pending()

    def threat_style_changed(self, *_):
        self.queue_autosave()
        self.update_visuals()
        self.multi.repaint()

    def threats_ready(self, fen):
        if self.closing or not self.threats_enabled.isChecked():
            return
        if self.tracker.board.fen() == fen:
            self.update_visuals()
        for state in self.multi.states:
            if state.tracker and state.tracker.board.fen() == fen:
                self.multi.render(state)

    def threat_marks(self, board, bottom):
        if not self.threats_enabled.isChecked():
            return [], []
        report = self.threat_updates.request(board.fen(), self.threat_refresh.value())
        if report is None:
            return [], []
        colors = {key: button.color for key, button in self.threat_colors.items()}
        return threat_presentation(board, bottom, True, self.threat_attacks.isChecked(),
                                   self.threat_mates.isChecked(), colors=colors, report=report)

    def refresh_targets(self):
        if not hasattr(self,'target_board'):return
        selected=self.target_board.currentData();self.target_board.blockSignals(True);self.target_board.clear();self.target_board.addItem('Board 1',0)
        for index,state in enumerate(self.multi.states,2):self.target_board.addItem(f'Board {index}',state.identity)
        self.target_board.setCurrentIndex(max(0,self.target_board.findData(selected)));self.target_board.blockSignals(False);self.target_board.setVisible(self.multi.count>1 and not self.target_lock.active)

    def focus_detected_board(self, state):
        if state is not None:
            if state.closed or not state.confirmed or not state.tracker:
                self.status("That board is temporarily unavailable. Choose it again after it is detected.")
                return
            self.live_worker.cancel()
            self._live_token += 1
            self._scan_busy = self._scan_again = False
            self.invalidate(release_move=True)
            self._history.clear()
            self._history_index = -1
            self._reviewing = False
            self.region = state.region
            self.tracker = PositionTracker(state.tracker.board)
            self._last_read = state.read
            self._white_bottom = state.read.white_bottom
            self._screen_confirmed = self._position_locked = True
            self._turn_known = state.known
            self._lost_frames = 0
            self._stable_key = None
            self._stable_frames = 0
            self._force_full_scan = True
            state.cancel(close=True)
            self.multi.states.remove(state)
            self.multi.layout_cards()
            self.refresh_targets()
            self.refresh_board()
            self.remember_position()
            self.request_scan(force=True)
        self.show_all_boards(False)

    def target_lock_changed(self,enabled):
        if enabled:
            state=next((s for s in self.multi.states if s.identity==self.target_board.currentData()),None)
            read=state.read if state else self._last_read;region=state.region if state else self.region
            if not (state.confirmed if state else self._screen_confirmed):
                self.lock_target.blockSignals(True);self.lock_target.setChecked(False);self.lock_target.blockSignals(False);self.status('Read a board before locking it.');return
            try:self.target_lock.capture(read,region,self._scan_route or 'other')
            except ValueError as exc:self.lock_target.setChecked(False);self.status(str(exc));return
            if state and state.tracker:
                self.tracker=PositionTracker(state.tracker.board);self.region=state.region;self._last_read=state.read;self._white_bottom=state.read.white_bottom;self.invalidate(release_move=True);self.refresh_board()
            self.multi.reset();self.target_status.setText('Locked · follows this board only')
        else:self.target_lock.clear();self.target_status.setText('Automatic board selection');self._force_full_scan=True
        self.refresh_targets();self.queue_autosave();self.update_visuals()

    def mark_custom_preset(self):
        if not self._applying_preset and hasattr(self,'preset_combo') and self.preset_combo.currentData() is not None:
            self.preset_combo.blockSignals(True);self.preset_combo.setCurrentIndex(0);self.preset_combo.blockSignals(False)

    def preset_selected(self,index):
        identity=self.preset_combo.itemData(index)
        if identity:
            try:self.analysis_presets.apply_preset(identity);self.status('Preset loaded. Settings save automatically.')
            except (ValueError,OSError) as exc:self.mark_custom_preset();self.status(str(exc))

    def manage_presets(self):
        parent = self.settings_dialog if self.settings_dialog.isVisible() else self
        dialog = QDialog(parent)
        dialog.setWindowTitle("Manage saved settings")
        layout = QVBoxLayout(dialog)
        description = QLabel("Save your current engine, search, and arrow settings together so you can load them again.")
        description.setWordWrap(True)
        layout.addWidget(description)
        entries = QComboBox()
        entries.setAccessibleName("Custom saved settings")
        layout.addWidget(entries)
        self._button("Save current settings…", lambda: edit("new"), layout)
        update = self._button("Update from current settings", lambda: edit("update"), layout)
        rename = self._button("Rename…", lambda: edit("rename"), layout)
        remove = self._button("Remove", lambda: edit("remove"), layout)
        self._button("Done", dialog.accept, layout)

        def populate(selected=None):
            entries.clear()
            for item in self.analysis_presets.store.list():
                if not item["builtin"]:
                    entries.addItem(item["name"], item["id"])
            available = entries.count() > 0
            if not available:
                entries.addItem("No custom settings saved")
            else:
                entries.setCurrentIndex(max(0, entries.findData(selected)))
            for control in (entries, update, rename, remove):
                control.setEnabled(available)

        def edit(action):
            store = self.analysis_presets.store
            identity = entries.currentData()
            try:
                if action == "new":
                    name, accepted = QInputDialog.getText(dialog, "Save settings", "Name")
                    if not accepted:
                        return
                    identity = self.analysis_presets.save_preset(name)
                elif action == "update":
                    item = store.get(identity)
                    self.analysis_presets.save_preset(item["name"], identity)
                elif action == "rename":
                    item = store.get(identity)
                    name, accepted = QInputDialog.getText(dialog, "Rename saved settings", "Name", text=item["name"])
                    if not accepted:
                        return
                    store.save(name, item["settings"], identity)
                else:
                    store.delete(identity)
                self.analysis_presets.refresh_presets()
                self.queue_autosave()
                populate(identity)
            except (ValueError, OSError) as error:
                QMessageBox.warning(dialog, "Saved settings", str(error))

        populate(self.preset_combo.currentData())
        dialog.resize(410, dialog.sizeHint().height())
        dialog.exec()

    def copy_text(self,value):
        copied=bool(value)
        if copied:QApplication.clipboard().setText(value)
        self.copy_notice.setText('Copied to clipboard.' if copied else 'Nothing to copy yet.');self.copy_notice.adjustSize()
        self.copy_notice.move(max(12,(self.centralWidget().width()-self.copy_notice.width())//2),max(12,self.centralWidget().height()-90));self.copy_notice.show();self.copy_notice.raise_();self.copy_notice_timer.start()
        return copied

    def copy_fen(self):
        self.copy_text(self.tracker.board.fen())

    def new_game(self):
        self.stop()
        self.set_position(chess.Board())
        self.status("Position reset to the standard start. Screen users: reset the target board too.")

    def undo(self):
        if not self.editable_position:
            self.history_previous()
            return
        if self.tracker.board.move_stack:
            self.tracker.board.pop()
            self.invalidate()
            self.refresh_board()
            self.status("Move undone.")

    def practice_click(self, square):
        if not self.editable_position:
            return
        board = self.tracker.board
        source = self.board_view.selected
        if source is not None:
            move = chess.Move(source, square)
            piece = board.piece_at(source)
            if piece and piece.piece_type == chess.PAWN and chess.square_rank(square) in (0, 7):
                move.promotion = chess.QUEEN
            if move in board.legal_moves:
                board.push(move)
                self.board_view.selected = None
                self.invalidate()
                self.refresh_board()
                self.status("Move played.")
                return
        piece = board.piece_at(square)
        self.board_view.selected = square if piece and piece.color == board.turn else None
        self.board_view.update()

    def search_settings(self):
        time_only = engine_config.is_tiny(self) or engine_config.entry(self).kind == 'toby'
        return SearchSettings(self.seconds.value(), self.depth.value(), 'Time' if time_only else self.mode.currentText(),
                              self.multipv.value(),
                              self.threads.value(), self.hash_mb.value(),
                              engine_config.entry(self).identity if engine_config.is_tiny(self) else engine_config.entry(self).kind,
                              self.strength_mode.currentText() if engine_config.entry(self).kind in ('stockfish','gaia') else "Full strength",
                              self.engine_skill.value(),self.engine_elo.value(),self.human_elo.value(),
                              self.playing_style.currentText() if self.playing_style.isEnabled() else 'Balanced',engine_config.entry(self).identity,self.predict_continuations.isChecked(),self.prediction_plies.value(),self.prediction_seconds.value(),
                              maia_variation=self.maia_variation.isChecked())

    def suggest(self, checked=False, from_poll=False, *, prediction_only=False):
        try:
            if self._reviewing:
                return
            if self.analysis_tabs.currentWidget() is self.coach:
                self.coach_search.follow = True
            if self.source.currentIndex() == 1:
                if not self._screen_confirmed or self._last_read is None:
                    self.start_live(compact=True)
                    return
                if not self._turn_known:
                    self.status("Confirm whose turn it is in Board settings to start analysis.")
                    return
            elif not self.editable_position:
                self.status("Open a board screenshot before requesting analysis.")
                return
            board = self.tracker.board.copy()
            if board.is_game_over():
                self.stop()
                self.status(f"Game over: {board.result()}")
                return
            if hasattr(self,'evaluations'):self.evaluations.request(board)
            self.extra_engines.request(board)
            self.last_requested_fen = board.fen()
            path = self.analysis_command()
            if self.job and from_poll:
                return
            # A live read can resume after an interruption while the same board is still on screen.
            # Only reuse analysis that still belongs to that position.
            previous = self.displayed_result(self.result) if prediction_only or (from_poll and self.result) else None
            self.invalidate(preserve_eval=True, keep_result=True)
            self.last_requested_fen = board.fen()
            self.job = job = EngineJob()
            job.session = self.engine_session
            if (previous and previous.get('fen') == board.fen()
                    and (previous.get('primary_complete') or not previous.get('provisional'))):
                job.previous_recommendation = deepcopy(previous)
            generation = self.generation
            job.on_update=lambda result:self.engine_signals.progress.emit(generation,result)
            settings = self.search_settings()
            if job.previous_recommendation and settings.predict_continuations:
                self.status(f"Updating Look ahead to {settings.prediction_plies} moves…")
            else:
                self.status(f"Thinking for {'White' if board.turn else 'Black'} · {self.limit_label.text()}. STOP cancels.")
            self.refresh_coach()
            def work():
                try:
                    result, error = job.run(path, board, settings), ""
                except Exception as exc:
                    result, error = None, str(exc)
                if not self.closing:
                    try:
                        self.engine_signals.complete.emit(generation, result, error)
                    except RuntimeError:
                        pass
            threading.Thread(target=work, daemon=True, name="BoardLens-engine").start()
        except Exception as exc:
            self.status(str(exc))

    def engine_progress(self, generation, result):
        if generation!=self.generation or self.closing or self._reviewing or self.game_ended:return
        if not self.early_suggestions.isChecked() and not result.get('primary_complete'):return
        if result['fen']!=self.tracker.board.fen():return
        if self.source.currentIndex()==1 and not self._screen_confirmed:return
        self.result=dict(result,provisional=True)
        self.render_result(self.result)
        if result.get('primary_complete'):
            self.status("Move ready · calculating possible replies");return
        label="Moves locked" if self.stick_to_move.isChecked() else "Early suggestion"
        self.status(f"{label} · depth {result['lines'][0]['depth']} · still thinking at your chosen limit")

    def engine_finished(self, generation, result, error):
        if generation != self.generation or self.closing or self.game_ended:
            return
        self.job = None
        if error:
            self.status(f"Engine error: {error}")
            self.refresh_coach()
            return
        if not result or result["fen"] != self.tracker.board.fen():
            return
        if self.source.currentIndex() == 1 and (not self._screen_confirmed or not self._last_read
                or self._last_read.symbols != ordered_symbols(self.tracker.board, self.white_bottom)):
            self.result = dict(result,provisional=False)
            self.last_requested_fen = None
            return
        self.result = dict(result,provisional=False)
        self.remember_position()
        self.render_result(self.result)
        elapsed=f"{result['elapsed']:.2f}s · " if 'elapsed' in result else ''
        locked="Moves locked · " if self.stick_to_move.isChecked() else ""
        detail=f'human rating {self.human_elo.value()}' if result.get('evaluation_kind')=='human-game outcome estimate' else f'depth {result["lines"][0]["depth"]}'
        self.status(f"{locked}{result['engine']} · {elapsed}{detail} · {result['lines'][0]['advantage']} · ready")
    def render_result(self, result):
        if result.get('fen')!=self.tracker.board.fen():
            self.update_visuals()
            return
        lead = result["lines"][0]
        evaluation=self.evaluations.score(self.tracker.board,result)
        if evaluation['cp'] is not None or evaluation['mate'] is not None or evaluation.get('white_share') is not None:
            self.eval_bar.cp, self.eval_bar.mate = evaluation['cp'],evaluation['mate']
            self.eval_bar.white_share=evaluation.get('white_share')
        self.eval_bar.update()
        score_text = evaluation_text(evaluation['cp'], evaluation['mate'], evaluation.get('white_share'),
                                     white_bottom=self.white_bottom)
        perspective = 'White' if self.white_bottom else 'Black'
        self.eval_label.setText(f"{evaluation['provider']} · {score_text} for {perspective} · {evaluation['advantage']}")
        move_result=self.displayed_result(result)
        lead=move_result['lines'][0]
        locked=self.stick_to_move.isChecked() and self._pinned_result is not None
        side = "White" if self.tracker.board.turn else "Black"
        other = "Black" if self.tracker.board.turn else "White"
        show_current,show_other = self.allowed_colors()
        if show_current:
            self.simple_label.setText((lead.get('simple') or simple_move(self.tracker.board,chess.Move.from_uci(lead['move'])))+(' · locked' if locked else ''))
        else:
            self.simple_label.setText(f"Waiting for your turn · you are {'White' if self.white_bottom else 'Black'}" if self.only_my_color.isChecked() else "Suggestions for this side are hidden")
        self.reply_label.setText((lead.get('reply_simple','')+" · after #1") if show_other and self.show_reply.isChecked() and lead.get("reply_simple") else "")
        self.reply_label.setVisible(bool(self.reply_label.text()))
        move_provider = result['engine']
        configuration = result.get('configuration', {})
        if configuration.get('kind') in ('maia2', 'maia3'):
            model = engine_library.BY_ID.get(configuration.get('engine_id'))
            if model:
                move_provider = model.label
            if (rating := configuration.get('human_elo')) is not None:
                move_provider += f" · target rating {rating}"
        sections = [f"<h2>{side} to move · {score_text} for {perspective}</h2><p>Evaluation: {html.escape(evaluation['provider'])} · Moves: {html.escape(move_provider)}</p>",
                    ""]
        variation = result.get('recommendation_type') in ('Maia sampled move', 'Human variation')
        if result.get('evaluation_kind')=='human-game outcome estimate':
            choice = ("Human variation is on. Maia sampled the first move from plausible choices at the target rating."
                      if result.get('recommendation_type') == 'Maia sampled move'
                      else "Human variation is on. Maia can suggest a lower-ranked move."
                      if variation
                      else "The first move is Maia’s most likely pick for this position.")
            sections[1]=f"<p><b>Maia human predictions.</b> {choice} Move scores and W/D/L estimate human-game outcomes.</p>"
        elif variation:
            sections[1] = "<p><b>Human variation is on.</b> A plausible alternative can appear as #1.</p>"
        elif result.get('recommendation_type')=='strength-limited choice':
            sections.insert(1,"<p><b>Strength-limited recommendation.</b> #1 is the engine's chosen move at your selected strength. Alternatives retain engine scores; #1 may have a lower score.</p>")
        for index, line in enumerate(move_result["lines"][:self.multipv.value()], 1):
            if not self.visible_rank(index):
                continue
            if show_current:
                detail='human prediction' if result.get('evaluation_kind')=='human-game outcome estimate' else 'one move · no evaluation' if result.get('evaluation_kind')=='not supplied by this bot' else f'depth {line["depth"]}'
                sections.append(f"<h3>#{index} {side}: {html.escape(line['san'])} &nbsp; {line['score']} <small>· {detail}</small></h3><p>{html.escape(line['description'])}<br>{html.escape(line['insights'])}</p>")
            if show_other and self.show_reply.isChecked() and line["reply"]:
                reply_label = "predicted reply" if variation else "predicted best reply"
                sections.append(f"<p><b>Opponent’s {reply_label} — {other}, after {html.escape(line['san'])}:</b><br>{html.escape(line['reply'])}</p>")
            if self.predict_continuations.isChecked() and show_current and line.get('future_simple'):
                sections.append('<p><b>Your predicted response after that reply:</b> '+html.escape(line['future_simple'])+'</p>')
            if not self.only_my_color.isChecked() and (show_current or (show_other and self.show_reply.isChecked())):
                sections.append(f"<p style='color:#d0bafa'>{html.escape(line['pv'])}</p>")
                if short := prediction_status(line):
                    sections.append(f"<p><small>{html.escape(short)}</small></p>")
        if self.only_my_color.isChecked() and not show_current:
            sections=["<h3>Waiting for your turn</h3><p>Only my color is on. Opponent suggestions are hidden.</p>"]
        
        if 'elapsed' in result and not result.get('provisional') and not result.get('waiting_for_analysis'):
            detail='one human-model prediction' if result.get('evaluation_kind')=='human-game outcome estimate' else f'depth {result["lines"][0]["depth"]}'
            sections.append(f"<p><small>Completed in {result['elapsed']:.2f} seconds · {detail}</small></p>")
        if locked and show_current:
            sections.insert(0,"<p><b>Moves locked</b> · Suggestions stay in order for this position. Evaluation and continuations still update.</p>")
        if result.get("waiting_for_analysis"):
            sections.insert(0,"<p>Refreshing analysis · keeping the current suggestions.</p>")
        elif result.get("continuation_pending"):
            sections.insert(0,"<p>Move ready · calculating possible replies</p>")
        elif result.get("provisional"):
            sections.insert(0,"<p><b>Early suggestion · still thinking</b></p>")
        self.set_analysis_html("".join(sections),result["fen"])
        self.update_visuals()

    def displayed_result(self, result):
        if not self.stick_to_move.isChecked():return self.hint_filter.select(result,self.steady_arrows.isChecked())
        fen=self.tracker.board.fen()
        if self._pinned_result and self._pinned_result['fen']!=fen:
            self._pinned_result=None
        if self._pinned_result is None and result and result.get('fen')==fen:
            shown=self.hint_filter.displayed
            lookahead = self.predict_continuations.isChecked() and self.prediction_plies.value() > 1
            if not ready_to_lock(result, lookahead):
                return self.hint_filter.select(result, self.steady_arrows.isChecked())
            if lookahead or not shown or shown['fen'] != fen:
                shown = result
            self._pinned_result = deepcopy(shown)
        if self._pinned_result and result and result.get('fen')==fen:
            merge_locked_suggestions(self._pinned_result, result, self.multipv.value())
        return self._pinned_result

    def steady_changed(self,enabled):
        self.hint_filter.reset()
        for state in self.multi.states:state.hint_filter.reset()
        self.visual_settings_changed()

    def stick_move_changed(self, enabled):
        if hasattr(self,"multi"):
            if not enabled:
                for state in self.multi.states:state.pinned=None
            self.multi.repaint()
        if not enabled:self._pinned_result=None
        if self.result is not None:
            self.render_result(self.result)
        elif enabled and self._pinned_result:
            self.render_result(dict(self._pinned_result,waiting_for_analysis=True))
        else:
            self.simple_label.setText("Best move — waiting for analysis")
            self.reply_label.clear()
            self.update_visuals()

    def visible_rank(self,index):
        return self.rank_best.isChecked() if index==1 else self.rank_second.isChecked() if index==2 else self.rank_others.isChecked()

    def change_lookahead_style(self, *_):
        if not self._ready:
            return
        self.repaint_board_visuals()
        self.multi.repaint()
        self.publish_reader_hints()
        self.queue_autosave()

    def change_overlap_color(self, color):
        self.overlap_color = color
        self.update_visuals()
        self.multi.repaint()
        self.queue_autosave()

    def visual_settings_changed(self,*_):
        if self._applying_preset:return
        self.mark_custom_preset()
        if hasattr(self,"multi"):self.multi.repaint()
        self.quick_arrows.setChecked(self.overlay_enabled.isChecked())
        arrow_slots = min(self.multipv.value(), self.arrow_count.value())
        with QSignalBlocker(self.quick_arrow_count):
            self.quick_arrow_count.setValue(arrow_slots)
        self.rank_second.setEnabled(arrow_slots >= 2)
        self.rank_others.setEnabled(arrow_slots >= 3)
        self.show_white.setEnabled(not self.only_my_color.isChecked())
        self.show_black.setEnabled(not self.only_my_color.isChecked())
        self.show_reply.setEnabled(not self.only_my_color.isChecked())
        if self.result is not None:
            self.render_result(self.result)
        elif self.stick_to_move.isChecked() and self._pinned_result:
            self.render_result(dict(self._pinned_result,waiting_for_analysis=True))
        else:
            self.update_visuals()

    def update_screen_evaluation(self):
        if not hasattr(self,'screen_eval_enabled'):return
        if (self.game_ended or not self.screen_eval_enabled.isChecked() or self.source.currentIndex()!=1
                or not self._monitoring or not self._screen_confirmed or self._reviewing or not self.region):
            self.screen_eval.hide();return
        try:
            if self._last_read and getattr(self._last_read,'desktop_rect',None):
                rect=QRect(*[round(v) for v in self._last_read.desktop_rect])
                screen=next((s for s in QGuiApplication.screens() if s.geometry().contains(rect.center())),self.window_screen())
            else:
                screen=self.screen();rect=self.region.desktop_rect(screen.geometry())
            self.screen_eval.set_score(rect,self.white_bottom,self.eval_bar.cp,self.eval_bar.mate,screen,self.eval_bar.white_share)
        except ValueError:self.screen_eval.hide()

    def update_visuals(self):
        if not hasattr(self,"board_view"):
            return
        self.refresh_coach()
        self.repaint_board_visuals()

    def add_lookahead_arrows(self, arrows, board, moves, count, *, white_bottom):
        position = board.copy(stack=False)
        continuation = []
        my_numbers = self.lookahead_my_numbers.isChecked()
        hue, saturation, value, _ = QColor(self.lookahead_color.color).getHsv()
        for ply, uci in enumerate(moves[:count], 1):
            move = chess.Move.from_uci(uci)
            if move not in position.legal_moves:
                break
            color = QColor.fromHsv((max(0, hue) + (ply - 1) * 137) % 360,
                                   max(125, saturation), max(200, value)).name()
            label = str(ply)
            if my_numbers:
                label = str((ply + 1) // 2) if position.turn == white_bottom else None
            prediction = {"move": move, "color": color, "label": label,
                          "dashed": True, "lookahead_ply": ply}
            if ply == 1 and arrows and arrows[0]["move"] == move:
                arrows[0] = prediction
            else:
                arrows.append(prediction)
            continuation.append(position.san(move))
            position.push(move)
        return continuation

    def repaint_board_visuals(self):
        self.update_screen_evaluation()
        arrows=[]
        continuation = []
        line_status = ""
        move_result=self.displayed_result(self.result)
        if move_result and move_result.get("fen")==self.tracker.board.fen():
            color_allowed,other_allowed=self.allowed_colors()
            side="W" if self.tracker.board.turn else "B"
            for index,line in enumerate(move_result["lines"][:min(self.multipv.value(),self.arrow_count.value())],1):
                if color_allowed and self.visible_rank(index):
                    arrows.append({"move":chess.Move.from_uci(line["move"]),"color":self.recommendation_color(index),"label":f"{side}{index}"})
            lead=move_result["lines"][0]
            if (color_allowed and self.predict_continuations.isChecked()
                    and self.rank_best.isChecked() and not self.game_ended):
                continuation = self.add_lookahead_arrows(
                    arrows, self.tracker.board, lead.get("pv_moves", []), self.prediction_plies.value(),
                    white_bottom=self.white_bottom)
                line_status = prediction_status(lead)
                if not line_status and move_result.get("continuation_pending"):
                    line_status = "Calculating replies…"
            if other_allowed and self.show_reply.isChecked() and self.rank_best.isChecked() and lead.get("reply_move") and len(continuation) < 2:
                arrows.append({"move":chess.Move.from_uci(lead["reply_move"]),"color":"#53e2e4","label":"B↳" if side=="W" else "W↳","reply":True,"dashed":self.dashed_reply.isChecked()})
        if (self.editable_position or self._screen_confirmed) and not self.game_ended and self.allowed_colors()[0]:
            arrows.extend(self.extra_engines.arrows(self.tracker.board))
        if self.editable_position and not self.overlay_enabled.isChecked():
            arrows.clear()
        board = self.tracker.board
        preview = self.coach.preview_for(
            board.fen(), automatic=self.coach_search.preferences["auto_preview"]
        ) if self.analysis_tabs.currentWidget() is self.coach else None
        preview_moves = set()
        if preview:
            move = chess.Move.from_uci(preview["uci"])
            if move in board.legal_moves:
                selected = [{"move": move, "color": self.coach_search.preferences.get('move_color', COACH_PREVIEW_COLOR), "preview": True}]
                if preview["reply_uci"]:
                    after = board.copy(stack=False)
                    after.push(move)
                    reply = chess.Move.from_uci(preview["reply_uci"])
                    if reply in after.legal_moves:
                        selected.insert(0, {"move": reply, "color": self.coach_search.preferences.get('reply_color', COACH_REPLY_COLOR), "preview": True,
                                            "reply": True, "dashed": True})
                preview_moves = {arrow["move"].uci() for arrow in selected}
                arrows = [arrow for arrow in arrows if arrow["move"].uci() not in preview_moves] + selected
        if len(continuation) > 1:
            text = f"Predicted line · {len(continuation)} plies · " + " → ".join(continuation)
            self.predicted_line.setText(f"{text} · {line_status}" if line_status else text)
        elif line_status:
            self.predicted_line.setText(line_status)
        self.predicted_line.setVisible((len(continuation) > 1 or bool(line_status)) and self.board_stack.currentIndex() == 0)
        self.board_view.arrows=arrows
        self.board_view.overlap_color = self.overlay.overlap_color = self.overlap_color
        marks,messages=self.threat_marks(self.tracker.board,self.white_bottom)
        marks.extend(mark for mark in self.move_advantage.marks(self.tracker.board)
                     if mark.get("move") not in preview_moves)
        self.board_view.marks=marks
        self.board_view.setToolTip('\n'.join(messages) if messages else 'Recognized chess position')
        if not self.arrow_labels.isChecked():
            for arrow in arrows:
                if not arrow.get("lookahead_ply"):
                    arrow.pop("label",None)
        self.board_view.best_move=None
        self.board_view.update()
        if (not self.game_ended and (arrows or marks) and self.overlay_enabled.isChecked() and self.target_lock.overlay_visible() and self.source.currentIndex()==1
                and self._monitoring and (self._screen_confirmed or time.monotonic()<self._overlay_grace_until)
                and self.region and not self.closing and not self._reviewing):
            try:
                if self._last_read and getattr(self._last_read,'desktop_rect',None):
                    geometry=QRect(*[round(v) for v in self._last_read.desktop_rect]);target=next((s for s in QGuiApplication.screens() if s.geometry().contains(geometry.center())),self.window_screen())
                    projected=[dict(a,points=self._last_read.points) for a in arrows]
                    self.overlay.set_arrows(geometry,self.white_bottom,projected,target,[dict(m,points=self._last_read.points) for m in marks]);self.multi.update_primary();return
                target=self.screen()
                self.overlay.set_arrows(self.region.desktop_rect(target.geometry()),self.white_bottom,arrows,target,marks)
            except ValueError:
                self.overlay.hide()
        else:
            self.overlay.hide()

        self.multi.update_primary()

    def toggle_live(self, enabled):
        if not enabled:
            self.stop()
            return
        if self.source.currentIndex() == 2 and not self.editable_position:
            self.live_button.setChecked(False)
            self.status("Open a board screenshot before enabling Auto suggest.")
            return
        if self.source.currentIndex() == 1:
            if self._reviewing:self.resume_live()
            else:self.start_live()
            return
        self.last_requested_fen = None
        self.status("Auto suggest enabled. Analysis follows moves on this board.")

    def play_best(self, checked=False):
        if not self.editable_position:
            self.status("Live mode provides suggestions. Play moves yourself on the target board.")
            return
        if QApplication.activeModalWidget() not in (None, self.position_dialog):
            return
        try:
            board=self.tracker.board
            selected=self.result
            move=can_send_move(board,selected,ordered_symbols(board,self.white_bottom),self.white_bottom,
                               board.turn)
            board.push(move)
            self.invalidate()
            self.refresh_board()
            self.status("Engine move played on this board.")
        except Exception as exc:
            self.status(str(exc))

    def poll(self):
        if self.browser_reader or self.native_reader_button.isChecked():
            route=foreground_kind()
            if route!='self':self._last_external_route=route
        if self._overlay_grace_until and not self._screen_confirmed and time.monotonic()>=self._overlay_grace_until:
            self._overlay_grace_until=0.
            self.overlay.hide()
        if self.closing or not self.live_button.isChecked() or QApplication.activeModalWidget():
            return
        if self.source.currentIndex() == 1:
            self.request_scan()
            return
        try:
            if not self.editable_position:
                return
            board = self.tracker.board
            if board.is_game_over():
                self.stop()
                self.status(f"Game over: {board.result()}")
            elif self.job is None and self.last_requested_fen != board.fen():
                self.suggest(from_poll=True)
        except Exception as exc:
            self.invalidate()
            self.status(str(exc))

    def stop(self, checked=False):
        self.predicted_line.hide()
        self.coach_search.follow = False
        self.coach_search.clear()
        if getattr(getattr(self, 'permissions', None), 'blocked', False):
            self.permissions.resume = False
        self._monitoring = False
        if hasattr(self,'extra_engines'):self.extra_engines.cancel()
        if hasattr(self,'evaluations'):self.evaluations.invalidate()
        if hasattr(self,'move_advantage'):self.move_advantage.clear()
        if hasattr(self,"comparison"):self.comparison.cancel()
        if hasattr(self,"multi"):self.multi.stop()
        self._scan_again = False
        self._overlay_grace_until=0.
        self._pending_screen_move=None
        self.overlay.hide();self.screen_eval.hide()
        self.update_history_controls()
        self._live_token += 1
        self._scan_busy = False
        self._screen_confirmed = False
        self.live_worker.cancel()
        self.generation += 1
        self.live_button.setChecked(False)
        if self.job:
            self.job.cancel()
            self.job = None
            self.last_requested_fen = None
        self.refresh_coach()
        self.status("STOPPED · screen monitoring and engine search are off")

    def recommendation_color(self, rank):
        colors = (self.extra_engines.primary_color, "#61b9ff", "#c49bff", "#ff90b2", "#83e4bb",
                  "#f38954", "#b3dc6c", "#e679bc", "#71decf", "#e4db86")
        return colors[rank - 1]

    def recommendation_preset(self, count):
        self.multipv.setValue(count)
        count = self.multipv.value()
        self.arrow_count.setValue(count)
        self.rank_best.setChecked(True)
        self.rank_second.setChecked(count >= 2)
        self.rank_others.setChecked(count >= 3)
        self.visual_settings_changed()

    def open_engine_library(self,checked=False):
        if not hasattr(self,'library_dialog'):
            from .library_dialog import EngineLibraryDialog
            self.library_dialog=EngineLibraryDialog(self)
        self.library_dialog.refresh();self.library_dialog.show();self.library_dialog.raise_()

    def show_engine_profile(self, entry):
        QMessageBox.information(self,entry.label,engine_profiles.description(entry.identity))

    def analysis_command(self):
        return engine_config.command(self)

    def warm_selected_maia(self):
        entry = engine_config.entry(self)
        if (self.closing or self.job or os.environ.get('BOARDLENS_TEST_MODE')
                or entry.kind not in ('maia2', 'maia3', 'toby') or not engine_library.available(entry)):
            return
        command = self.analysis_command()
        threading.Thread(target=self.engine_session.warm, args=(command,),
                         daemon=True, name='BoardLens-Maia-load').start()

    def update_engine_summary(self):
        if hasattr(self,'engine_summary'):self.engine_summary.setText(engine_config.summary(self))

    def refresh_engine_selectors(self):
        # Keep catalog indices stable for existing saved presets and companions.
        for index,item in enumerate(engine_library.ENTRIES):
            available=engine_library.available(item)
            self.engine_kind.view().setRowHidden(index,not available)
            evaluation_index=self.eval_engine.findData(index)
            if evaluation_index>=0:self.eval_engine.view().setRowHidden(evaluation_index,not available)
            advantage_index = self.advantage_engine.findData(index)
            if advantage_index >= 0:
                self.advantage_engine.view().setRowHidden(advantage_index, not available)

    def engine_configuration_changed(self,*_):
        if not hasattr(self,'engine_summary'):return
        human=engine_config.is_human(self);tiny=engine_config.is_tiny(self);selected=engine_config.entry(self);stockfish=selected.kind in ('stockfish','gaia')
        toby = selected.kind == 'toby'
        if stockfish and self.playing_style.currentText()=='Maximum strength':
            if self.sender() is self.strength_mode and self.strength_mode.currentText()!='Full strength':self.playing_style.setCurrentText('Balanced')
            else:self.strength_mode.setCurrentText('Full strength')
        self.playing_style.setEnabled(not tiny and not human and selected.kind!='flounder' and (not stockfish or self.strength_mode.currentText()=='Full strength'))
        self.multipv.setMaximum(1 if tiny else 10)
        self.quick_arrow_count.setEnabled(not tiny)
        self.engine_profile_label.setText(engine_profiles.summary(selected.identity))
        self.engine_capabilities.setText('One move · no evaluation' if tiny else '')
        self.strength_mode.setEnabled(stockfish)
        self.engine_elo.setRange(580,2640) if selected.kind=='gaia' else self.engine_elo.setRange(1320,3190)
        self.engine_skill.setMinimum(1 if selected.kind=='gaia' else 0)
        self.engine_strength_form.setRowVisible(self.strength_mode,stockfish)
        self.engine_strength_form.setRowVisible(self.engine_skill,stockfish and self.strength_mode.currentText()=='Skill level')
        self.engine_strength_form.setRowVisible(self.engine_elo,stockfish and self.strength_mode.currentText()=='Elo rating')
        self.engine_strength_form.setRowVisible(self.human_elo,selected.kind in ('maia2','maia3','allie','flounder','toby'))
        self.move_button.setText("Play suggestion" if self.maia_variation.isChecked() else "Play best")
        for field in (self.mode,self.seconds,self.depth,self.threads,self.hash_mb):
            visible = field in (self.seconds, self.threads) if toby else field in (self.seconds,self.depth) or not human and not tiny
            self.engine_limit_form.setRowVisible(field, visible)
        
        self.engine_skill.setEnabled(stockfish and self.strength_mode.currentText()=='Skill level')
        self.engine_elo.setEnabled(stockfish and self.strength_mode.currentText()=='Elo rating')
        self.human_elo.setEnabled(human or selected.kind in ('flounder','toby'))
        self.early_suggestions.setEnabled(True)
        self.early_suggestions.setToolTip("Shows each provider’s first available result, then fills in predicted replies. Non-streaming models must finish their first inference.")
        self.engine_search_note.setVisible(not human)
        self.engine_refresh_note.setText("Screen: 75 ms · one model prediction / position." if human else "Screen refresh: 45 ms target.")
        self.mode.setEnabled(not human and not tiny and not toby);self.hash_mb.setEnabled(not human and not tiny and not toby);self.threads.setEnabled(not human and not tiny)
        self.mode_changed()
        self.engine_settings_changed()
        if self._ready and self._monitoring:self.last_requested_fen=None

    def browse_custom_engine(self):
        path,_=QFileDialog.getOpenFileName(self,"Choose custom UCI executable")
        if path:self.custom_engine.setText(path);self.engine_configuration_changed()

    def open_engine_comparison(self,checked=False,show=True):
        if not hasattr(self,'comparison'):
            from .comparison import EngineComparison
            self.comparison=EngineComparison(self)
        if show:self.comparison.show();self.comparison.raise_()
        self.comparison.start()

    def browse_engine(self):
        self.stop()
        path, _ = QFileDialog.getOpenFileName(self, "Choose UCI executable")
        if path:
            self.stop()
            self.engine_path.setText(path)
            self.save()

    def install_engine(self):
        if getattr(self, "installing", False):
            return
        self.stop()
        self.status("Downloading verified official Stockfish… This may take a few minutes.")
        self.suggest_button.setEnabled(False)
        # Reuse a separate signal generation; installing never enables screen input.
        def work():
            try:
                from .installer import install_stockfish
                path = install_stockfish(data_dir() / "engine")
                result, error = {"installed_engine": str(path)}, ""
            except Exception as exc:
                result, error = None, str(exc)
            if not self.closing:
                try:
                    self.install_signals.complete.emit(0, result, error)
                except RuntimeError:
                    pass
        self.installing = True
        self.install_signals = EngineSignals(self)
        self.install_signals.complete.connect(self.engine_installed)
        threading.Thread(target=work, daemon=True).start()

    def engine_installed(self, _, result, error):
        self.installing = False
        self.suggest_button.setEnabled(True)
        if error:
            self.status(f"Download failed: {error}. You can browse to a manually installed UCI engine.")
        else:
            self.invalidate()
            self.engine_path.setText(result["installed_engine"])
            self.save()
            self.status("Stockfish installed. Ready to analyze.")

    def enable_hotkeys(self, enabled):
        if not enabled:
            self.hotkeys.stop()
            return
        try:
            self.hotkeys.start({key: field.text() for key, field in self.key_fields.items()})
            self.status("Global keybinds enabled.")
        except Exception as exc:
            self.global_keys.setChecked(False)
            self.status(f"Could not enable global keybinds: {exc}")

    def apply_keys(self):
        try:
            validate_keys({key: field.text() for key, field in self.key_fields.items()})
            if self.global_keys.isChecked():
                self.enable_hotkeys(True)
            self.rebuild_local_keys()
            self.save()
        except ValueError as exc:
            self.status(str(exc))

    def dispatch_local(self, action):
        if not self.global_keys.isChecked():
            self.dispatch(action)

    def dispatch(self, action):
        if self.closing:
            return
        if action == "stop":
            self.stop()
            return
        if QApplication.activeModalWidget():
            return
        if action == "suggest":
            self.suggest()
        elif action == "move":
            self.play_best()
        elif action == "watch":
            self.live_button.setChecked(not self.live_button.isChecked())
            self.toggle_live(self.live_button.isChecked())
        elif action == "scan":
            self.select_board(True)
        elif action == "stop":
            self.stop()
        elif action == "arrows":
            self.overlay_enabled.setChecked(not self.overlay_enabled.isChecked())
        elif action == "previous":self.history_previous()
        elif action == "next":self.history_next()
        elif action == "live":self.resume_live()

    def evaluation_settings_changed(self,*_):
        if not hasattr(self,'evaluations'):return
        kind=engine_library.ENTRIES[self.eval_engine.currentData()].kind
        for field in (self.eval_seconds,self.eval_depth):field.setEnabled(kind not in ('maia3','maia2'))
        self.eval_human_elo.setEnabled(kind in ('maia3','maia2'))
        self.evaluations.invalidate();self.queue_autosave()
        if self._ready:
            self.evaluations.request(self.tracker.board)
            for state in self.multi.states:
                if state.tracker:self.evaluations.request(state.tracker.board)
            self.evaluation_changed(self.tracker.board.fen())

    def evaluation_changed(self,fen):
        if self.closing:return
        if self.tracker.board.fen()==fen:
            if self.result:self.render_result(self.result)
            else:
                score=self.evaluations.score(self.tracker.board)
                if score['cp'] is not None or score['mate'] is not None or score.get('white_share') is not None:
                    self.eval_bar.cp,self.eval_bar.mate,self.eval_bar.white_share=score['cp'],score['mate'],score.get('white_share')
                self.eval_bar.update()
                perspective = 'White' if self.white_bottom else 'Black'
                shown = evaluation_text(score['cp'], score['mate'], score.get('white_share'), white_bottom=self.white_bottom)
                self.eval_label.setText(f"{score['provider']} · {shown} for {perspective}")
                self.update_screen_evaluation()
                self.refresh_coach()
        for state in self.multi.states:
            if state.tracker and state.tracker.board.fen()==fen:self.multi.render(state)

    def open_updates(self):
        from .updater import UpdateDialog
        if not hasattr(self,'update_dialog'):self.update_dialog=UpdateDialog(self)
        self.update_dialog.show();self.update_dialog.raise_();self.update_dialog.start_check()

    def help(self):
        if not hasattr(self,'help_dialog'):
            from .help_dialog import HelpDialog
            self.help_dialog=HelpDialog(self)
        self.help_dialog.show();self.help_dialog.raise_();self.help_dialog.search.setFocus()

    def source_controls(self):
        if self._ready and self.source.currentIndex()!=1 and hasattr(self,'lock_target') and self.lock_target.isChecked():self.lock_target.setChecked(False)
        self.lock_target.setEnabled(self.source.currentIndex()==1)
        self.screen_setup.setVisible(self.source.currentIndex()==1)
        self.monitor.setEnabled(self.source.currentIndex()==1)
        self.open_screenshot_button.setVisible(self.source.currentIndex()==2)
        self.capture_actions.setVisible(self.source.currentIndex()!=0)
        self.quick_scan_button.setText("Open screenshot…" if self.source.currentIndex() == 2 else "Scan now")
        live = self.source.currentIndex() == 1
        self.quick_arrows.setText("Screen arrows" if live else "Arrows")
        self.quick_arrows.setToolTip("Show arrows on the scanned board and in connected browser tabs."
                                     if live else "Show or hide arrows on this board.")
        self.turn.setEnabled(self.source.currentIndex()==1);self.position_turn_form.setRowVisible(self.turn,self.source.currentIndex()==1)
        self.move_button.setVisible(self.editable_position)
        self.arrange_position_controls()
        self.update_history_controls()

    def my_color_changed(self,enabled):
        if enabled:
            self.orientation.setCurrentIndex(0)
        self.orientation.setEnabled(not enabled)
        self.visual_settings_changed()
        self.refresh_board()

    def allowed_colors(self):
        if self.only_my_color.isChecked():
            return self.tracker.board.turn==self.white_bottom,False
        return ((self.show_white.isChecked(),self.show_black.isChecked()) if self.tracker.board.turn else
                (self.show_black.isChecked(),self.show_white.isChecked()))

    def remember_position(self):
        if self.source.currentIndex()!=1 or self._reviewing:return
        snapshot={'board':self.tracker.board.copy(),'white_bottom':self.white_bottom,'result':self.result}
        if self._history and self._history[-1]['board'].fen()==self.tracker.board.fen():
            self._history[-1]=snapshot
        else:
            self._history.append(snapshot)
        self._history_index=len(self._history)-1
        self.update_history_controls()

    def update_history_controls(self):
        if not hasattr(self,'previous_button'):return
        self.previous_button.setEnabled(not self.practice and self._history_index>0)
        self.next_button.setEnabled(self._reviewing and self._history_index<len(self._history)-1)
        self.resume_button.setEnabled(self.source.currentIndex()==1 and (self._reviewing or not self._monitoring))

    def review_position(self,index):
        if not 0<=index<len(self._history):
            self.status("No earlier observed position yet.")
            return
        self.stop()
        self._reviewing=True
        self._history_index=index
        snapshot=self._history[index]
        self.tracker=PositionTracker(snapshot['board'])
        self._white_bottom=snapshot['white_bottom']
        self.invalidate()
        self.refresh_board()
        self.result=snapshot['result']
        if self.result:self.render_result(self.result)
        self.update_history_controls()
        self.status(f"Reviewing position {index+1}/{len(self._history)} · live paused · Resume live to continue")

    def history_previous(self):
        if self.editable_position:
            self.undo()
            return
        self.review_position(self._history_index-1)

    def history_next(self):
        if self._reviewing:self.review_position(self._history_index+1)

    def resume_live(self):
        if self.source.currentIndex()!=1:return
        if self._history:
            snapshot=self._history[-1]
            self.tracker=PositionTracker(snapshot['board'])
            self._white_bottom=snapshot['white_bottom']
        self._reviewing=False
        self._history_index=len(self._history)-1
        self.invalidate()
        self.refresh_board()
        self.start_live()

    def rebuild_local_keys(self):
        for shortcut in self.local_shortcuts:shortcut.setEnabled(False);shortcut.deleteLater()
        self.local_shortcuts=[]
        for action,field in self.key_fields.items():
            combo=field.text().replace('<','').replace('>','')
            combo=combo.replace('cmd','Meta').replace('ctrl','Ctrl').replace('alt','Alt').replace('shift','Shift')
            shortcut=QShortcut(QKeySequence(combo),self)
            shortcut.activated.connect(lambda action=action:self.dispatch_local(action))
            self.local_shortcuts.append(shortcut)

    def closeEvent(self, event):
        if hasattr(self, 'permissions'): self.permissions.close()
        self.stop()
        self.save()
        self.closing = True
        self.timer.stop()
        if hasattr(self,'autosave_timer'):self.autosave_timer.stop()
        self.lookahead_dialog.close()
        self.settings_dialog.close()
        self.move_advantage.close_engine()
        self.coach_search.close_engine()
        self.threat_updates.close()
        if self.game_review is not None:
            self.game_review.close()
        if hasattr(self,'comparison'):self.comparison.close()
        if hasattr(self,'help_dialog'):self.help_dialog.close()
        if hasattr(self,'update_dialog'):self.update_dialog.close()
        if hasattr(self,'automatic_updates'):self.automatic_updates.close()
        if hasattr(self,'library_dialog'):self.library_dialog.close()
        self.hotkeys.stop()
        self.live_worker.close()
        self.screen_images.close()
        self.result_watcher.close()
        self.phone.close()
        self.reader_timer.stop()
        if self.browser_reader:self.browser_reader.close()
        self.prune_browser_coaches(set())
        self.multi.close()
        self.evaluations.close()
        self.extra_engines.close()
        self.engine_session.close()
        self.overlay.close();self.screen_eval.close()
        event.accept()
