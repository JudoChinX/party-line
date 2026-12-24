"""Tests for staying at the transfer speed and for sending a file to the card, against the fake RT4K."""

from __future__ import annotations

import dataclasses
import hashlib
from types import SimpleNamespace
from typing import Iterator

import pytest

from party_line import commands
from party_line import port
from party_line import rtl1
from party_line import session
from tests.fake_rt4k import NONCE
from tests.fake_rt4k import FakeRT4K

GET = commands.BY_NAME['get']
OSD = commands.BY_NAME['osd']
VER = commands.BY_NAME['ver']
# No row of the package uploads; the tests have their own.
PUT = commands.Command(
    'put-test',
    'put {size} {digest} {}',
    commands.KIND_UPLOAD,
    'A test row.',
    commands.parse_nothing,
    'PATH',
    commands.validate_card_path,
)


@pytest.fixture(name='link')
def _link(rt4k: FakeRT4K) -> Iterator[session.Session]:
    """A session on the fake's tty, opened the way the package opens it."""
    assert rt4k.running
    path, _ = port.find_tty()
    assert path is not None
    fd = port.open_tty(path)
    port.set_baud(fd, 2000000)
    opened = session.Session(fd)
    opened.baud = session.RUN_BAUD
    yield opened
    opened.close()


def test_a_stay_inside_a_stay_changes_no_speed(rt4k: FakeRT4K, link: session.Session) -> None:
    """Transfers inside a stay share its one switch up and one switch back."""
    rt4k.files['/a.bin'] = b'abc'
    with link.transfer():
        assert link.fetch(GET, '/a.bin').content == b'abc'
        link.download(OSD)
        assert rt4k.baud == session.TRANSFER_BAUD
    assert [rt4k.lines.count(line) for line in ('baud 1000000', 'baud 2000000')] == [1, 1]
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_stay_that_cannot_begin_leaves_the_next_one_to_begin(rt4k: FakeRT4K, link: session.Session) -> None:
    """A switch the unit does not confirm counts as no stay."""
    rt4k.faults.confirm = False
    with pytest.raises(session.SessionError, match='did not confirm'):
        with link.transfer():
            pytest.fail('the work must not run')
    rt4k.faults.confirm = True
    with link.transfer():
        assert (rt4k.rate, link.baud) == (session.TRANSFER_BAUD,) * 2
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_failure_in_an_inner_stay_comes_back_once(rt4k: FakeRT4K, link: session.Session) -> None:
    """The error passes out through both, and only the outer one switches back."""
    with pytest.raises(KeyError):
        with link.transfer():
            with link.transfer():
                raise KeyError('inner')
    assert rt4k.lines.count('baud 2000000') == 1
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_a_stay_on_a_closed_port_ends_quietly(rt4k: FakeRT4K, link: session.Session) -> None:
    """A port closed inside a stay is not written to on the way out."""
    with link.transfer():
        sent = list(rt4k.lines)
        link.close()
    assert rt4k.lines == sent
    assert link.notes == []


def _wire(content: bytes, path: str = '/a.bin') -> str:
    """The line an upload of content to path sends."""
    return f'put {len(content)} {hashlib.sha256(content).hexdigest()} {path}'


def _kinds(rt4k: FakeRT4K) -> list[int]:
    """The types of the frames the unit received."""
    return [frame.kind for frame in rt4k.frames]


@pytest.fixture(name='writes')
def _writes(monkeypatch: pytest.MonkeyPatch, clock: SimpleNamespace) -> list[tuple[float, bytes]]:
    """Every write the session makes, with the virtual time it was made at."""
    made: list[tuple[float, bytes]] = []
    write = getattr(session.Session, '_write')

    def recorded(link: session.Session, data: bytes) -> None:
        made.append((clock.now[0], data))
        write(link, data)

    monkeypatch.setattr(session.Session, '_write', recorded)
    return made


def _abort_at(writes: list[tuple[float, bytes]]) -> int:
    """Which write was the one abort frame."""
    found = [at for at, (_, data) in enumerate(writes) if data[:2] == rtl1.MAGIC and data[6] == rtl1.TYPE_ABORT]
    assert len(found) == 1
    return found[0]


_sizes = {'empty': 0, 'one_byte': 1, 'one_frame': 2048, 'a_byte_over_one_frame': 2049, 'five_frames': 10000}


@pytest.mark.parametrize('size', _sizes.values(), ids=list(_sizes))
def test_a_file_arrives_whole(rt4k: FakeRT4K, link: session.Session, size: int) -> None:
    """Plain data frames in sequence, an empty one to end, no acknowledgement, and the speed back."""
    content = (bytes(range(251)) * 40)[:size]
    assert link.upload(PUT, '/a.bin', content).lines == ['put done']
    assert rt4k.files['/a.bin'] == content
    chunks = [content[at : at + 2048] for at in range(0, size, 2048)] + [b'']
    assert [(frame.kind, frame.nonce, frame.seq, frame.payload) for frame in rt4k.frames] == [
        (rtl1.TYPE_DATA, NONCE, seq, chunk) for seq, chunk in enumerate(chunks)
    ]
    assert rt4k.lines == ['baud 1000000', 'baud ok', _wire(content), 'baud 2000000', 'baud ok']
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_the_sequence_wraps_at_256(rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """The 257th frame is number 0 again."""
    monkeypatch.setattr(rtl1, 'MAX_PAYLOAD', 16)
    content = bytes(range(256)) * 16
    link.upload(PUT, '/a.bin', content)
    assert [frame.seq for frame in rt4k.frames] == [*range(256), 0]
    assert rt4k.files['/a.bin'] == content


def test_a_refusal_behind_the_bytes_of_a_nak_ends_the_upload(
    rt4k: FakeRT4K, link: session.Session, writes: list[tuple[float, bytes]]
) -> None:
    """The unit's line follows a binary frame with no line break between; it is still seen, and nothing is aborted."""
    rt4k.faults.writes.nak_at = 2
    with pytest.raises(session.RefusedError) as caught:
        link.upload(PUT, '/a.bin', bytes(10000))
    assert caught.value.lines == ['put fail: seq']
    assert _kinds(rt4k) == [rtl1.TYPE_DATA] * 2
    assert '/a.bin' not in rt4k.files
    frame = max(at for at, (_, data) in enumerate(writes) if data[:2] == rtl1.MAGIC)
    assert writes[frame + 1][1] == b'\r\n'
    assert writes[frame + 1][0] - writes[frame][0] >= session.UPLOAD_DRAIN_S


def test_a_unit_that_gives_up_midway_is_refused_without_an_abort(rt4k: FakeRT4K, link: session.Session) -> None:
    """The unit has already ended the upload, so it is not told to."""
    rt4k.faults.writes.timeout_after = 2
    with pytest.raises(session.RefusedError) as caught:
        link.upload(PUT, '/a.bin', bytes(10000))
    assert caught.value.lines == ['put timeout']
    assert _kinds(rt4k) == [rtl1.TYPE_DATA] * 2
    assert link.send(VER).lines[0].startswith('RT4KPRO')


_damaged_end_cases = {
    'a_byte_lost': 'put d\x00ne',
    'more_after_done': 'put done x',
    'a_cut_off_refusal': 'put fai',
    'a_second_ready': 'put ready nonce=0x5B16',
}


@pytest.mark.parametrize('said', _damaged_end_cases.values(), ids=list(_damaged_end_cases))
def test_a_damaged_end_of_an_upload_is_not_a_refusal(
    rt4k: FakeRT4K, link: session.Session, writes: list[tuple[float, bytes]], said: str
) -> None:
    """The unit may have stored the file, so the outcome is unknown; it has ended the upload, so nothing aborts it."""
    rt4k.faults.writes.done_says = said
    with pytest.raises(session.SessionError, match='whether the file was stored is not known') as caught:
        link.upload(PUT, '/a.bin', b'abc')
    assert not isinstance(caught.value, session.RefusedError)
    assert rt4k.files['/a.bin'] == b'abc'
    assert _kinds(rt4k) == [rtl1.TYPE_DATA] * 2
    frame = max(at for at, (_, data) in enumerate(writes) if data[:2] == rtl1.MAGIC)
    assert writes[frame + 1][1] == b'\r\n'
    assert writes[frame + 1][0] - writes[frame][0] >= session.UPLOAD_DRAIN_S
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2
    assert link.send(VER).lines[0].startswith('RT4KPRO')


_known_end_cases = {
    'a_failure': 'put fail: size/sha mismatch',
    'an_error': 'put err: rename failed (upload kept at 0:/.rtl1up.tmp)',
    'a_timeout': 'put timeout',
    'an_abort': 'put aborted',
    'a_usage_line': 'put: bad sha',
}


@pytest.mark.parametrize('said', _known_end_cases.values(), ids=list(_known_end_cases))
def test_a_known_end_after_the_last_frame_is_a_refusal(rt4k: FakeRT4K, link: session.Session, said: str) -> None:
    """These are the lines the unit ends an upload with, so the file was not stored."""
    rt4k.faults.writes.done_says = said
    with pytest.raises(session.RefusedError) as caught:
        link.upload(PUT, '/a.bin', b'abc')
    assert caught.value.lines == [said]
    assert _kinds(rt4k) == [rtl1.TYPE_DATA] * 2


_refused_line_cases = {
    'a_refusal': {'said': 'put: bad sha', 'error': session.RefusedError},
    'a_file_that_is_not_there': {'said': 'get err: cannot open /a.bin', 'error': session.MissingError},
}


@pytest.mark.parametrize('case', _refused_line_cases.values(), ids=list(_refused_line_cases))
def test_a_refused_put_line_sends_no_frame(
    rt4k: FakeRT4K, link: session.Session, writes: list[tuple[float, bytes]], case: dict
) -> None:
    """A put line the unit will not take is the end of it: no upload is open, so there is nothing to wait out."""
    rt4k.replies[_wire(b'abc')] = [f'[COM] {case["said"]}']
    with pytest.raises(case['error'], match=case['said']):
        link.upload(PUT, '/a.bin', b'abc')
    assert rt4k.frames == []
    assert b'\r\n' not in [data for _, data in writes]


def test_silence_to_the_put_line_is_drained_without_an_abort(
    rt4k: FakeRT4K, link: session.Session, writes: list[tuple[float, bytes]]
) -> None:
    """With no nonce there is nothing to abort: the unit is left to give up, then given a bare line ending."""
    rt4k.replies[_wire(b'abc')] = []
    with pytest.raises(session.NoReplyError):
        link.upload(PUT, '/a.bin', b'abc')
    assert rt4k.frames == []
    put = [data for _, data in writes].index(_wire(b'abc').encode() + b'\r')
    assert writes[put + 1][1] == b'\r\n'
    assert writes[put + 1][0] - writes[put][0] >= session.UPLOAD_DRAIN_S


def test_a_ready_line_without_a_nonce_sends_no_frame(
    rt4k: FakeRT4K, link: session.Session, writes: list[tuple[float, bytes]]
) -> None:
    """A frame cannot be built without one, so the unit is left to give up."""
    rt4k.replies[_wire(b'abc')] = ['[COM] put ready len=1']
    with pytest.raises(session.SessionError, match='nonce'):
        link.upload(PUT, '/a.bin', b'abc')
    assert rt4k.frames == []
    assert b'\r\n' in [data for _, data in writes]


_damaged_ready_cases = {
    'a_byte_lost_in_ready': '[COM] put rea\x00y nonce=0x5B16',
    'a_byte_lost_in_put': '[COM] p\x00t ready nonce=0x5B16',
}


@pytest.mark.parametrize('said', _damaged_ready_cases.values(), ids=list(_damaged_ready_cases))
def test_a_damaged_ready_line_is_waited_out(
    rt4k: FakeRT4K, link: session.Session, writes: list[tuple[float, bytes]], said: str
) -> None:
    """It may stand for an open upload, so the unit is left to give up before anything else is written."""
    rt4k.replies[_wire(b'abc')] = [said]
    with pytest.raises(session.RefusedError):
        link.upload(PUT, '/a.bin', b'abc')
    assert rt4k.frames == []
    put = [data for _, data in writes].index(_wire(b'abc').encode() + b'\r')
    assert writes[put + 1][1] == b'\r\n'
    assert writes[put + 1][0] - writes[put][0] >= session.UPLOAD_DRAIN_S
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2


def test_silence_after_the_last_frame_is_no_reply(
    rt4k: FakeRT4K, link: session.Session, writes: list[tuple[float, bytes]]
) -> None:
    """One abort, the drain the unit needs to give up, a bare line ending, and the session is good again."""
    rt4k.faults.writes.no_done = True
    with pytest.raises(session.NoReplyError, match='put done'):
        link.upload(PUT, '/a.bin', b'abc')
    abort = _abort_at(writes)
    assert rt4k.frames[-1].nonce == NONCE
    assert writes[abort + 1][1] == b'\r\n'
    assert writes[abort + 1][0] - writes[abort][0] >= session.UPLOAD_DRAIN_S
    assert link.send(VER).lines[0].startswith('RT4KPRO')


_wait_cases = {
    'a_small_file': {'size': 10, 'rate': session.UPLOAD_RATE, 'wait': 10.0},
    'a_file_longer_than_the_least_wait': {'size': 2000, 'rate': 100, 'wait': 20.0},
}


@pytest.mark.parametrize('case', _wait_cases.values(), ids=list(_wait_cases))
def test_the_wait_for_the_end_grows_with_the_size(
    rt4k: FakeRT4K,
    link: session.Session,
    writes: list[tuple[float, bytes]],
    monkeypatch: pytest.MonkeyPatch,
    case: dict,
) -> None:
    """`put done` is waited for 10 s, or longer for a file the unit would take longer over."""
    rt4k.faults.writes.no_done = True
    monkeypatch.setattr(session, 'UPLOAD_RATE', case['rate'])
    with pytest.raises(session.NoReplyError):
        link.upload(PUT, '/a.bin', bytes(case['size']))
    abort = _abort_at(writes)
    assert case['wait'] <= writes[abort][0] - writes[abort - 1][0] < case['wait'] + 0.1


def test_a_unit_that_babbles_during_an_upload_is_cut_off(rt4k: FakeRT4K, link: session.Session) -> None:
    """Lines that are not the unit's word on the upload are counted and capped."""
    noise = ['[COM] noise'] * (session.MAX_REPLY_LINES + 1)
    rt4k.replies[_wire(b'abc')] = [f'[COM] put ready nonce=0x{NONCE:04X}', *noise]
    with pytest.raises(session.SessionError, match='lines'):
        link.upload(PUT, '/a.bin', b'abc')
    assert _kinds(rt4k).count(rtl1.TYPE_ABORT) == 1


def test_an_unplugged_unit_ends_the_upload_as_an_os_error(
    rt4k: FakeRT4K, link: session.Session, writes: list[tuple[float, bytes]]
) -> None:
    """A broken port is not written to again for the upload's sake."""
    rt4k.faults.writes.unplug = True
    with pytest.raises(OSError):
        link.upload(PUT, '/a.bin', bytes(10000))
    assert [data for _, data in writes if data == b'\r\n' or data[6:7] == bytes([rtl1.TYPE_ABORT])] == []


def test_a_recovery_that_fails_leaves_the_first_error(
    rt4k: FakeRT4K, link: session.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A port that will not take the abort frame does not replace what ended the upload."""
    rt4k.faults.writes.no_done = True
    write = getattr(session.Session, '_write')

    def refusing(link_: session.Session, data: bytes) -> None:
        if data[6:7] == bytes([rtl1.TYPE_ABORT]):
            raise OSError('gone')
        write(link_, data)

    # The fake cannot make a write fail and a read before it succeed, so the write is patched.
    monkeypatch.setattr(session.Session, '_write', refusing)
    with pytest.raises(session.NoReplyError):
        link.upload(PUT, '/a.bin', b'abc')


def test_ctrl_c_in_an_upload_tells_the_unit(
    rt4k: FakeRT4K, link: session.Session, writes: list[tuple[float, bytes]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The interrupt passes through after one abort frame and the drain, with the speed back."""
    write = getattr(session.Session, '_write')
    frames: list[bytes] = []

    def interrupted(link_: session.Session, data: bytes) -> None:
        if data[6:7] == bytes([rtl1.TYPE_DATA]):
            frames.append(data)
            if len(frames) == 3:
                raise KeyboardInterrupt
        write(link_, data)

    # The fake cannot press Ctrl-C, so the third data frame's write raises it.
    monkeypatch.setattr(session.Session, '_write', interrupted)
    with pytest.raises(KeyboardInterrupt):
        link.upload(PUT, '/a.bin', bytes(10000))
    assert _kinds(rt4k) == [rtl1.TYPE_DATA, rtl1.TYPE_DATA, rtl1.TYPE_ABORT]
    assert rt4k.frames[-1].nonce == NONCE
    abort = _abort_at(writes)
    assert writes[abort + 1][1] == b'\r\n'
    assert writes[abort + 1][0] - writes[abort][0] >= session.UPLOAD_DRAIN_S
    assert (rt4k.baud, link.baud) == (session.RUN_BAUD,) * 2
    assert link.send(VER).lines[0].startswith('RT4KPRO')


_unsendable_cases = {
    'a_row_that_does_not_upload': {
        'row': dataclasses.replace(PUT, kind=commands.KIND_TEXT),
        'path': '/a.bin',
        'error': ValueError,
        'says': 'is not an upload',
    },
    'a_path_that_is_not_safe': {'row': PUT, 'path': '/a/../b', 'error': commands.ValidationError, 'says': 'path'},
}


@pytest.mark.parametrize('case', _unsendable_cases.values(), ids=list(_unsendable_cases))
def test_only_an_upload_row_uploads(rt4k: FakeRT4K, link: session.Session, case: dict) -> None:
    """Another row, or an argument that is not safe, is refused before anything is sent."""
    with pytest.raises(case['error'], match=case['says']):
        link.upload(case['row'], case['path'], b'abc')
    assert rt4k.written == b''


def test_send_refuses_an_upload_row(rt4k: FakeRT4K, link: session.Session) -> None:
    """An upload's line is not a text command, even with its fields given."""
    with pytest.raises(ValueError, match='not a text or listing command'):
        link.send(PUT, '/a.bin', size=1, digest='0' * 64)
    assert rt4k.written == b''
