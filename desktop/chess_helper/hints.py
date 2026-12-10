"""Steady provisional hints without delaying the first or final recommendation."""
from copy import deepcopy
import time


def ready_to_lock(result, lookahead):
    return not lookahead or not result.get('provisional') or result.get('primary_complete', False)

class LiveHintFilter:
    def __init__(self,hold=.25):self.hold=hold;self.reset()
    def reset(self):
        self.displayed=None;self.pending=None;self.since=0.;self.last_input=None
    @staticmethod
    def signature(result):
        return tuple((line['move'],line.get('reply_move','')) for line in result['lines'])
    def select(self,result,enabled,now=None):
        if result is None:return None
        if not enabled:
            self.reset();return result
        if self.displayed and self.displayed['fen']!=result['fen']:self.reset()
        if result is self.last_input:return self.displayed
        self.last_input=result;now=time.monotonic() if now is None else now
        key=self.signature(result)
        if (self.displayed is None or not result.get('provisional') or result.get('primary_complete')
                or len(key) > len(self.displayed['lines']) or key == self.signature(self.displayed)):
            self.displayed=deepcopy(result);self.pending=None
        elif key!=self.pending:self.pending=key;self.since=now
        elif now-self.since>=self.hold:self.displayed=deepcopy(result);self.pending=None
        merge_continuation(self.displayed,result)
        return self.displayed


def merge_continuation(displayed,incoming):
    if not displayed or not incoming or displayed.get('fen')!=incoming.get('fen'):return
    by_move={line['move']:line for line in incoming.get('lines',[])}
    for line in displayed.get('lines',[]):
        newer=by_move.get(line['move'])
        if not newer:
            continue
        old_length, new_length = len(line.get('pv_moves', [])), len(newer.get('pv_moves', []))
        if new_length > old_length:
            for key in ('pv','pv_moves','reply','reply_move','reply_simple','future_move','future_simple'):
                if key in newer:line[key]=newer[key]
        if new_length >= old_length:
            for key in ('prediction', 'reply_status'):
                if key in newer:
                    line[key] = newer[key]


def merge_locked_suggestions(locked, incoming, count):
    """Keep each visible choice in its original slot and fill unshown slots as data arrives."""
    merge_continuation(locked, incoming)
    moves = {line['move'] for line in locked['lines']}
    for line in incoming['lines']:
        if len(locked['lines']) >= count:
            break
        if line['move'] not in moves:
            locked['lines'].append(deepcopy(line))
            moves.add(line['move'])
    locked['continuation_pending'] = incoming.get('continuation_pending', False)
