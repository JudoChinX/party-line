"""Tests for the viewing copy of an HDR capture: making it, and `shot.take` saving it."""

from __future__ import annotations

import struct
import tracemalloc
import zlib
from pathlib import Path
from typing import Any
from typing import Optional

import pytest

from party_line import api
from party_line import cli
from party_line import port
from party_line import shot
from tests import pngs
from tests.fake_rt4k import FakeRT4K

CARD = '/screenshots/snap 0.png'
CODES = (0, 64, 96, 128, 200)
VIEWED = (0, 13, 37, 75, 255)


def _grey(codes: tuple[int, ...]) -> list[bytes]:
    """One row of grey pixels with these codes."""
    return [bytes(code for code in codes for _ in range(3))]


def _picture(width: int, height: int, stream: bytes, cicp: bytes = pngs.CICP, datas: int = 1) -> bytes:
    """A PNG whose header, `cICP` and `IDAT` chunks are as given, whether or not they agree."""
    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return b''.join([
        pngs.SIGNATURE,
        pngs.chunk(b'IHDR', header),
        pngs.chunk(b'cICP', cicp),
        pngs.chunk(b'IDAT', stream) * datas,
        pngs.chunk(b'IEND', b''),
    ])


_names = {
    'png': ('a.png', 'a-sdr.png'),
    'no_suffix': ('a', 'a-sdr.png'),
    'upper_case': ('a.PNG', 'a-sdr.png'),
    'another_suffix': ('a.b', 'a.b-sdr.png'),
    'a_folder_with_the_suffix': ('x.png/a', 'x.png/a-sdr.png'),
}


def test_the_pq_curve_at_its_ends_and_middle() -> None:
    """Code 0 is black, 255 is 10,000 nits and 128 is about 94."""
    assert shot.pq_nits(0) == 0.0
    assert shot.pq_nits(255) == pytest.approx(10000, abs=0.01)
    assert shot.pq_nits(128) == pytest.approx(94.07, abs=0.01)


@pytest.mark.parametrize('case', _names.values(), ids=list(_names))
def test_the_copy_is_named_after_the_picture(case: tuple[str, str]) -> None:
    """A final `.png` in any case is replaced by `-sdr.png`; without one it is added."""
    assert shot.sdr_name(case[0]) == case[1]


@pytest.mark.parametrize('compressed', [False, True], ids=['stored', 'compressed'])
def test_the_brightest_code_becomes_white(compressed: bool) -> None:
    """A stored and a compressed picture give the same copy, the same size and without the HDR mark."""
    rows = _grey(CODES)
    copy = shot.to_sdr(shot.build_png(len(CODES), rows, True) if compressed else pngs.stored_png(rows, True))
    assert copy is not None
    assert pngs.decoded(copy) == (len(CODES), _grey(VIEWED), False)


def test_a_black_picture_stays_black() -> None:
    """With no code above 0 there is nothing to expose by, and black stays black."""
    copy = shot.to_sdr(pngs.stored_png([bytes(6), bytes(6)], True))
    assert copy is not None
    assert pngs.decoded(copy) == (2, [bytes(6), bytes(6)], False)


@pytest.mark.parametrize(
    'picture',
    [pngs.stored_png(pngs.pixels(3, 2)), shot.build_png(3, pngs.pixels(3, 2), False)],
    ids=['stored', 'compressed'],
)
def test_a_picture_that_is_not_hdr_has_no_copy(picture: bytes) -> None:
    """Without the `cICP` chunk there is nothing to convert."""
    assert shot.to_sdr(picture) is None


_ROWS = b'\x00' + bytes(6) + b'\x00' + bytes(6)

_unusable: dict[str, bytes] = {
    'one_row_too_many': _picture(2, 1, zlib.compress(_ROWS)),
    'one_row_too_few': _picture(2, 3, zlib.compress(_ROWS)),
    'a_filter_byte_of_1': _picture(2, 2, zlib.compress(_ROWS[:7] + b'\x01' + bytes(6))),
    'a_stream_that_stops_before_its_end': _picture(2, 2, zlib.compress(_ROWS)[:-4]),
    'a_cicp_of_other_values': _picture(2, 2, zlib.compress(_ROWS), cicp=b'\x09\x12\x00\x01'),
    'no_data': _picture(2, 2, b'', datas=0),
    'data_in_two_chunks': _picture(2, 2, zlib.compress(_ROWS), datas=2),
    'a_chunk_cut_short': _picture(2, 2, zlib.compress(_ROWS))[:-20],
    'not_a_png': b'GIF89a' + bytes(60),
}


@pytest.mark.parametrize('picture', _unusable.values(), ids=list(_unusable))
def test_a_stream_that_is_not_the_rows_its_header_gives_is_refused(picture: bytes) -> None:
    """A picture whose chunks or expanded size are not what its header says is a ValueError."""
    with pytest.raises(ValueError):
        shot.to_sdr(picture)


def test_a_damaged_stream_is_a_zlib_error() -> None:
    """A stream that does not expand is zlib's own error."""
    with pytest.raises(zlib.error):
        shot.to_sdr(_picture(2, 2, b'\x78\x9c\xff\xff\xff'))


def test_a_stream_that_expands_past_its_picture_is_cut_off() -> None:
    """A 1x1 picture whose data expands to 64 MiB is refused without the 64 MiB ever being held."""
    packer = zlib.compressobj()
    stream = b''.join(packer.compress(bytes(1 << 20)) for _ in range(64)) + packer.flush()
    picture = _picture(1, 1, stream)
    tracemalloc.start()
    try:
        with pytest.raises(ValueError):
            shot.to_sdr(picture)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 1 << 20


def test_a_picture_of_many_data_chunks_is_refused_without_keeping_them() -> None:
    """A second `IDAT` is refused as it is met, so a file of 100,000 empty ones costs next to nothing."""
    picture = _picture(1, 1, b'', datas=100_000)
    tracemalloc.start()
    try:
        with pytest.raises(ValueError):
            shot.to_sdr(picture)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < len(picture) // 10


def _damaged_hdr() -> bytes:
    """A picture marked as HDR whose data does not expand."""
    return _picture(8, 6, b'\x78\x9c\xff\xff\xff')


def _full_for_the_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the write of a `-sdr.png` file fail, and no other."""
    real = api.save

    def save(path: str, content: bytes) -> None:
        if path.endswith('-sdr.png'):
            raise OSError('disk full')
        real(path, content)

    monkeypatch.setattr(api, 'save', save)


def _taken(out: Path, remove: bool = False, rows: Optional[tuple[int, int]] = None, step: int = 1) -> api.Result:
    """A capture of the output, saved with its viewing copy."""
    return shot.take('output', str(out), rows, step, remove, sdr=True)


def _data(out: Path, removed: bool, sdr: Optional[str]) -> dict[str, Any]:
    """The `data` of a capture of the fake's 8x6 picture saved in this file."""
    return {'path': CARD, 'width': 8, 'height': 6, 'saved': str(out), 'sdr': sdr, 'removed': removed}


_parts: dict[str, tuple[Optional[tuple[int, int]], int]] = {
    'whole': (None, 1),
    'a_band': ((0, 3), 1),
    'a_step_of_2': (None, 2),
}


@pytest.mark.parametrize('case', _parts.values(), ids=list(_parts))
def test_a_capture_is_saved_with_its_copy(
    rt4k: FakeRT4K, tmp_path: Path, case: tuple[Optional[tuple[int, int]], int]
) -> None:
    """Two files, the second made from the first as it was saved, and no bytes in the Result."""
    rt4k.faults.snap.hdr = True
    out, copy = tmp_path / 'out.png', tmp_path / 'out-sdr.png'
    result = _taken(out, rows=case[0], step=case[1])
    assert result.ok and result.content == b''
    assert result.data == _data(out, False, str(copy))
    assert copy.read_bytes() == shot.to_sdr(out.read_bytes())


def test_an_old_copy_is_kept_when_the_capture_is_not_hdr(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """No copy is made, and the one an earlier capture left is neither replaced nor named."""
    assert rt4k.running
    copy = tmp_path / 'out-sdr.png'
    copy.write_bytes(b'old')
    result = _taken(tmp_path / 'out.png')
    assert result.ok and result.data['sdr'] is None and result.content == b''
    assert copy.read_bytes() == b'old'


def test_both_names_are_checked_before_the_port_opens(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """A copy that could not be written is refused before any capture is made."""
    (tmp_path / 'out-sdr.png').mkdir()
    result = _taken(tmp_path / 'out.png')
    assert (result.error or {})['code'] == api.INVALID_ARGUMENT
    assert rt4k.written == b''


def test_a_copy_needs_a_file(rt4k: FakeRT4K) -> None:
    """Without a file there is nothing to make a copy of."""
    result = shot.take('output', None, None, 1, False, sdr=True)
    assert (result.error or {})['code'] == api.INVALID_ARGUMENT
    assert rt4k.written == b''


def test_the_port_is_free_while_the_copy_is_made(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lock is given back after the `rm`, before the calculation starts."""
    rt4k.faults.snap.hdr = True
    real = shot.to_sdr
    seen: list[tuple[Optional[int], str]] = []

    def watched(png: bytes) -> Optional[bytes]:
        seen.append((port.lock_holder(), rt4k.lines[-1]))
        return real(png)

    monkeypatch.setattr(shot, 'to_sdr', watched)
    assert _taken(tmp_path / 'out.png', remove=True).ok
    assert seen == [(None, f'rm {CARD}')]


def test_ctrl_c_while_the_copy_is_made_keeps_the_picture(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The picture is whole, nothing partial is left, the lock is free and the status is 130."""
    rt4k.faults.snap.hdr = True
    folder = tmp_path / 'shots'
    folder.mkdir()

    def interrupted(_png: bytes) -> Optional[bytes]:
        raise KeyboardInterrupt

    monkeypatch.setattr(shot, 'to_sdr', interrupted)
    assert cli.main(['shot', 'output', '-o', str(folder / 'out.png'), '--sdr']) == 130
    assert (folder / 'out.png').read_bytes() == rt4k.files[CARD]
    assert [found.name for found in folder.iterdir()] == ['out.png']
    assert port.lock_holder() is None


def test_a_copy_that_cannot_be_written_is_io_and_keeps_the_picture(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second write fails: `io`, which says where the picture is, with what a success would have said."""
    rt4k.faults.snap.hdr = True
    _full_for_the_copy(monkeypatch)
    out = tmp_path / 'out.png'
    result = _taken(out)
    assert not result.ok and result.data == _data(out, False, None) and result.content == b''
    assert result.error == {
        'code': api.IO,
        'message': f'the picture is saved in {out}, but there is no SDR copy: disk full',
    }
    assert out.read_bytes() == rt4k.files[CARD]


def test_a_copy_that_cannot_be_made_is_a_protocol_error(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A picture that does not expand: `protocol`, with the picture kept and the capture removed as asked."""
    assert rt4k.running
    monkeypatch.setattr(shot, 'fetch_picture', lambda *_: _damaged_hdr())
    out = tmp_path / 'out.png'
    result = _taken(out, remove=True)
    assert not result.ok and result.data == _data(out, True, None) and result.content == b''
    assert (result.error or {})['code'] == api.PROTOCOL
    assert (result.error or {})['message'].startswith(f'the picture is saved in {out}, but there is no SDR copy: ')
    assert out.read_bytes() == _damaged_hdr() and not (tmp_path / 'out-sdr.png').exists()


def test_a_refused_rm_still_makes_the_copy(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """The capture stays on the card, `rm`'s refusal is the code, and the copy is there."""
    rt4k.faults.snap.hdr = True
    rt4k.replies[f'rm {CARD}'] = ['[COM] rm err: busy']
    result = _taken(tmp_path / 'out.png', remove=True)
    assert (result.error or {})['code'] == api.REFUSED
    assert result.data['sdr'] == str(tmp_path / 'out-sdr.png') and (tmp_path / 'out-sdr.png').exists()


def test_a_refused_rm_and_a_failed_copy_are_both_named(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under `rm`'s code, the message names both failures."""
    rt4k.faults.snap.hdr = True
    rt4k.replies[f'rm {CARD}'] = ['[COM] rm err: busy']
    _full_for_the_copy(monkeypatch)
    out = tmp_path / 'out.png'
    result = _taken(out, remove=True)
    assert result.data == _data(out, False, None)
    assert (result.error or {})['code'] == api.REFUSED
    message = (result.error or {})['message']
    assert message.startswith(f'the picture is saved in {out}, but the capture was not removed: ')
    assert message.endswith('; and there is no SDR copy: disk full')
