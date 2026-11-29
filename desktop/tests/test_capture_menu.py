import sys

import chess
import cv2
import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox

from chess_helper import screen_images
from chess_helper.app import MainWindow
from chess_helper.capture import BoardRegion
from chess_helper.direct_boards import exact_read
from chess_helper.live import LiveWorker
from test_app_engine import wait


@pytest.fixture
def window(qt, monkeypatch):
    window = MainWindow()
    monkeypatch.setattr(window, "start_live", lambda **kwargs: None)
    monkeypatch.setattr(window, "request_scan", lambda **kwargs: None)
    monkeypatch.setattr(window, "suggest", lambda **kwargs: None)
    window.show()
    qt.processEvents()
    try:
        yield window
    finally:
        window.close()


def click_capture(window, text):
    assert window.capture_actions.isVisible()
    menu = window.capture_actions.menu()
    action = next(item for item in menu.actions() if item.text() == text)
    menu.popup(window.capture_actions.mapToGlobal(QPoint(0, window.capture_actions.height())))
    QApplication.processEvents()
    assert action.isEnabled()
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())


def install_crop_interaction(monkeypatch, pick_detection=False):
    original_dialog = screen_images.CropDialog

    class TestCrop(original_dialog):
        def exec(self):
            def drag_board():
                rect = self.canvas.image_rect()
                if pick_detection and self.canvas.detections:
                    QTest.mouseClick(self.canvas, Qt.MouseButton.LeftButton, pos=rect.center().toPoint())
                    self.accept()
                    return
                first = QPoint(int(rect.left() + 2), int(rect.top() + 2))
                last = QPoint(int(rect.right() - 2), int(rect.bottom() - 2))
                QTest.mousePress(self.canvas, Qt.MouseButton.LeftButton, pos=first)
                QTest.mouseMove(self.canvas, last)
                QTest.mouseRelease(self.canvas, Qt.MouseButton.LeftButton, pos=last)
                if self.canvas.selection is None:
                    self.reject()
                else:
                    self.accept()

            QTimer.singleShot(10, drag_board)
            return super().exec()

    monkeypatch.setattr(screen_images, "CropDialog", TestCrop)


def test_capture_menu_can_choose_other_live_board_then_freeze_and_resume(window, qt, monkeypatch):
    window.source.setCurrentIndex(1)
    window._monitoring = True
    first = chess.Board()
    other = chess.Board()
    other.push_san("d4")
    batch = [(f"browser:qa:{index}", "Fixture", exact_read(board.fen(), True, f"browser:qa:{index}"), 256, 256)
             for index, board in enumerate((first, other))]
    window.live_finished(window._live_token, batch, "")
    window.live_finished(window._live_token, batch, "")
    window.show_all_boards(True)
    assert window.workspace_stack.currentIndex() == 1
    assert window.tracker.board.fen() == first.fen()
    monkeypatch.setattr(QInputDialog, "getItem", lambda _parent, _title, _label, items, *_: (items[-1], True))
    click_capture(window, "Choose a detected board…")
    assert window.workspace_stack.currentIndex() == 0
    assert window.tracker.board.fen() == other.fen()
    assert window.region.screen_name == "browser:qa:1"
    click_capture(window, "Freeze frame")
    assert window.source.currentIndex() == 2 and window.editable_position
    assert window.tracker.board.fen() == other.fen()
    window.tracker.board.push_san("Nf6")
    click_capture(window, "Resume live screen")
    assert window.source.currentIndex() == 1
    assert window.tracker.board.fen() == other.fen()
    assert window.region.screen_name == "browser:qa:1"
    window.live_finished(window._live_token, batch, "")
    assert window.tracker.board.fen() == other.fen()
    assert [state.region.screen_name for state in window.multi.states] == ["browser:qa:0"]


def test_capture_menu_opens_an_image_and_picks_each_detected_board(window, qt, monkeypatch, render_board, tmp_path):
    first = chess.Board()
    second = chess.Board()
    second.push_san("e4")
    image = np.full((580, 1160, 3), 30, dtype=np.uint8)
    image[30:542, 30:542] = render_board(first)
    image[30:542, 600:1112] = render_board(second)
    path = tmp_path / "boards.png"
    assert cv2.imwrite(str(path), image)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))
    choose_index = 0

    def choose(_parent, _title, label, items, *_):
        return (items[choose_index] if label == "Board" else "White", True)

    monkeypatch.setattr(QInputDialog, "getItem", choose)
    window.source.setCurrentIndex(2)
    click_capture(window, "Open screenshot…")
    wait(qt, lambda: window.editable_position)
    assert len(window.screen_images.images) == 2
    started = window.tracker.board.board_fen()
    choose_index = 1
    click_capture(window, "Choose a detected board…")
    assert {started, window.tracker.board.board_fen()} == {first.board_fen(), second.board_fen()}


@pytest.mark.parametrize("label", ["Capture a display…", "Capture a board region…"])
def test_capture_menu_reads_display_and_selected_region(window, qt, monkeypatch, render_board, label):
    install_crop_interaction(monkeypatch, pick_detection=True)
    monkeypatch.setattr(screen_images, "capture", lambda _: render_board(chess.Board()))
    window.source.setCurrentIndex(1)
    click_capture(window, label)
    wait(qt, lambda: window.source.currentIndex() == 2 and window.editable_position)
    assert window.tracker.board.board_fen() == chess.Board().board_fen()
    assert window.isVisible()


def test_capture_menu_registers_and_removes_manual_region(window, qt, monkeypatch, render_board):
    install_crop_interaction(monkeypatch)
    monkeypatch.setattr(screen_images, "capture", lambda _: render_board(chess.Board()))
    monkeypatch.setattr(QInputDialog, "getItem", lambda _parent, _title, _label, items, *_: (items[0], True))
    window.source.setCurrentIndex(1)
    click_capture(window, "Track a board region…")
    wait(qt, lambda: bool(window.multi.manual_regions))
    region, = window.multi.manual_regions
    assert region.size > 400 and region in window.multi.regions()
    click_capture(window, "Stop tracking a region…")
    assert not window.multi.manual_regions
    assert "Stopped tracking Region 1" in window.status_label.text()


def test_capture_menu_inspects_partial_board_without_replacing_it(window, qt, monkeypatch, render_board, tmp_path):
    install_crop_interaction(monkeypatch)
    path = tmp_path / "partial.png"
    assert cv2.imwrite(str(path), render_board(chess.Board())[:256, :256])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))
    original_exec = QDialog.exec

    def confirm_locate_squares(dialog):
        if dialog.windowTitle() == "Locate the visible squares":
            QTimer.singleShot(0, dialog.accept)
        return original_exec(dialog)

    monkeypatch.setattr(QDialog, "exec", confirm_locate_squares)
    reports = []
    monkeypatch.setattr(QMessageBox, "information", lambda _, title, body: reports.append((title, body)))
    window.source.setCurrentIndex(1)
    click_capture(window, "Inspect a partial board image…")
    wait(qt, lambda: bool(reports))
    assert reports[0][0] == "Visible squares"
    assert "a8 · Black rook" in reports[0][1]
    assert "Other squares are unknown" in reports[0][1]
    assert window.source.currentIndex() == 1 and window.snapshot is None


@pytest.mark.skipif(sys.platform != "darwin", reason="Exercises native Mac window selection")
def test_capture_menu_reads_selected_window(window, qt, monkeypatch, render_board):
    from chess_helper import mac_capture

    board = chess.Board()
    board.push_san("d4")
    frame = render_board(board)
    monkeypatch.setattr(mac_capture, "visible_windows", lambda: [(17, "Fixture", "Board")])
    seen = []

    def capture(window_id, cancelled):
        seen.append(window_id)
        return frame

    monkeypatch.setattr(mac_capture, "capture_window", capture)
    monkeypatch.setattr(QInputDialog, "getItem", lambda _parent, _title, label, items, *_:
                        (items[0] if label == "Window" else "Black", True))
    window.source.setCurrentIndex(1)
    click_capture(window, "Capture a window…")
    wait(qt, lambda: window.source.currentIndex() == 2)
    assert seen == [17]
    assert window.tracker.board.board_fen() == board.board_fen()


def test_manual_region_is_read_alongside_the_browser_connector(qt, render_board):
    worker = LiveWorker()
    reports = []
    worker.signals.completed.connect(lambda *report: reports.append(report))
    board = chess.Board()
    board.push_san("d4")
    frame = render_board(board)
    direct = (("browser:qa:0", "Browser", exact_read(chess.STARTING_FEN, True, "browser:qa:0"), 256, 256),)
    worker.provider = lambda: direct
    region = BoardRegion("physical", 512, 512, 0, 0, 512)
    try:
        worker.submit(1, [("physical", "Fixture display", frame)], manual_regions=(region,))
        wait(qt, lambda: reports)
        _, answers, error = reports[0]
        assert not error
        assert [answer[0] for answer in answers] == ["browser:qa:0", "physical"]
    finally:
        worker.close()
