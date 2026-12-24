"""Tests for `fwup`, the commands about the firmware staged on the unit's card, against the fake RT4K."""

from __future__ import annotations

import errno
import os
import time
from types import SimpleNamespace
from typing import Any
from typing import Callable

import pytest

from party_line import api
from party_line import cli
from party_line import port
from party_line import session
from party_line import writes
from tests.fake_rt4k import FakeRT4K
from tests.on_card import on_card

# Read when this module is imported, before a test puts the virtual clock in their place.
_real_now = getattr(writes, '_now')
_real_sleep = getattr(writes, '_sleep')

_NOTICE = "flashing 1.99.21 to 1.99.27: do not cut the unit's power"


def _flashes(rt4k: FakeRT4K) -> list[str]:
    """The `fwup go` lines the unit was sent."""
    return [line for line in rt4k.lines if line.startswith('fwup go')]


def _sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, bytes]]:
    """Every write of a session, on whichever port, with the speed it was made at."""
    seen: list[tuple[int, bytes]] = []
    write = getattr(session.Session, '_write')

    def noted(link: session.Session, data: bytes) -> None:
        seen.append((link.baud, data))
        write(link, data)

    monkeypatch.setattr(session.Session, '_write', noted)
    return seen


def _on_wait(monkeypatch: pytest.MonkeyPatch, then: Callable[[int], None]) -> None:
    """Call `then` with the number of each wait of a flash, once it has been waited."""
    wait = getattr(writes, '_sleep')
    count = [0]

    def waited(seconds: float) -> None:
        wait(seconds)
        count[0] += 1
        then(count[0])

    monkeypatch.setattr(writes, '_sleep', waited)


def _code(result: api.Result) -> str:
    """The error code of a result that failed."""
    assert not result.ok and result.error is not None
    return result.error['code']


def _message(result: api.Result) -> str:
    """The error message of a result that failed."""
    assert result.error is not None
    return result.error['message']


def test_fwup_check_gives_both_versions_and_no_token(rt4k: FakeRT4K) -> None:
    """The token is in the unit's line, which is kept as it came, and nowhere in the data."""
    result = on_card(writes.fwup_check)
    assert result.ok and result.command == 'fwup check'
    assert result.data == {'running': '1.99.21', 'staged': '1.99.27'}
    assert result.raw[0].startswith('fwup ok version=1.99.27 token=')
    assert rt4k.lines == ['ver', 'fwup check']


_nothing_staged_cases = {
    'the_recorded_line': 'fwup fail: no valid /rt4kup.bin',
    'a_bad_command': 'Bad Command: fwup check',
}


@pytest.mark.parametrize('said', _nothing_staged_cases.values(), ids=list(_nothing_staged_cases))
def test_fwup_check_with_nothing_staged_is_refused(rt4k: FakeRT4K, said: str) -> None:
    """With the unit's words, and no staged version."""
    rt4k.replies['fwup check'] = [f'[COM] {said}']
    result = on_card(writes.fwup_check)
    assert _code(result) == api.REFUSED
    assert _message(result) == f'the unit refused fwup check: {said}'
    assert result.raw == [said]
    assert result.data == {'running': '1.99.21', 'staged': None}


_damaged_cases = {
    'a_damaged_ok': 'fwup o version=1.99.27 token=1a2b3c4d',
    'a_damaged_token_word': 'fwup o version=1.99.27 tokn=1a2b3c4d',
}


@pytest.mark.parametrize('said', _damaged_cases.values(), ids=list(_damaged_cases))
def test_a_damaged_fwup_line_is_refused_without_its_token(
    rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str], said: str
) -> None:
    """A `fwup ok` line that lost bytes is not quoted, as it holds the token; it is in `raw`."""
    rt4k.replies['fwup check'] = [f'[COM] {said}']
    result = on_card(writes.fwup_check)
    assert _code(result) == api.REFUSED
    assert _message(result) == "the unit's answer to fwup check is not one rt4k knows"
    assert result.raw == [said]
    assert cli.main(['fwup', 'check']) == 1
    printed = capsys.readouterr()
    assert '1a2b3c4d' not in printed.out + printed.err


_unusable_cases: dict[str, Any] = {
    'no_version': 'fwup ok token=1a2b3c4d',
    'no_token': 'fwup ok version=1.99.27',
    'a_version_that_is_not_one': 'fwup ok version=1.99.x token=1a2b3c4d',
    'a_token_of_17_digits': 'fwup ok version=1.99.27 token=0123456789abcdef0',
    'a_token_that_is_not_hex': 'fwup ok version=1.99.27 token=x',
}


@pytest.mark.parametrize('said', _unusable_cases.values(), ids=list(_unusable_cases))
def test_a_fwup_line_that_cannot_be_used_is_a_protocol_error(rt4k: FakeRT4K, said: str) -> None:
    """The line is kept in raw, and the message does not repeat what may hold a token."""
    rt4k.replies['fwup check'] = [f'[COM] {said}']
    result = on_card(writes.fwup_check)
    assert _code(result) == api.PROTOCOL
    assert result.raw == [said]
    assert 'token=' not in _message(result)
    assert result.data == {'running': '1.99.21', 'staged': None}


def test_a_silent_fwup_check_is_no_reply(rt4k: FakeRT4K) -> None:
    """Silence is waited for under the longest a reply may take, so that it is not a `protocol` failure."""
    rt4k.replies['fwup check'] = []
    result = on_card(writes.fwup_check)
    assert _code(result) == api.NO_REPLY
    assert _message(result) == 'no reply to fwup check'


def test_fwup_check_reports_a_version_below_the_floor(rt4k: FakeRT4K) -> None:
    """It only reads, so a version that would not be flashed is told all the same."""
    rt4k.faults.writes.staged = '1.98.0'
    result = on_card(writes.fwup_check)
    assert result.ok
    assert result.data['staged'] == '1.98.0'


def test_fwup_go_without_apply_only_says_what_it_would_do(rt4k: FakeRT4K) -> None:
    """The staged version is asked for and nothing else happens."""
    told: list[str] = []
    result = on_card(writes.fwup_go, False, told.append)
    assert result.ok and result.command == 'fwup go'
    assert result.data == {'applied': False, 'running': '1.99.21', 'staged': '1.99.27', 'firmware': None}
    assert rt4k.lines == ['ver', 'fwup check']
    assert not told and not rt4k.frames


def test_fwup_go_flashes_and_comes_back(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """One `fwup go`, at the transfer speed, nothing more on that port, and the unit found again on the new one."""
    sent = _sent(monkeypatch)
    told: list[str] = []
    result = on_card(writes.fwup_go, True, told.append, version=rt4k.faults.writes.staged)
    assert result.ok and result.warning is None
    assert result.data == {'applied': True, 'running': '1.99.21', 'staged': '1.99.27', 'firmware': '1.99.27'}
    assert len(_flashes(rt4k)) == 1
    at = next(number for number, (_, data) in enumerate(sent) if data.startswith(b'fwup go'))
    assert sent[at][0] == 1000000
    assert not [data for _, data in sent[at + 1 :] if data.startswith(b'baud')]
    assert rt4k.baud == 2000000
    assert told == [_NOTICE]


@pytest.mark.parametrize('apply', [False, True], ids=['dry', 'applied'])
@pytest.mark.parametrize('named', ['1.99.26', '1.99.27.0', ''])
def test_a_staged_version_other_than_the_one_named_is_never_flashed(rt4k: FakeRT4K, named: str, apply: bool) -> None:
    """The file on the card may have changed since it was looked at, so the version named must be the one staged."""
    told: list[str] = []
    result = on_card(writes.fwup_go, apply, told.append, version=named)
    assert result.error == {
        'code': 'refused',
        'message': f'the staged firmware is 1.99.27, not {named}, so it is not flashed',
    }
    assert result.data == {'applied': False, 'running': '1.99.21', 'staged': '1.99.27', 'firmware': None}
    assert not told and not _flashes(rt4k)


def test_a_flash_without_a_version_sends_nothing(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """`--apply` alone does not say what is to be flashed."""
    assert cli.main(['fwup', 'go', '--apply']) == cli.EXIT_CODES['invalid_argument']
    assert 'name the staged version' in capsys.readouterr().err
    assert rt4k.written == b''
    link, _ = session.connect()
    assert _code(writes.fwup_go(link, True)) == 'invalid_argument'
    link.close()
    assert rt4k.lines == ['ver']


def test_the_same_version_staged_is_allowed_and_said(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """Allowed, and no word of a flash: an answer on that version cannot show one."""
    rt4k.faults.writes.staged = '1.99.21'
    assert cli.main(['fwup', 'go']) == 0
    assert capsys.readouterr().out.splitlines() == [
        'running 1.99.21, staged 1.99.21 (the same version)',
        'Nothing was changed. To flash it: rt4k fwup go 1.99.21 --apply',
    ]
    assert cli.main(['fwup', 'go', '1.99.21', '--apply']) == 0
    assert capsys.readouterr().out == (
        'the unit answers on 1.99.21, which is the one it ran before, so this does not show that a flash took place\n'
    )
    assert len(_flashes(rt4k)) == 1


def test_a_refused_fwup_go_is_refused_and_the_speed_comes_back(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A single `Bad Command` line: nothing was flashed, the port is left as after any transfer, no token is said."""
    reply = getattr(rt4k, '_reply')

    def refused(line: str) -> bytes:
        return f'[COM] Bad Command: {line}\n'.encode() if line.startswith('fwup go') else reply(line)

    monkeypatch.setattr(rt4k, '_reply', refused)
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert _code(result) == api.REFUSED
    assert result.data == {'applied': False, 'running': '1.99.21', 'staged': '1.99.27', 'firmware': None}
    assert result.raw[-1] == f'Bad Command: {_flashes(rt4k)[0]}'
    assert _message(result) == 'the unit refused fwup go: Bad Command'
    assert rt4k.lines[-2:] == ['baud 2000000', 'baud ok']
    assert rt4k.baud == 2000000 and result.warning is None
    assert cli.main(['fwup', 'go', '1.99.27', '--apply']) == 1
    printed = capsys.readouterr()
    assert _flashes(rt4k)[-1].split()[-1] not in printed.out + printed.err


_RECOVERY = (
    'whether it was done is not known: the unit may still be working, so give it a few minutes with its power on and '
    'then ask rt4k ver; a blinking red LED means that the install failed, and then: unplug the power, hold the blue '
    'reset button and plug it in again'
)


def test_a_unit_that_comes_back_on_the_old_version_is_verify_failed(rt4k: FakeRT4K, clock: SimpleNamespace) -> None:
    """Not before a minute has passed, as a unit that has not restarted yet answers the same."""
    rt4k.faults.writes.returns = '1.99.21'
    started = clock.now[0]
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert 60 <= clock.now[0] - started < 80
    assert _code(result) == api.VERIFY
    assert result.data == {'applied': None, 'running': '1.99.21', 'staged': '1.99.27', 'firmware': '1.99.21'}
    assert _message(result) == f'the unit answers on 1.99.21, not on the staged 1.99.27 (it ran 1.99.21); {_RECOVERY}'
    assert result.raw[0].startswith('fwup ok ')
    assert len(_flashes(rt4k)) == 1


def test_a_unit_that_answers_on_the_old_version_first_is_waited_for(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It has taken `fwup go` and not restarted yet; it comes back on the staged version and that is a success."""
    rt4k.faults.writes.returns = '1.99.21'

    def restarted(number: int) -> None:
        if number == 3:
            rt4k.firmware = '1.99.27'

    _on_wait(monkeypatch, restarted)
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert result.ok and result.data['firmware'] == '1.99.27'
    assert len(_flashes(rt4k)) == 1


def test_a_unit_that_comes_back_on_another_version_is_verify_failed_at_once(
    rt4k: FakeRT4K, clock: SimpleNamespace
) -> None:
    """Neither the old version nor the staged one: nothing is waited for."""
    rt4k.faults.writes.returns = '1.99.30'
    started = clock.now[0]
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert clock.now[0] - started < 30
    assert _code(result) == api.VERIFY
    assert result.data['firmware'] == '1.99.30'


def test_a_failed_flash_prints_no_token(rt4k: FakeRT4K, capsys: pytest.CaptureFixture[str]) -> None:
    """The text form of `verify_failed` prints the unit's lines for other commands, and not for this one."""
    rt4k.faults.writes.returns = '1.99.30'
    assert cli.main(['fwup', 'go', '1.99.27', '--apply']) == 1
    printed = capsys.readouterr()
    assert 'verify_failed' in printed.err
    assert 'token=' not in printed.out + printed.err
    assert _flashes(rt4k)[0].split()[-1] not in printed.out + printed.err


def test_a_unit_that_comes_back_below_the_floor_is_unsupported(rt4k: FakeRT4K) -> None:
    """As any command says of such a unit, with what may help."""
    rt4k.faults.writes.returns = '1.98.0'
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert _code(result) == api.UNSUPPORTED
    assert result.data['applied'] is None and result.data['firmware'] == '1.98.0'
    assert _message(result).endswith(_RECOVERY)


def test_only_a_version_that_was_read_is_below_the_floor(rt4k: FakeRT4K) -> None:
    """A version that cannot be read is told apart from one that is too old."""
    rt4k.firmware = '1.99.x'
    with pytest.raises(session.UnreadableVersionError):
        session.connect()
    rt4k.firmware = '1.98.0'
    with pytest.raises(session.UnsupportedError) as raised:
        session.connect()
    assert not isinstance(raised.value, session.UnreadableVersionError)


def test_a_version_that_cannot_be_read_is_waited_out(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """A damaged `ver` reply during the wait is not an answer."""
    rt4k.faults.writes.returns = '1.99.x'

    def mended(number: int) -> None:
        if number == 2:
            rt4k.firmware = '1.99.27'

    _on_wait(monkeypatch, mended)
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert result.ok and result.data['firmware'] == '1.99.27'
    assert len(_flashes(rt4k)) == 1


def test_a_unit_that_never_comes_back_says_how_to_recover(rt4k: FakeRT4K, clock: SimpleNamespace) -> None:
    """After five minutes, `no_reply`, with the recovery by hand."""
    rt4k.faults.writes.never_back = True
    started = clock.now[0]
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert 300 <= clock.now[0] - started < 320
    assert _code(result) == api.NO_REPLY
    assert result.data == {'applied': None, 'running': '1.99.21', 'staged': '1.99.27', 'firmware': None}
    assert 'blue reset button' in _message(result)
    assert _message(result) == f'the unit did not answer within 300 s of fwup go; {_RECOVERY}'


def test_a_stay_that_cannot_begin_flashes_nothing(rt4k: FakeRT4K) -> None:
    """The unit will not switch speed, so `fwup go` is not sent and nothing is unknown."""
    rt4k.faults.confirm = False
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert _code(result) == api.PROTOCOL
    assert result.data['applied'] is False
    assert 'not known' not in _message(result)
    assert not _flashes(rt4k)


# What the unit printed for `fwup go` when it was flashed from 1.99.26 to 1.99.34: a line, then NULs, on a port that stayed.
_RECORDED = b'[COM] fwup: flashing /rt4kup.bin (bootloader console: FTDI only)\n' + bytes(400)
# What the old port says after `fwup go`, invented but for the recorded one; None leaves the fake to take the port away.
_noise_cases: dict[str, Any] = {
    'as_recorded': _RECORDED,
    'silence': b'',
    'a_line': b'[COM] flashing\n',
    'binary_without_a_line_end': b'\xff' * 5000,
    'too_many_lines': b'x\n' * 2000,
    'a_bad_command_before_another_line': b'[COM] Bad Command: x\n[COM] flashing\n',
    'a_bad_command_after_another_line': b'[COM] flashing\n[COM] Bad Command: x\n',
    'a_bad_command_before_a_line_too_long': b'[COM] Bad Command: x\n' + b'\xff' * 5000,
    'the_port_gone': None,
}


@pytest.mark.parametrize('noise', _noise_cases.values(), ids=list(_noise_cases))
def test_noise_from_a_restarting_unit_is_not_a_failure(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, noise: Any
) -> None:
    """Whatever follows `fwup go` but one refusal counts as sent, once, and the unit is waited for."""
    reply = getattr(rt4k, '_reply')

    def noisy(line: str) -> bytes:
        if not line.startswith('fwup go'):
            return reply(line)
        rt4k.firmware = '1.99.27'
        return noise

    if noise is not None:
        monkeypatch.setattr(rt4k, '_reply', noisy)
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert result.ok and result.data['applied'] is True
    assert len(_flashes(rt4k)) == 1
    # What was read is kept, however the reply ended.
    if noise in (b'[COM] flashing\n', b'x\n' * 2000):
        assert result.raw[-1] in ('flashing', 'x')
    if noise == _RECORDED:
        assert 'fwup: flashing /rt4kup.bin (bootloader console: FTDI only)' in result.raw
    if noise and noise.startswith(b'[COM] Bad Command: x\n'):
        assert 'Bad Command: x' in result.raw


_lost_cases = {'a_line': 'fwup: installing', 'a_bad_command': 'Bad Command: x'}


@pytest.mark.parametrize('said', _lost_cases.values(), ids=list(_lost_cases))
def test_a_line_read_before_the_port_is_lost_is_kept(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch, said: str
) -> None:
    """It is what the unit printed, and one `Bad Command` line of a reply that broke off is not a refusal."""
    reply = getattr(rt4k, '_reply')
    read = getattr(session.Session, '_read')
    heard: list[session.Session] = []

    def noisy(line: str) -> bytes:
        if not line.startswith('fwup go'):
            return reply(line)
        rt4k.firmware = '1.99.27'
        return f'[COM] {said}\n'.encode()

    def lost(link: session.Session, timeout: float) -> bytes:
        if link in heard:
            raise OSError(errno.EIO, 'Input/output error')
        data = read(link, timeout)
        if said.encode() in data:
            heard.append(link)
        return data

    monkeypatch.setattr(rt4k, '_reply', noisy)
    monkeypatch.setattr(session.Session, '_read', lost)
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert heard
    assert result.ok and result.data['applied'] is True
    assert result.raw[-1] == said
    assert len(_flashes(rt4k)) == 1


def test_a_port_that_fails_to_close_after_fwup_go_does_not_end_the_wait(
    rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The unit may be flashing: it is still looked for, nothing more goes to the old port, and the lock is held."""
    sent = _sent(monkeypatch)
    close = session.Session.close
    real = os.close
    failed: list[int] = []
    held: list[int | None] = []

    def broken(descriptor: int) -> None:
        real(descriptor)
        if descriptor == failed[0]:  # the fake's thread closes its old pty pair about now
            raise OSError(errno.EIO, 'Input/output error')

    def closing(link: session.Session) -> None:
        if failed or not _flashes(rt4k):
            close(link)
            return
        failed.append(getattr(link, '_fd'))
        with monkeypatch.context() as patch:
            patch.setattr(os, 'close', broken)
            close(link)

    monkeypatch.setattr(session.Session, 'close', closing)
    _on_wait(monkeypatch, lambda number: held.append(port.lock_holder()))
    result = on_card(writes.fwup_go, True, version=rt4k.faults.writes.staged)
    assert failed
    assert result.ok and result.data['applied'] is True
    assert held and set(held) == {os.getpid()}
    assert len(_flashes(rt4k)) == 1
    at = next(number for number, (_, data) in enumerate(sent) if data.startswith(b'fwup go'))
    assert not [data for _, data in sent[at + 1 :] if data.startswith(b'baud')]


def test_the_real_clock_and_wait_of_a_flash_are_the_time_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the tests replace reads the monotonic clock and sleeps."""
    waited: list[float] = []
    monkeypatch.setattr(time, 'sleep', waited.append)
    _real_sleep(0.25)
    assert waited == [0.25]
    before = time.monotonic()
    assert before <= _real_now() <= time.monotonic()
