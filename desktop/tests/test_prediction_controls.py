from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
import chess,chess.engine,pytest
from chess_helper.core import SearchSettings
from chess_helper.engine import EngineJob, EngineSession, summarize
from chess_helper.app import MainWindow


@pytest.mark.parametrize("kind", ["maia2", "maia3"])
def test_maia_keeps_policy_rank_when_the_comparison_inherits_a_playing_style(kind):
    board = chess.Board()
    preferred, alternative = map(chess.Move.from_uci, ("e2e4", "g1f3"))

    class Analysis:
        multipv = [
            {"pv": [preferred], "score": chess.engine.PovScore(chess.engine.Cp(10), chess.WHITE)},
            {"pv": [alternative], "score": chess.engine.PovScore(chess.engine.Cp(60), chess.WHITE)},
        ]

        def __iter__(self):
            return iter(self.multipv)

        def wait(self):
            return SimpleNamespace(move=preferred)

    options = {}

    def analyze(position, limit, *, multipv):
        assert position == board
        assert multipv == 2 and limit.nodes == 1
        return nullcontext(Analysis())

    engine = SimpleNamespace(options={"MultiPV": SimpleNamespace(max=10), "Elo": None, "Temperature": None},
                             id={"name": "Maia fixture"}, configure=options.update, analysis=analyze)
    settings = SearchSettings(engine_kind=kind, multipv=2, style="Aggressive", human_elo=2000)
    result = EngineJob()._search_once(engine, board, settings)
    assert [line["move"] for line in result["lines"]] == ["e2e4", "g1f3"]
    assert result["chosen_move"] == "e2e4"
    assert result["configuration"]["style"] == "Balanced"
    assert options == {"Elo": 2000, "Temperature": 0}


def test_maia_variation_uses_the_sample_even_outside_the_returned_ranks():
    board = chess.Board()
    top, lower, sample = map(chess.Move.from_uci, ("e2e4", "g1f3", "d2d4"))

    class Analysis:
        multipv = [{"pv": [move], "score": chess.engine.PovScore(chess.engine.Cp(10), chess.WHITE)}
                   for move in (top, lower)]
        chosen = sample

        def __iter__(self):
            return iter(self.multipv)

        def wait(self):
            return SimpleNamespace(move=self.chosen)

    analysis = Analysis()
    options = {}
    engine = SimpleNamespace(options={"MultiPV": SimpleNamespace(max=10), "Temperature": None, "TopP": None},
                             id={"name": "Maia fixture"}, configure=options.update,
                             analysis=lambda *args, **kwargs: nullcontext(analysis))
    job = EngineJob()
    job.session = EngineSession()
    settings = SearchSettings(engine_kind="maia3", engine_id="maia3", multipv=2, maia_variation=True)
    first = job._search_once(engine, board, settings)
    assert first["recommendation_type"] == "Maia sampled move"
    assert options == {"Temperature": 1, "TopP": .95}
    assert [line["move"] for line in first["lines"]] == ["d2d4", "e2e4"]
    assert first["lines"][0]["score"] == "—"
    analysis.chosen = lower
    second = job._search_once(engine, board, settings)
    assert second["chosen_move"] == first["chosen_move"] == "d2d4"


def test_human_variation_is_available_and_saved_across_engines(qt):
    from chess_helper.engine_library import ENTRIES
    window = MainWindow()
    try:
        assert not window.maia_variation.isChecked()
        window.maia_variation.setChecked(True)
        for index, entry in enumerate(ENTRIES):
            window.engine_kind.setCurrentIndex(index)
            assert window.maia_variation.isEnabled(), entry.label
            assert window.search_settings().maia_variation
            assert window.move_button.text() == "Play suggestion"
        window.save(quiet=True)
        window.maia_variation.setChecked(False)
        window.restore()
        assert window.maia_variation.isChecked()
    finally:
        window.close()


def test_scored_variation_recommends_the_alternative_and_keeps_the_full_strength_evaluation(monkeypatch):
    from chess_helper import human_variation
    board = chess.Board()
    preferred, alternate, answer = map(chess.Move.from_uci, ("e2e4", "d2d4", "d7d5"))
    infos = [
        {"pv": [preferred], "score": chess.engine.PovScore(chess.engine.Cp(30), chess.WHITE)},
        {"pv": [alternate, answer], "score": chess.engine.PovScore(chess.engine.Cp(20), chess.WHITE)},
    ]

    class Analysis:
        multipv = infos

        def __iter__(self):
            return iter(infos)

        def wait(self):
            return SimpleNamespace(move=preferred)

    def analyze(position, limit, *, multipv):
        assert multipv == human_variation.CANDIDATES
        return nullcontext(Analysis())

    monkeypatch.setattr(human_variation, "choose", lambda position, lines, *args, **kwargs: lines[1])
    engine = SimpleNamespace(options={"MultiPV": SimpleNamespace(max=10)}, id={"name": "Stockfish"},
                             configure=lambda _: None, analysis=analyze)
    result = EngineJob()._search_once(engine, board, SearchSettings(multipv=1, maia_variation=True))
    assert result["chosen_move"] == "d2d4"
    assert result["evaluation"]["move"] == "e2e4"
    assert result["lines"][0]["pv_moves"] == ["d2d4"]


def test_single_move_variation_avoids_allowing_mate_in_one():
    import random
    from chess_helper.human_variation import choose

    board = chess.Board()
    for san in ("e4", "e5", "Bc4", "Nc6", "Qh5"):
        board.push_san(san)
    preferred = {"pv": [chess.Move.from_uci("g7g6")]}
    sampled = {choose(board, [preferred], "tiny17", 1500, rng=random.Random(seed))["pv"][0]
               for seed in range(100)}
    assert len(sampled) > 1
    for move in sampled:
        after = board.copy()
        after.push(move)
        for reply in list(after.legal_moves):
            after.push(reply)
            assert not after.is_checkmate()
            after.pop()


@pytest.mark.parametrize('kind',['maia2','maia3','tiny17'])
def test_prediction_length_changes_real_number_of_provider_calls(monkeypatch,kind):
    job=EngineJob();calls=[]
    def one(engine,board,settings):
        calls.append(board.fen());move=next(iter(board.legal_moves));r=summarize(board,[{'pv':[move]}],'provider',allow_unscored=True);r['elapsed']=0;return r
    monkeypatch.setattr(job,'_search_once',one)
    result=job._search(None,chess.Board(),SearchSettings(engine_kind=kind,prediction_plies=5,prediction_seconds=3))
    assert len(calls)==5 and len(result['lines'][0]['pv_moves'])==5
    assert result['prediction']['completed_plies']==5
    calls.clear();job._search(None,chess.Board(),SearchSettings(engine_kind=kind,prediction_plies=1))
    assert len(calls)==1

@pytest.mark.parametrize("budget,expected_passes", [(.1, 2), (.5, 2)])
def test_reply_budget_stops_new_passes_without_hiding_primary_move(monkeypatch, budget, expected_passes):
    import chess_helper.engine as module
    clock=[0.];calls=[];job=EngineJob();updates=[]
    monkeypatch.setattr(module.time,'monotonic',lambda:clock[0]);job.on_update=lambda r:updates.append(deepcopy(r))
    def one(engine,board,settings):
        calls.append(settings);clock[0]+=.3;r=summarize(board,[{'pv':[next(iter(board.legal_moves))]}],'Maia',allow_unscored=True);r['elapsed']=.3;return r
    monkeypatch.setattr(job,'_search_once',one)
    r=job._search(None,chess.Board(),SearchSettings(engine_kind='maia3',prediction_plies=8,prediction_seconds=budget))
    assert len(calls)==expected_passes and r['prediction']['budget_exhausted']
    assert len(updates[0]['lines'][0]['pv_moves'])==1
    assert all(u['lines'][0]['move']==r['lines'][0]['move'] for u in updates)
    assert all(settings.seconds <= budget for settings in calls[1:])

def test_maia_controls_sync_and_save_without_enabling_fake_depth(qt):
    w=MainWindow()
    try:
        from chess_helper.engine_library import ENTRIES
        for identity in ('maia2','maia3','tiny17'):
            match=next((i for i,e in enumerate(ENTRIES) if e.identity==identity),None)
            if match is None:continue
            w.engine_kind.setCurrentIndex(match)
            w.phone.apply_settings({'prediction_plies':7,'prediction_seconds':1.7})
            s=w.search_settings();assert s.prediction_plies==7 and s.prediction_seconds==1.7
            assert w.prediction_plies.isEnabled() and w.prediction_seconds.isEnabled()
            assert not w.depth.isEnabled()
            if identity.startswith('maia'):assert not w.seconds.isEnabled()
        w.save(quiet=True);w.restore();assert w.search_settings().prediction_plies==7
        values,schema=w.phone.schema();assert values['prediction_seconds']==1.7
        w.predict_continuations.setChecked(False);assert not w.prediction_plies.isEnabled()
    finally:w.close()

def test_phone_does_not_finish_when_only_partial_recommendation_is_ready(qt):
    w=MainWindow()
    try:
        a=w.phone.analysis;a.state={'status':'thinking'};g=a.generation
        a.finish(g,'evaluation',{'lines':[{}]},'',True)
        a.finish(g,'recommendation',{'lines':[{}],'continuation_pending':True},'',False)
        assert a.state['status']=='thinking'
        a.finish(g,'recommendation',{'lines':[{}],'continuation_pending':False},'',True)
        assert a.state['status']=='ready'
    finally:w.close()

def test_reply_failure_retains_valid_primary_recommendation(monkeypatch):
    job=EngineJob();calls=[]
    def one(engine,board,settings):
        calls.append(1)
        if len(calls)>1:raise ValueError('No follow-up move')
        r=summarize(board,[{'pv':[chess.Move.from_uci('e2e4')]}],'bot',allow_unscored=True);r['elapsed']=0;return r
    monkeypatch.setattr(job,'_search_once',one)
    r=job._search(None,chess.Board(),SearchSettings(engine_kind='tiny17'))
    assert r['lines'][0]['move']=='e2e4' and r['prediction']['error']=='No follow-up move'


def test_coach_fills_missing_replies_for_each_candidate(monkeypatch):
    job = EngineJob()
    calls = []
    updates = []
    job.on_update = updates.append

    def search(_, board, settings):
        calls.append((board.peek().uci() if board.move_stack else None, settings.multipv))
        paths = (("e2e4", "e7e5"), ("d2d4",), ("g1f3",)) if board.turn else (("e7e5",),)
        return summarize(board, [{"pv": [chess.Move.from_uci(uci) for uci in path]} for path in paths],
                         "Test Coach", allow_unscored=True)

    monkeypatch.setattr(job, "_search_once", search)
    result = job._search(None, chess.Board(), SearchSettings(multipv=3, prediction_plies=2))
    assert calls == [(None, 3), ("d2d4", 1), ("g1f3", 1)]
    assert [line["reply_move"] for line in result["lines"]] == ["e7e5", "e7e5", "e7e5"]
    assert updates and updates[0]["continuation_pending"]


def test_each_candidate_can_extend_beyond_twelve_legal_plies(monkeypatch):
    job = EngineJob()
    updates = []
    job.on_update = updates.append

    def search(_, board, settings):
        moves = list(board.legal_moves)
        return summarize(board, [{'pv': [move]} for move in moves[:settings.multipv]], 'test engine', allow_unscored=True)

    monkeypatch.setattr(job, '_search_once', search)
    board = chess.Board()
    result = job._search(None, board, SearchSettings(multipv=3, prediction_plies=16))
    assert len(result['lines']) == 3
    assert [len(line['pv_moves']) for line in updates[0]['lines']] == [1, 1, 1]
    assert all(updates[0]['lines'][i]['move'] == result['lines'][i]['move'] for i in range(3))
    for line in result['lines']:
        position = board.copy()
        assert len(line['pv_moves']) == 16
        for move in line['pv_moves']:
            position.push_uci(move)


def test_illegal_tail_is_never_published_as_a_reply():
    board = chess.Board()
    r = summarize(board, [{'pv': [chess.Move.from_uci(move) for move in ('d2d4', 'd4d5', 'g8f6')]}],
                  'engine with invalid tail', allow_unscored=True)
    assert r['lines'][0]['pv_moves'] == ['d2d4']
    assert r['lines'][0]['reply_move'] == ''


def test_lookahead_is_available_from_board_toolbar(qt):
    window = MainWindow()
    try:
        window.show()
        for compact in (False, True):
            window.toggle_compact(compact)
            window.resize(window.minimumSize())
            for page in (0, 1):
                window.workspace_stack.setCurrentIndex(page)
                qt.processEvents()
                assert window.lookahead_button.isVisible()
                container = window.workspace_toolbar if compact else window.analysis_options_bar
                preceding = window.stop_button if compact else window.quick_arrows
                assert window.lookahead_button.parentWidget() is container
                assert container.rect().contains(window.lookahead_button.geometry())
                assert preceding.geometry().right() < window.lookahead_button.geometry().left()

            for length in (4, 6):
                board_page = window.workspace_stack.currentWidget()
                window.lookahead_button.click()
                assert window.lookahead_dialog.isVisible()
                assert qt.activeModalWidget() is None
                assert not window.settings_dialog.isVisible()
                assert window.workspace_stack.currentWidget() is board_page
                for control in (window.predict_continuations, window.prediction_plies,
                                window.prediction_seconds, window.lookahead_color,
                                window.lookahead_my_numbers):
                    assert window.lookahead_dialog.isAncestorOf(control)
                    assert control.isVisible()
                window.prediction_plies.setValue(length)
                window.lookahead_dialog.accept()
                assert not window.lookahead_dialog.isVisible()
                assert window.prediction_group.isAncestorOf(window.prediction_plies)

            window.lookahead_button.click()
            window.open_engine_settings()
            assert not window.lookahead_dialog.isVisible()
            assert window.settings_tabs.currentWidget() is window.engine_settings_page
            assert window.prediction_plies.isVisible()
            assert window.prediction_plies.value() == 6
            window.settings_dialog.hide()
    finally:
        window.close()


@pytest.mark.parametrize("white_bottom,expected", [
    (True, ["1", None, "2", None, "3", None]),
    (False, [None, "1", None, "2", None, "3"]),
])
def test_six_ply_line_text_and_numbered_preview_arrows(qt, monkeypatch, white_bottom, expected):
    window = MainWindow()
    try:
        board = chess.Board()
        moves = [chess.Move.from_uci(uci) for uci in
                 ("e2e4", "c7c5", "g1f3", "d7d6", "d2d4", "c5d4")]
        result = summarize(board, [{"pv": moves}], "Test", allow_unscored=True)
        monkeypatch.setattr(window, "displayed_result", lambda _: result)
        monkeypatch.setattr(window, "allowed_colors", lambda: (True, True))
        window.stop()
        window.overlay_enabled.setChecked(True)
        window.show_reply.setChecked(True)
        window.rank_best.setChecked(True)
        window.stick_to_move.setChecked(False)
        window.predict_continuations.setChecked(True)
        window.prediction_plies.setValue(6)
        window._white_bottom = white_bottom
        window.repaint_board_visuals()
        assert "6 plies" in window.predicted_line.text()
        assert window.predicted_line.text().endswith("cxd4")
        assert [(arrow["move"], arrow["label"], arrow["dashed"]) for arrow in window.board_view.arrows] == [(move, str(i), True) for i, move in enumerate(moves, 1)]
        window.toggle_compact(True)
        assert [arrow["move"] for arrow in window.board_view.arrows] == moves
        window.lookahead_button.click()
        window.lookahead_my_numbers.click()
        assert [arrow["label"] for arrow in window.board_view.arrows] == expected
        assert [arrow["move"] for arrow in window.board_view.arrows] == moves
        assert "6 plies" in window.predicted_line.text()
        window.save(quiet=True)
        window.lookahead_my_numbers.click()
        assert [arrow["label"] for arrow in window.board_view.arrows] == list("123456")
        window.restore()
        assert window.lookahead_my_numbers.isChecked()
    finally:
        window.close()


def test_refreshing_lookahead_extends_the_same_recommendation_after_a_cold_model(monkeypatch):
    board = chess.Board()
    job = EngineJob()
    moves = ["e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6"]
    job.previous_recommendation = summarize(board, [{"pv": [chess.Move.from_uci(uci) for uci in moves[:3]]}],
                                            "Fixture", allow_unscored=True)
    job.previous_recommendation["elapsed"] = 10.
    calls = []

    def followup(engine, position, settings):
        calls.append(position.ply())
        move = chess.Move.from_uci(moves[position.ply()])
        return summarize(position, [{"pv": [move]}], "Fixture", allow_unscored=True)

    monkeypatch.setattr(job, "_search_once", followup)
    result = job._search(None, board, SearchSettings(engine_kind="maia3", prediction_plies=6))
    assert calls == [3, 4, 5]
    assert result["lines"][0]["pv_moves"] == moves


def test_four_to_six_shares_reply_time_across_both_missing_moves(monkeypatch):
    from chess_helper import engine

    board = chess.Board()
    job = EngineJob()
    moves = list(map(chess.Move.from_uci, ("e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6")))
    job.previous_recommendation = summarize(board, [{"pv": moves[:4]}], "Fixture", allow_unscored=True)
    now = 0.
    slices = []
    updates = []
    job.on_update = updates.append

    def search_once(_, position, limits):
        nonlocal now
        slices.append(limits.seconds)
        now += limits.seconds + .005
        return summarize(position, [{"pv": [moves[position.ply()]]}], "Fixture", allow_unscored=True)

    monkeypatch.setattr(engine.time, "monotonic", lambda: now)
    monkeypatch.setattr(job, "_search_once", search_once)
    result = job._search(None, board, SearchSettings(seconds=1., prediction_plies=6, prediction_seconds=.3))
    assert slices == pytest.approx([.15, .145])
    assert [len(update["lines"][0]["pv_moves"]) for update in updates] == [4]
    assert result["lines"][0]["pv_moves"] == [move.uci() for move in moves]
    assert not result["prediction"]["budget_exhausted"]
