"""Tests for the fake RT4K that later tests drive."""

from __future__ import annotations

import hashlib
import os
import select
import threading
import time
from pathlib import Path
from typing import Callable
from typing import Iterator

import pytest

from party_line import commands
from party_line import port
from party_line import rtl1
from tests import fake_rt4k
from tests.fake_rt4k import FakeRT4K

FIXTURES = Path(__file__).parent / 'fixtures'
TIMEOUT_S = 5.0


@pytest.fixture(name='client')
def _client(rt4k: FakeRT4K) -> Iterator[int]:
    """The port opened the way the package opens it, found through the fake's sysfs."""
    assert rt4k.running
    path, warning = port.find_tty()
    assert path is not None
    assert warning is None
    fd = port.open_tty(path)
    port.set_baud(fd, 2000000)
    yield fd
    os.close(fd)


def _read(fd: int, count: int) -> bytes:
    """Read exactly count bytes from the port, failing if they do not arrive."""
    data = b''
    deadline = time.monotonic() + TIMEOUT_S
    while len(data) < count and time.monotonic() < deadline:
        if select.select([fd], [], [], 0.05)[0]:
            data += os.read(fd, count - len(data))
    assert len(data) == count, f'got {data!r}'
    return data


def _wait(condition: Callable[[], bool], timeout_s: float = TIMEOUT_S) -> None:
    """Wait for the fake's responder thread to have seen something; a condition that never comes true fails the test."""
    deadline = time.monotonic() + timeout_s
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    if not condition():
        raise AssertionError(f'the condition did not come true within {timeout_s:g} s')


def test_wait_fails_loudly_when_the_condition_never_comes_true() -> None:
    """A timeout is an error with a message, never a silent return."""
    with pytest.raises(AssertionError, match='did not come true'):
        _wait(lambda: False, 0.05)
    _wait(lambda: True, 0.05)


def _recorded(name: str, skip: int = 0) -> bytes:
    """What the unit sent in a capture, less its first skip lines."""
    return b''.join((FIXTURES / name).read_bytes().splitlines(keepends=True)[skip:])


_replay_cases = {
    'prof': {'line': 'prof get', 'fixture': 'text02-prof.raw', 'skip': 0},
    'banner': {'line': 'banner', 'fixture': 'text07-banner.raw', 'skip': 0},
    'stat_with_spaces': {'line': 'stat /screenshots/snap 0.png', 'fixture': 'stat-spaced.raw', 'skip': 2},
    'stat_missing_file': {'line': 'stat /image/KH - JVC D-Series - D200.bmp', 'fixture': 'text13-stat.raw', 'skip': 0},
    'peek_two_rows': {'line': 'peek 0x100 64', 'fixture': 'text16-peek.raw', 'skip': 0},
    'listing': {'line': 'ls /screenshots', 'fixture': 'ls-screenshots.raw', 'skip': 0},
    'listing_root': {'line': 'ls /', 'fixture': 'ls-root.raw', 'skip': 0},
}


@pytest.mark.parametrize('case', _replay_cases.values(), ids=_replay_cases.keys())
def test_a_scripted_line_gets_its_captured_reply(client: int, case: dict) -> None:
    """The bytes the unit sent for a line come back whole, binary ones included."""
    os.write(client, case['line'].encode('latin-1') + b'\r')
    expected = _recorded(case['fixture'], case['skip'])
    assert _read(client, len(expected)) == expected


def test_every_captured_text_step_is_named_by_its_wire_line(rt4k: FakeRT4K) -> None:
    """The text steps map to the lines the capture pass sent."""
    assert [line for line in rt4k.replies if line != 'ver'] == [
        'struct',
        'prof get',
        'input',
        'output',
        'snap',
        'baud',
        'banner',
        'osd2 state',
        'get -h',
        'sget -h',
        'stat /profile/DV1/MENU.rt4',
        'stat /rt4kup.bin',
        'stat /image/KH - JVC D-Series - D200.bmp',
        'peek 0x0 32',
        'peek 0x40 8',
        'peek 0x100 64',
        'status',
        'ls /',
        'ls /screenshots',
        'stat /screenshots/snap 0.png',
        *[f'vmeas -s {source}{block}' for source in range(4) for block in ('', ' 0 224')],
    ]


@pytest.mark.parametrize('source', range(4))
def test_every_vmeas_line_the_package_sends_has_a_recorded_reply(client: int, source: int) -> None:
    """Each source answers its header with `size=224` and its block with seven rows, as recorded."""
    os.write(client, f'vmeas -s {source}\r'.encode('latin-1'))
    header = _recorded(f'vmeas-menu-s{source}.raw')
    assert header.startswith(f'[COM] vmeas size=224 src={source} '.encode('latin-1'))
    assert _read(client, len(header)) == header
    os.write(client, f'vmeas -s {source} 0 224\r'.encode('latin-1'))
    block = _recorded(f'vmeas-menu-s{source}-0-224.raw')
    assert block.count(b'[COM] vmeas ') == 7
    assert _read(client, len(block)) == block


def test_ver_is_answered_in_the_captured_form_from_the_firmware(client: int) -> None:
    """The default firmware gives exactly the captured reply."""
    os.write(client, b'ver\r')
    expected = _recorded('text00-ver.raw')
    assert _read(client, len(expected)) == expected


def test_ver_reports_a_different_firmware(rt4k: FakeRT4K, client: int) -> None:
    """A test can make the unit old."""
    rt4k.firmware = '1.50.0'
    os.write(client, b'ver\r')
    expected = b'[COM] RT4KPRO, FW Version: 1.50.0\n[COM] Build tag: b1123h\n'
    assert _read(client, len(expected)) == expected


def test_an_unknown_line_is_a_bad_command(client: int) -> None:
    """Anything not scripted is refused the way the unit refuses it."""
    os.write(client, b'frobnicate 1\r')
    expected = b'[COM] Bad Command: frobnicate 1\n'
    assert _read(client, len(expected)) == expected


def test_a_reply_can_be_scripted_by_the_test(rt4k: FakeRT4K, client: int) -> None:
    """The reply table maps a wire line to the lines sent back, each ending in a bare newline."""
    rt4k.replies['snap'] = ['[COM] snap state 0 row 0 lost 0', '[COM] one more']
    os.write(client, b'snap\r')
    expected = b'[COM] snap state 0 row 0 lost 0\n[COM] one more\n'
    assert _read(client, len(expected)) == expected


def test_written_holds_exactly_what_was_sent(rt4k: FakeRT4K, client: int) -> None:
    """Lines (either terminator) and frames all land in written; lines and frames are also split out."""
    frame = rtl1.encode_frame(0x1234, rtl1.TYPE_ACK, 7, b'xy')
    sent = b'ver\r' + frame + b'\r\nprof get\n' + frame
    os.write(client, sent)
    _wait(lambda: len(rt4k.frames) == 2 and len(rt4k.lines) == 2)
    assert rt4k.written == sent
    assert rt4k.lines == ['ver', 'prof get']
    assert rt4k.frames == [rtl1.Frame(0x1234, rtl1.TYPE_ACK, 7, b'xy', True)] * 2


def test_a_frame_split_across_reads_is_still_one_frame(rt4k: FakeRT4K, client: int) -> None:
    """The fake waits for the rest of a frame."""
    frame = rtl1.encode_frame(1, rtl1.TYPE_DATA, 0, b'payload')
    os.write(client, frame[:5])
    _wait(lambda: rt4k.written == frame[:5])
    assert not rt4k.frames
    os.write(client, frame[5:])
    _wait(lambda: len(rt4k.frames) == 1)
    assert rt4k.frames[0].payload == b'payload'


def test_a_frame_that_claims_a_huge_payload_is_noise(rt4k: FakeRT4K, client: int) -> None:
    """A length over the limit cannot be a frame; the fake drops the magic and carries on."""
    os.write(client, b'\xa5\x5a\x00\x00\xff\xff\x03\x00ver\r')
    _wait(lambda: len(rt4k.lines) == 1)
    assert rt4k.lines[0].endswith('ver')
    assert not rt4k.frames


def test_baud_is_the_speed_the_client_set(rt4k: FakeRT4K, client: int) -> None:
    """The fake reads the line speed back from the pty."""
    for rate in (2000000, 1000000, 500000):
        port.set_baud(client, rate)
        assert rt4k.baud == rate


def test_the_isolation_fixture_hides_the_real_machine(tmp_path: Path) -> None:
    """Without the rt4k fixture nothing is found, and the paths are under the test's directory."""
    assert port.find_tty() == (None, None)
    assert port.DEV.startswith(str(tmp_path))
    assert port.SYS_TTY.startswith(str(tmp_path))
    assert port.LOCK.startswith(str(tmp_path))


def test_stop_releases_the_thread_and_the_descriptors() -> None:
    """Starting and stopping a fake leaves no thread and no open descriptor behind."""
    threads = threading.active_count()
    descriptors = len(os.listdir('/proc/self/fd'))
    fake = FakeRT4K()
    fake.start()
    assert threading.active_count() == threads + 1
    fake.stop()
    fake.stop()
    assert threading.active_count() == threads
    assert len(os.listdir('/proc/self/fd')) == descriptors


def test_stop_ends_a_reply_nobody_is_reading(client: int, rt4k: FakeRT4K) -> None:
    """A reply the client never reads does not keep the thread alive."""
    rt4k.faults.babble = True
    os.write(client, b'ver\r')
    _wait(lambda: len(rt4k.lines) == 1)
    rt4k.stop()
    assert not rt4k.running


def test_a_line_sent_at_the_wrong_speed_is_lost(rt4k: FakeRT4K, client: int) -> None:
    """The unit only hears what is sent at its own speed."""
    rt4k.rate = 1000000
    os.write(client, b'ver\r')
    _wait(lambda: rt4k.written == b'ver\r')
    port.set_baud(client, 1000000)
    os.write(client, b'ver\r')
    expected = _recorded('text00-ver.raw')
    assert _read(client, len(expected)) == expected
    assert rt4k.lines == ['ver']


def test_the_baud_handshake_moves_the_unit(rt4k: FakeRT4K, client: int) -> None:
    """`baud <n>` is answered at the old speed, `baud ok` at the new one."""
    os.write(client, b'baud 1000000\r')
    switching = b"[COM] baud switching to 1000000 -- send 'baud ok' within 5000 ms\n"
    assert _read(client, len(switching)) == switching
    assert rt4k.rate == 1000000
    port.set_baud(client, 1000000)
    os.write(client, b'baud ok\r')
    confirmed = b'[COM] baud confirmed 1000000\n'
    assert _read(client, len(confirmed)) == confirmed
    assert rt4k.baud == rt4k.rate == 1000000


def test_an_unconfirmed_switch_falls_back_to_the_earlier_speed(rt4k: FakeRT4K, client: int) -> None:
    """With confirm off the unit says nothing to `baud ok` and is back where it was."""
    rt4k.faults.confirm = False
    os.write(client, b'baud 500000\r')
    _read(client, len(b"[COM] baud switching to 500000 -- send 'baud ok' within 5000 ms\n"))
    port.set_baud(client, 500000)
    os.write(client, b'baud ok\r')
    _wait(lambda: rt4k.rate == 2000000)
    assert rt4k.written.endswith(b'baud ok\r')


def test_baud_ok_with_no_switch_pending_is_refused(client: int) -> None:
    """There is nothing to confirm."""
    os.write(client, b'baud ok\r')
    expected = b'[COM] no baud switch pending\n'
    assert _read(client, len(expected)) == expected


def test_a_silent_unit_answers_nothing(rt4k: FakeRT4K, client: int) -> None:
    """With silent on, a line is recorded and nothing comes back."""
    rt4k.faults.silent = True
    os.write(client, b'ver\r')
    _wait(lambda: rt4k.lines == ['ver'])
    rt4k.faults.silent = False
    os.write(client, b'ver\r')
    expected = _recorded('text00-ver.raw')
    assert _read(client, len(expected)) == expected


def _nothing_else_was_sent(client: int) -> None:
    """The unit answers lines in order, so a `ver` reply that arrives first proves nothing was sent before it."""
    os.write(client, b'ver\r')
    expected = _recorded('text00-ver.raw')
    assert _read(client, len(expected)) == expected


def test_osd_is_sent_one_frame_at_a_time_each_waiting_for_its_ack(rt4k: FakeRT4K, client: int) -> None:
    """The recorded ready line comes first, then one frame per ACK, the response frame last."""
    rt4k.faults.done.deaf = False
    os.write(client, b'osd -a\r')
    ready = rt4k.osd[0].encode('latin-1') + b'\n'
    assert _read(client, len(ready)) == ready
    decoder = rtl1.Decoder()
    seen = []
    for _ in range(3):
        frames: list[rtl1.Frame] = []
        while not frames:
            frames = decoder.feed(_read(client, 1))
        assert len(frames) == 1
        seen.append((frames[0].kind, frames[0].seq))
        _nothing_else_was_sent(client)
        os.write(client, rtl1.encode_frame(frames[0].nonce, rtl1.TYPE_ACK, frames[0].seq))
    assert seen == [(rtl1.TYPE_DATA, 0), (rtl1.TYPE_DATA, 1), (rtl1.TYPE_RESPONSE, 2)]
    assert _read(client, len(b'[COM] osd done\n')) == b'[COM] osd done\n'
    _nothing_else_was_sent(client)


def _run_transfer(client: int, line: bytes) -> None:
    """Ask for an acknowledged transfer and acknowledge every frame of it, the response frame last."""
    os.write(client, line)
    ready = b''
    while not ready.endswith(b'\n'):
        ready += _read(client, 1)
    decoder = rtl1.Decoder()
    kind = 0
    while kind != rtl1.TYPE_RESPONSE:
        frames: list[rtl1.Frame] = []
        while not frames:
            frames = decoder.feed(_read(client, 1))
        kind = frames[0].kind
        os.write(client, rtl1.encode_frame(frames[0].nonce, rtl1.TYPE_ACK, frames[0].seq))


_done_cases = {
    'osd': {'line': b'osd -a\r', 'closing': b'[COM] osd done\n'},
    'get': {'line': b'get -a -o 0 -l 10 -- /a.bin\r', 'closing': b'[COM] get done\n'},
}


@pytest.mark.parametrize('case', _done_cases.values(), ids=_done_cases.keys())
def test_a_completed_transfer_ends_with_its_done_line(rt4k: FakeRT4K, client: int, case: dict) -> None:
    """After the response frame is acknowledged the unit says `<verb> done`, as recorded."""
    rt4k.faults.done.deaf = False
    rt4k.files['/a.bin'] = b'0123456789'
    _run_transfer(client, case['line'])
    assert _read(client, len(case['closing'])) == case['closing']
    _nothing_else_was_sent(client)


@pytest.mark.parametrize('case', _done_cases.values(), ids=_done_cases.keys())
def test_a_unit_that_does_not_send_the_done_line_sends_nothing(rt4k: FakeRT4K, client: int, case: dict) -> None:
    """With no_done on, the first thing after the last acknowledgement is the reply to the next line."""
    rt4k.files['/a.bin'] = b'0123456789'
    rt4k.faults.done.omit = True
    _run_transfer(client, case['line'])
    _nothing_else_was_sent(client)


@pytest.mark.parametrize('case', _done_cases.values(), ids=_done_cases.keys())
def test_a_deaf_unit_drops_a_line_written_before_its_done_line_and_then_prints_it(
    rt4k: FakeRT4K, client: int, case: dict
) -> None:
    """With done.deaf on, nothing follows the last acknowledgement; the next line is never answered."""
    rt4k.files['/a.bin'] = b'0123456789'
    _run_transfer(client, case['line'])
    os.write(client, b'ver\r')
    assert _read(client, len(case['closing'])) == case['closing']
    _nothing_else_was_sent(client)
    assert rt4k.lines.count('ver') == 2


@pytest.mark.parametrize('case', _done_cases.values(), ids=_done_cases.keys())
def test_a_deaf_unit_prints_its_done_line_for_a_client_that_waits(rt4k: FakeRT4K, client: int, case: dict) -> None:
    """`release` is what the client's waiting does: the line is printed and the unit listens again."""
    rt4k.files['/a.bin'] = b'0123456789'
    _run_transfer(client, case['line'])
    _wait(lambda: getattr(rt4k, '_link').deaf)
    rt4k.release()
    assert _read(client, len(case['closing'])) == case['closing']
    _nothing_else_was_sent(client)


@pytest.mark.parametrize('case', _done_cases.values(), ids=_done_cases.keys())
def test_a_joined_done_line_comes_in_the_same_write_as_the_last_frame(rt4k: FakeRT4K, client: int, case: dict) -> None:
    """With done.joined on the line follows the response frame at once, and nothing is owed afterwards."""
    rt4k.files['/a.bin'] = b'0123456789'
    rt4k.faults.done.joined = True
    _run_transfer(client, case['line'])
    assert _read(client, len(case['closing'])) == case['closing']
    assert not getattr(rt4k, '_link').deaf
    _nothing_else_was_sent(client)


def _start_transfer(client: int, line: bytes) -> tuple[rtl1.Decoder, rtl1.Frame]:
    """Ask for an acknowledged transfer and read up to its first frame; the ready line and the frame are consumed."""
    os.write(client, line)
    ready = b''
    while not ready.endswith(b'\n'):
        ready += _read(client, 1)
    decoder = rtl1.Decoder()
    frames: list[rtl1.Frame] = []
    while not frames:
        frames = decoder.feed(_read(client, 1))
    return decoder, frames[0]


def _frame_bytes(frame: rtl1.Frame) -> bytes:
    """A frame as the unit wrote it."""
    return rtl1.encode_frame(frame.nonce, frame.kind, frame.seq, frame.payload)


_abort_cases = {
    'osd': {'line': b'osd -a\r', 'said': b'[COM] osd aborted\n'},
    'get': {'line': b'get -a -o 0 -l 20000 -- /a.bin\r', 'said': b'[COM] get aborted\n'},
}


@pytest.mark.parametrize('case', _abort_cases.values(), ids=_abort_cases.keys())
def test_an_abort_during_a_transfer_is_not_echoed_and_the_transfer_ends_with_one_line(
    rt4k: FakeRT4K, client: int, case: dict
) -> None:
    """Measured for `get`: the unit does not echo the frame, it prints `<verb> aborted` and answers the next command."""
    rt4k.files['/a.bin'] = bytes(20000)
    _, first = _start_transfer(client, case['line'])
    os.write(client, rtl1.encode_frame(first.nonce, rtl1.TYPE_ABORT, 0))
    assert _read(client, len(case['said'])) == case['said']
    _nothing_else_was_sent(client)
    assert getattr(rt4k, '_link').send is None


def test_the_frame_in_flight_when_the_abort_comes_is_whole_and_comes_first(rt4k: FakeRT4K, client: int) -> None:
    """The client acknowledges frame 0 and aborts at once: frame 1 was being sent, so it arrives whole, then the line."""
    rt4k.files['/a.bin'] = bytes(20000)
    decoder, first = _start_transfer(client, b'get -a -o 0 -l 20000 -- /a.bin\r')
    os.write(client, rtl1.encode_frame(first.nonce, rtl1.TYPE_ACK, first.seq))
    os.write(client, rtl1.encode_frame(first.nonce, rtl1.TYPE_ABORT, 1))
    second = _read(client, rtl1.HEADER_LENGTH + 2048 + rtl1.CRC_LENGTH)
    arrived = decoder.feed(second)
    assert [(frame.kind, frame.seq, frame.crc_ok) for frame in arrived] == [(rtl1.TYPE_DATA, 1, True)]
    assert _read(client, len(b'[COM] get aborted\n')) == b'[COM] get aborted\n'
    _nothing_else_was_sent(client)


def test_an_aborted_transfer_has_no_done_line(rt4k: FakeRT4K, client: int) -> None:
    """Only a completed transfer is closed: an abort is answered `aborted`, never `done`, and the unit is not deaf."""
    rt4k.files['/a.bin'] = bytes(20000)
    _, first = _start_transfer(client, b'get -a -o 0 -l 20000 -- /a.bin\r')
    os.write(client, rtl1.encode_frame(first.nonce, rtl1.TYPE_ABORT, 0))
    assert _read(client, len(b'[COM] get aborted\n')) == b'[COM] get aborted\n'
    assert not getattr(rt4k, '_link').deaf
    _nothing_else_was_sent(client)


_late_cases = {
    'a_nonce_of_two_bytes': {'nonce': 0x1234, 'text': b'\xa5Z4\x12'},
    'a_nonce_with_a_zero_low_byte': {'nonce': 0x1200, 'text': b'\xa5Z'},
}


@pytest.mark.parametrize('case', _late_cases.values(), ids=_late_cases.keys())
def test_an_abort_with_no_transfer_gets_no_reply_and_costs_the_next_line(
    rt4k: FakeRT4K, client: int, case: dict
) -> None:
    """Measured: silence, then the next line is answered `Bad Command: <frame up to its first NUL>` and is lost."""
    os.write(client, rtl1.encode_frame(case['nonce'], rtl1.TYPE_ABORT, 7))
    _wait(lambda: len(rt4k.frames) == 1)
    os.write(client, b'ver\r')
    expected = b'[COM] Bad Command: ' + case['text'] + b'\n'
    assert _read(client, len(expected)) == expected
    _wait(lambda: rt4k.lines == ['ver'])
    _nothing_else_was_sent(client)
    assert rt4k.lines == ['ver', 'ver']


def test_a_transfer_with_no_response_frame_never_ends_by_itself(rt4k: FakeRT4K, client: int) -> None:
    """Frames that run out before the response frame are a unit that has stopped: no `done` line, it waits."""
    rt4k.osd = (rt4k.osd[0], [rtl1.Frame(0xBFAD, rtl1.TYPE_DATA, 0, b'x' * 10, True)])
    _, first = _start_transfer(client, b'osd -a\r')
    os.write(client, rtl1.encode_frame(first.nonce, rtl1.TYPE_ACK, first.seq))
    _nothing_else_was_sent(client)
    assert getattr(rt4k, '_link').send is not None


def test_an_ack_for_another_frame_releases_nothing(rt4k: FakeRT4K, client: int) -> None:
    """Only the ACK of the frame just sent moves the transfer on."""
    os.write(client, b'osd -a\r')
    _read(client, len(rt4k.osd[0]) + 1 + rtl1.HEADER_LENGTH + 2048 + rtl1.CRC_LENGTH)
    os.write(client, rtl1.encode_frame(rt4k.osd[1][0].nonce, rtl1.TYPE_ACK, 9))
    _nothing_else_was_sent(client)


def _start_put(client: int, content: bytes, digest: str = '') -> None:
    """Send a `put` line for content and read the ready line."""
    digest = digest or hashlib.sha256(content).hexdigest()
    os.write(client, f'put {len(content)} {digest} /a.bin\r'.encode())
    ready = f'[COM] put ready nonce=0x{fake_rt4k.NONCE:04X}\n'.encode()
    assert _read(client, len(ready)) == ready


def _data(seq: int, payload: bytes = b'') -> bytes:
    """One data frame of an upload."""
    return rtl1.encode_frame(fake_rt4k.NONCE, rtl1.TYPE_DATA, seq, payload)


def _naked(said: bytes, seq: int = 0) -> bytes:
    """A NAK frame, numbered as the frame expected next, with the unit's line behind it, no line break between."""
    return rtl1.encode_frame(fake_rt4k.NONCE, rtl1.TYPE_NAK, seq, b'\x06') + said


_put_cases = {
    'whole': {'digest': '', 'said': b'[COM] put done\n', 'files': {'/a.bin': b'abc'}},
    'a_wrong_digest': {'digest': '0' * 64, 'said': b'[COM] put fail: size/sha mismatch\n', 'files': {}},
}


@pytest.mark.parametrize('case', _put_cases.values(), ids=_put_cases.keys())
def test_a_put_is_checked_when_the_empty_frame_comes(rt4k: FakeRT4K, client: int, case: dict) -> None:
    """The file is stored only if its size and digest are those of the `put` line."""
    _start_put(client, b'abc', case['digest'])
    os.write(client, _data(0, b'abc') + _data(1))
    assert _read(client, len(case['said'])) == case['said']
    assert rt4k.files == case['files']


_broken_put_cases = {
    'a_frame_out_of_sequence': {'sent': _data(1, b'abc'), 'said': _naked(b'[COM] put fail: seq\n')},
    'an_abort': {
        'sent': rtl1.encode_frame(fake_rt4k.NONCE, rtl1.TYPE_ABORT, 0),
        'said': _naked(b'[COM] put timeout\n'),
    },
}


@pytest.mark.parametrize('case', _broken_put_cases.values(), ids=_broken_put_cases.keys())
def test_an_upload_that_ends_badly_says_so_behind_a_nak(rt4k: FakeRT4K, client: int, case: dict) -> None:
    """The line follows the frame's bytes, and the unit answers the next command."""
    _start_put(client, b'abc')
    os.write(client, case['sent'])
    assert _read(client, len(case['said'])) == case['said']
    os.write(client, b'no\r')
    assert _read(client, len(b'[COM] Bad Command: no\n')) == b'[COM] Bad Command: no\n'
    assert rt4k.files == {}


def test_an_upload_that_times_out_numbers_its_nak_as_the_frame_expected(rt4k: FakeRT4K, client: int) -> None:
    """The captured NAK after two frames carries sequence 2."""
    rt4k.faults.writes.timeout_after = 2
    _start_put(client, b'abc')
    os.write(client, _data(0, b'a') + _data(1, b'b'))
    expected = _naked(b'[COM] put timeout\n', 2)
    assert _read(client, len(expected)) == expected


def test_a_data_frame_of_another_nonce_is_no_part_of_the_upload(rt4k: FakeRT4K, client: int) -> None:
    """The fake takes the frames of the nonce it announced and no others; what the unit does was not measured."""
    _start_put(client, b'abc')
    other = fake_rt4k.NONCE ^ 1
    os.write(client, rtl1.encode_frame(other, rtl1.TYPE_DATA, 0, b'xyz') + _data(0, b'abc') + _data(1))
    assert _read(client, len(b'[COM] put done\n')) == b'[COM] put done\n'
    assert rt4k.files == {'/a.bin': b'abc'}


def test_an_upload_swallows_lines_and_a_silent_one_says_nothing(rt4k: FakeRT4K, client: int) -> None:
    """A line during an upload is not answered; with silent_after_ready no frame is either, the abort included."""
    rt4k.faults.writes.silent_after_ready = True
    _start_put(client, b'abc')
    os.write(client, b'ver\r')
    os.write(client, _data(0, b'abc') + _data(1) + rtl1.encode_frame(fake_rt4k.NONCE, rtl1.TYPE_ABORT, 2))
    _wait(lambda: len(rt4k.frames) == 3)
    _nothing_else_was_sent(client)
    assert rt4k.files == {}


def test_a_data_frame_with_no_upload_costs_the_next_line(rt4k: FakeRT4K, client: int) -> None:
    """The unit takes it for the start of a command line, as it does a late abort."""
    os.write(client, rtl1.encode_frame(0x1200, rtl1.TYPE_DATA, 0))
    _wait(lambda: len(rt4k.frames) == 1)
    os.write(client, b'ver\r')
    expected = b'[COM] Bad Command: \xa5Z\n'
    assert _read(client, len(expected)) == expected


def test_peek_serves_the_live_block_in_rows_of_thirty_two(rt4k: FakeRT4K, client: int) -> None:
    """Rows are `peek <5 hex digits> <upper-case hex>`, each address continuing the last; a scripted reply wins."""
    rt4k.block[0x100:0x122] = bytes(range(34))
    os.write(client, b'peek 0x100 34\r')
    expected = (
        f'[COM] peek 00100 {bytes(range(32)).hex().upper()}\n[COM] peek 00120 {bytes([32, 33]).hex().upper()}\n'
    ).encode('latin-1')
    assert _read(client, len(expected)) == expected
    assert len(rt4k.block) == 22876


def test_poke_writes_the_block_and_apply_sends_state(rt4k: FakeRT4K, client: int) -> None:
    """`poke ok <n> @ <offset>` (decimal) and `apply full ok` are what an RT4K Pro on firmware 1.99.26 answered."""
    os.write(client, b'poke 0x100 0a0b\r')
    expected = b'[COM] poke ok 2 @ 256\n'
    assert _read(client, len(expected)) == expected
    assert bytes(rt4k.block[0x100:0x102]) == b'\x0a\x0b'
    os.write(client, b'apply full\r')
    expected = b'[COM] apply full ok\n'
    assert _read(client, len(expected)) == expected
    assert rt4k.lines.count('apply full') == 1


def test_a_poke_that_does_not_stick_is_acknowledged_and_ignored(rt4k: FakeRT4K, client: int) -> None:
    """With poke_sticks off the unit says ok and keeps nothing."""
    rt4k.faults.poke_sticks = False
    os.write(client, b'poke 0x10 ff\r')
    expected = b'[COM] poke ok 1 @ 16\n'
    assert _read(client, len(expected)) == expected
    assert not any(rt4k.block)


def _read_line(client: int) -> bytes:
    """Read up to and including the next line feed."""
    line = b''
    while not line.endswith(b'\n'):
        line += _read(client, 1)
    return line


def _next_frame(client: int, decoder: rtl1.Decoder) -> rtl1.Frame:
    """Read bytes until one whole frame has arrived."""
    frames: list[rtl1.Frame] = []
    while not frames:
        frames = decoder.feed(_read(client, 1))
    return frames[0]


def test_sget_is_served_from_the_block_with_its_size_in_the_ready_line(rt4k: FakeRT4K, client: int) -> None:
    """The ready line gives the block's size, the frames carry the block one acknowledgement at a time, then `get done`."""
    rt4k.faults.done.deaf = False
    rt4k.block = bytearray(b'0123456789abc')
    os.write(client, b'sget -a\r')
    assert _read_line(client) == b'[COM] sget ready size=13 ver=109 nonce=0x5B16\n'
    decoder = rtl1.Decoder()
    data = _next_frame(client, decoder)
    assert (data.kind, data.seq, data.payload) == (rtl1.TYPE_DATA, 0, b'0123456789abc')
    _nothing_else_was_sent(client)
    os.write(client, rtl1.encode_frame(data.nonce, rtl1.TYPE_ACK, data.seq))
    response = _next_frame(client, decoder)
    assert (response.kind, response.payload) == (rtl1.TYPE_RESPONSE, hashlib.sha256(b'0123456789abc').digest())
    os.write(client, rtl1.encode_frame(response.nonce, rtl1.TYPE_ACK, response.seq))
    assert _read(client, len(b'[COM] get done\n')) == b'[COM] get done\n'
    _nothing_else_was_sent(client)


def test_an_aborted_sget_prints_the_recorded_line(rt4k: FakeRT4K, client: int) -> None:
    """On firmware 1.99.26 an aborted `sget -a` is answered `get aborted`, after the frame in flight."""
    rt4k.block = bytearray(5000)
    os.write(client, b'sget -a\r')
    _read_line(client)
    decoder = rtl1.Decoder()
    first = _next_frame(client, decoder)
    os.write(client, rtl1.encode_frame(first.nonce, rtl1.TYPE_ABORT, 0))
    assert _read(client, len(b'[COM] get aborted\n')) == b'[COM] get aborted\n'
    _nothing_else_was_sent(client)
    assert getattr(rt4k, '_link').send is None


def test_claim_total_is_the_size_an_sget_ready_line_states(rt4k: FakeRT4K, client: int) -> None:
    """The size in the ready line can be made to disagree with the data."""
    rt4k.block = bytearray(13)
    rt4k.faults.claim_total = 99
    os.write(client, b'sget -a\r')
    assert _read_line(client) == b'[COM] sget ready size=99 ver=109 nonce=0x5B16\n'


def test_the_word_of_the_closing_line_can_be_set(rt4k: FakeRT4K, client: int) -> None:
    """A test can make an `sget` close as `sget done`, joined to the last frame or after it."""
    rt4k.faults.done.deaf = False
    rt4k.faults.done.word = 'sget'
    rt4k.block = bytearray(13)
    _run_transfer(client, b'sget -a\r')
    assert _read(client, len(b'[COM] sget done\n')) == b'[COM] sget done\n'
    rt4k.faults.done.joined = True
    _run_transfer(client, b'sget -a\r')
    assert _read(client, len(b'[COM] sget done\n')) == b'[COM] sget done\n'


def _plane_rows(stem: str) -> list[str]:
    """The rows of the screen text a recording of `osd -a` holds, as the package reads them."""
    ready, frames = getattr(fake_rt4k, '_osd_capture')(stem)
    data = b''.join(frame.payload for frame in frames if frame.kind == rtl1.TYPE_DATA)
    return commands.parse_osd(data, commands.parse_fields([ready]))['rows']


def test_the_menu_open_capture_ends_in_its_footer() -> None:
    """With a menu page open, the last row that holds text is the footer: the firmware and the input mode."""
    rows = [row for row in _plane_rows('osd-menu-open') if row]
    assert rows[-1] == 'v1.99.26, Mode: HDMI. 1080p'
    assert rows[-2] == 'Profile: MENU'


def test_the_snes_menu_capture_names_its_core_in_the_footer() -> None:
    """With a core loaded, the footer names it in parentheses after the input mode."""
    rows = [row for row in _plane_rows('osd-menu-open-snes') if row]
    assert rows[-1] == 'v1.99.26, Mode: MiSTer 240p (SNES)'


def test_the_status_capture_shows_the_detected_mode() -> None:
    """The first page of the status overlay gives the input mode and, in parentheses, its number."""
    rows = _plane_rows('osd-status')
    assert 'Detected Mode:  HDMI. 1080p (113)' in rows
    assert '. v1.99.26 System Status: Page 1 of 3 .' in rows
