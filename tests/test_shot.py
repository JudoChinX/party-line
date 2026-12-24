"""Tests for screenshots: the layout of a stored capture, rebuilding a picture, and taking and fetching one."""

from __future__ import annotations

import struct
import time
from pathlib import Path
from typing import Any
from typing import Optional

import pytest

from party_line import api
from party_line import commands
from party_line import session
from party_line import shot
from tests import pngs
from tests.fake_rt4k import FakeRT4K

CARD = '/screenshots/snap 0.png'
_real_now = getattr(shot, '_now')
_real_sleep = getattr(shot, '_sleep')


def _png(width: int = 5, height: int = 4, hdr: bool = False) -> bytes:
    """A stored capture of a patterned picture."""
    return pngs.stored_png(pngs.pixels(width, height), hdr)


def _ihdr(width: int, height: int, depth: int = 8, kind: int = 2, interlace: int = 0) -> bytes:
    """The header chunk of a picture."""
    return pngs.chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, depth, kind, 0, 0, interlace))


def _joined(*parts: bytes) -> bytes:
    """A head made of chunks."""
    return b''.join(parts)


_headers: dict[str, tuple[bytes, shot.Header]] = {
    'sdr': (_png(5, 4), shot.Header(5, 4, 41, False)),
    'hdr': (_png(5, 4, True), shot.Header(5, 4, 57, True)),
    'wide': (_png(300, 2), shot.Header(300, 2, 41, False)),
    'a_head_cut_after_the_zlib_header': (_png(5, 4)[:44], shot.Header(5, 4, 41, False)),
}


@pytest.mark.parametrize('case', _headers.values(), ids=list(_headers))
def test_the_header_gives_the_size_and_where_the_data_starts(case: tuple[bytes, shot.Header]) -> None:
    """Width, height, the first zlib byte and the HDR flag, from the first bytes."""
    data, expected = case
    assert shot.parse_header(data[: shot.HEAD_BYTES]) == expected


_refused: dict[str, bytes] = {
    'empty': b'',
    'not_a_png': b'GIF89a' + bytes(60),
    'a_truncated_header': pngs.SIGNATURE + _ihdr(5, 4)[:10],
    'cut_before_the_data': _png()[:43],
    'sixteen_bit': _joined(pngs.SIGNATURE, _ihdr(5, 4, depth=16), pngs.chunk(b'IDAT', b'\x78\x01\x00')),
    'palette': _joined(pngs.SIGNATURE, _ihdr(5, 4, kind=3), pngs.chunk(b'IDAT', b'\x78\x01\x00')),
    'interlaced': _joined(pngs.SIGNATURE, _ihdr(5, 4, interlace=1), pngs.chunk(b'IDAT', b'\x78\x01\x00')),
    'zero_width': _joined(pngs.SIGNATURE, _ihdr(0, 4), pngs.chunk(b'IDAT', b'\x78\x01\x00')),
    'zero_height': _joined(pngs.SIGNATURE, _ihdr(5, 0), pngs.chunk(b'IDAT', b'\x78\x01\x00')),
    'too_wide': _joined(pngs.SIGNATURE, _ihdr(8193, 4), pngs.chunk(b'IDAT', b'\x78\x01\x00')),
    'too_high': _joined(pngs.SIGNATURE, _ihdr(5, 8193), pngs.chunk(b'IDAT', b'\x78\x01\x00')),
    'idat_first': _joined(pngs.SIGNATURE, pngs.chunk(b'IDAT', b'\x78\x01\x00'), _ihdr(5, 4)),
    'no_idat': _joined(pngs.SIGNATURE, _ihdr(5, 4), pngs.chunk(b'IEND', b'')),
    'another_chunk_first': _joined(pngs.SIGNATURE, _ihdr(5, 4), pngs.chunk(b'gAMA', bytes(4)), _png()[33:]),
    'a_cicp_of_other_values': _joined(pngs.SIGNATURE, _ihdr(5, 4), pngs.chunk(b'cICP', bytes(4)), _png()[33:]),
    'a_cicp_twice': _joined(pngs.SIGNATURE, _ihdr(5, 4), pngs.chunk(b'cICP', pngs.CICP) * 2, _png()[33:]),
    'ends_after_the_cicp': _joined(pngs.SIGNATURE, _ihdr(5, 4), pngs.chunk(b'cICP', pngs.CICP)),
    'a_chunk_claiming_past_the_head': _joined(pngs.SIGNATURE, _ihdr(5, 4), b'\xff\xff\xff\xffcICP'),
    'a_compressed_zlib_stream': _joined(pngs.SIGNATURE, _ihdr(5, 4), pngs.chunk(b'IDAT', b'\x78\x9c\x05')),
    'not_a_zlib_stream': _joined(pngs.SIGNATURE, _ihdr(5, 4), pngs.chunk(b'IDAT', b'\x00\x01\x00')),
}


@pytest.mark.parametrize('head', _refused.values(), ids=list(_refused))
def test_a_head_that_is_not_the_stored_layout_is_refused(head: bytes) -> None:
    """Anything but the capture the unit writes is a ValueError, never an index or struct error."""
    with pytest.raises(ValueError):
        shot.parse_header(head)


_sizes: dict[str, dict[str, Any]] = {
    'sdr': {'width': 5, 'height': 4, 'hdr': False},
    'hdr': {'width': 5, 'height': 4, 'hdr': True},
    'one_pixel': {'width': 1, 'height': 1, 'hdr': False},
    'wide': {'width': 300, 'height': 3, 'hdr': True},
}


@pytest.mark.parametrize('case', _sizes.values(), ids=list(_sizes))
def test_the_size_from_the_header_is_the_length_of_the_file(case: dict[str, Any]) -> None:
    """`file_size` is what the unit wrote, and `row_offset` points at the row's first pixel."""
    data = _png(case['width'], case['height'], case['hdr'])
    header = shot.parse_header(data[: shot.HEAD_BYTES])
    assert shot.file_size(header) == len(data)
    rows = pngs.pixels(case['width'], case['height'])
    for y in (0, case['height'] - 1):
        start = shot.row_offset(header, y)
        assert data[start : start + case['width'] * 3] == rows[y]


def test_a_full_hd_capture_is_the_size_that_was_measured() -> None:
    """1920x1080 SDR is 6,227,343 bytes, and each row takes 5,766."""
    assert shot.file_size(shot.Header(1920, 1080, 41, False)) == 6227343
    assert shot.row_stride(1920) == 5766
    assert shot.file_size(shot.Header(3840, 2160, 57, True)) == 24896239


@pytest.mark.parametrize('hdr', [False, True], ids=['sdr', 'hdr'])
@pytest.mark.parametrize('size', [(1, 1), (5, 4), (300, 3)], ids=['one_pixel', 'small', 'wide'])
def test_a_built_picture_decodes_to_the_rows_given(size: tuple[int, int], hdr: bool) -> None:
    """The PNG is compressed, has the HDR chunk only when asked for, and holds exactly the rows."""
    rows = pngs.pixels(*size)
    assert pngs.decoded(shot.build_png(size[0], rows, hdr)) == (size[0], rows, hdr)


def test_a_built_picture_is_smaller_than_a_stored_one_of_flat_colour() -> None:
    """Rebuilding compresses; a flat picture shrinks to a fraction of what the unit stores."""
    rows = [bytes(300)] * 40
    assert len(shot.build_png(100, rows, False)) < len(pngs.stored_png(rows)) // 10


_unbuildable: dict[str, tuple[int, list[bytes]]] = {
    'no_rows': (2, []),
    'zero_width': (0, [b'']),
    'a_short_row': (2, [bytes(6), bytes(5)]),
    'a_long_row': (2, [bytes(7)]),
    'too_wide': (shot.MAX_DIMENSION + 1, [bytes(3 * (shot.MAX_DIMENSION + 1))]),
}


@pytest.mark.parametrize('case', _unbuildable.values(), ids=list(_unbuildable))
def test_rows_that_do_not_make_a_picture_are_refused(case: tuple[int, list[bytes]]) -> None:
    """A width and rows that disagree, or are out of range, are a ValueError."""
    with pytest.raises(ValueError):
        shot.build_png(case[0], case[1], False)


def _card(rt4k: FakeRT4K, width: int, height: int, hdr: bool = False) -> list[bytes]:
    """Put a stored capture on the fake's card, and return its rows."""
    rows = pngs.pixels(width, height)
    rt4k.files[CARD] = pngs.stored_png(rows, hdr)
    return rows


def _gets(rt4k: FakeRT4K) -> list[str]:
    """The ranged reads the fake was sent."""
    return [line for line in rt4k.lines if line.startswith('get ')]


def _means(row: bytes, step: int) -> bytes:
    """The mean of each run of `step` pixels of a row, worked out a pixel at a time."""
    pixels = [row[at : at + 3] for at in range(0, len(row), 3)]
    runs = [pixels[at : at + step] for at in range(0, len(pixels), step)]
    return bytes(sum(pixel[channel] for pixel in run) // len(run) for run in runs for channel in range(3))


def test_a_whole_capture_is_read_as_it_is_stored(rt4k: FakeRT4K) -> None:
    """No rows and no step: the bytes on the card, in one read."""
    _card(rt4k, 8, 8)
    result = shot.get(CARD, None, 1)
    assert result.ok and result.content == rt4k.files[CARD]
    assert result.data == {'path': CARD, 'size': len(rt4k.files[CARD])}
    assert len(_gets(rt4k)) == 1


def test_a_band_reads_only_the_header_and_one_run(rt4k: FakeRT4K) -> None:
    """Rows 10 up to 20 of 30: two reads, the second holding just those rows, and a picture of them."""
    rows = _card(rt4k, 8, 30)
    result = shot.get(CARD, (10, 20), 1)
    assert result.ok
    assert pngs.decoded(result.content) == (8, rows[10:20], False)
    reads = _gets(rt4k)
    assert len(reads) == 2
    assert reads[0].startswith(f'get -a -o 0 -l {shot.HEAD_BYTES} -- ')
    assert reads[1].startswith(f'get -a -o {shot.row_offset(shot.Header(8, 30, 41, False), 10) - 6} -l {10 * 30} -- ')


def test_the_last_row_can_be_read_alone(rt4k: FakeRT4K) -> None:
    """A band of one row at the end of the file."""
    rows = _card(rt4k, 4, 6)
    assert pngs.decoded(shot.get(CARD, (5, 6), 1).content) == (4, rows[5:], False)


_steps: dict[str, dict[str, Any]] = {
    'a_quarter': {'width': 8, 'height': 8, 'step': 4, 'rows': None, 'hdr': False},
    'a_width_that_leaves_a_short_run': {'width': 5, 'height': 7, 'step': 2, 'rows': None, 'hdr': False},
    'a_band_of_a_scaled_copy': {'width': 9, 'height': 12, 'step': 3, 'rows': (3, 10), 'hdr': True},
    'the_most_it_allows': {'width': 20, 'height': 20, 'step': 16, 'rows': None, 'hdr': False},
    'a_step_of_one_with_a_band': {'width': 3, 'height': 5, 'step': 1, 'rows': (1, 4), 'hdr': False},
}


@pytest.mark.parametrize('case', _steps.values(), ids=list(_steps))
def test_a_scaled_copy_is_the_mean_of_each_run_of_pixels_in_every_nth_row(rt4k: FakeRT4K, case: dict[str, Any]) -> None:
    """Averaged, not decimated: each output pixel is the per-channel integer mean of its run in a kept row."""
    rows = _card(rt4k, case['width'], case['height'], case['hdr'])
    first, last = case['rows'] or (0, case['height'])
    result = shot.get(CARD, case['rows'], case['step'])
    expected = [_means(row, case['step']) for row in rows[first : last : case['step']]]
    assert result.ok
    assert pngs.decoded(result.content) == (-(-case['width'] // case['step']), expected, case['hdr'])
    assert len(_gets(rt4k)) == 1 + len(expected) * (case['step'] > 1) + (case['step'] == 1)


def test_a_scaled_picture_of_eight_by_eight_is_two_by_two(rt4k: FakeRT4K) -> None:
    """Step 4 of 8x8: rows 0 and 4, two pixels each, every one the mean of four."""
    rows = _card(rt4k, 8, 8)
    width, found, _ = pngs.decoded(shot.get(CARD, None, 4).content)
    assert (width, len(found)) == (2, 2)
    assert found[0][:3] == bytes(sum(rows[0][pixel * 3 + channel] for pixel in range(4)) // 4 for channel in range(3))


def test_a_size_the_header_does_not_account_for_is_an_error(rt4k: FakeRT4K) -> None:
    """The unit's `total` must equal the size the header implies, for a band and for the whole file."""
    _card(rt4k, 8, 8)
    rt4k.faults.claim_total = len(rt4k.files[CARD]) - 1
    for rows in (None, (0, 4)):
        result = shot.get(CARD, rows, 1)
        assert (result.ok, (result.error or {})['code']) == (False, 'protocol')
        assert 'its header implies' in (result.error or {})['message']


def test_a_file_shorter_than_its_header_says_is_an_error(rt4k: FakeRT4K) -> None:
    """The size is claimed right but the bytes are not there: no picture is made of what came."""
    _card(rt4k, 8, 8)
    whole = len(rt4k.files[CARD])
    rt4k.files[CARD] = rt4k.files[CARD][: whole - 100]
    rt4k.faults.claim_total = whole
    for rows in (None, (6, 8)):
        result = shot.get(CARD, rows, 1)
        assert (result.ok, (result.error or {})['code']) == (False, 'protocol')


@pytest.mark.parametrize('content', [bytes(400), b'x' * 10], ids=['not_a_png', 'shorter_than_a_header'])
def test_a_file_that_is_not_a_capture_is_an_error(rt4k: FakeRT4K, content: bytes) -> None:
    """Whatever the card holds under that name, a parse failure is a `protocol` failure, not a traceback."""
    rt4k.files[CARD] = content
    for rows in (None, (0, 1)):
        result = shot.get(CARD, rows, 1)
        assert (result.ok, (result.error or {})['code']) == (False, 'protocol')
        assert 'laid out' in (result.error or {})['message']


def test_a_capture_that_is_not_there_is_refused(rt4k: FakeRT4K) -> None:
    """The unit's own `cannot open` is reported as it is."""
    assert rt4k.running
    result = shot.get(CARD, (0, 1), 1)
    assert (result.ok, (result.error or {})['code']) == (False, 'refused')


_bad_arguments: dict[str, tuple[str, Optional[tuple[int, int]], int]] = {
    'a_card_path': ('/profile/DV1/MENU.rt4', None, 1),
    'a_path_with_dots': ('/screenshots/../x.png', None, 1),
    'step_zero': (CARD, None, 0),
    'step_negative': (CARD, None, -1),
    'step_over_the_limit': (CARD, None, 17),
    'rows_reversed': (CARD, (5, 2), 1),
    'rows_empty': (CARD, (3, 3), 1),
    'rows_negative': (CARD, (-1, 3), 1),
    'rows_past_any_picture': (CARD, (0, 8193), 1),
}


@pytest.mark.parametrize('case', _bad_arguments.values(), ids=list(_bad_arguments))
def test_an_argument_that_is_not_allowed_never_opens_the_port(rt4k: FakeRT4K, case: Any) -> None:
    """The path, rows and step are checked first: `invalid_argument`, nothing sent."""
    result = shot.get(*case)
    assert (result.ok, (result.error or {})['code']) == (False, 'invalid_argument')
    assert rt4k.written == b''


def test_rows_past_this_picture_are_refused_once_its_height_is_known(rt4k: FakeRT4K) -> None:
    """Only the header has been read when the band is found to reach past the end."""
    _card(rt4k, 8, 8)
    result = shot.get(CARD, (4, 9), 1)
    assert (result.ok, (result.error or {})['code']) == (False, 'invalid_argument')
    assert len(_gets(rt4k)) == 1


class _ShortLink:
    """A session whose reads come back with fewer bytes than were asked for, as a unit changing its mind would."""

    def __init__(self, content: bytes, total: int, ranged_total: Optional[int] = None) -> None:
        self._content = content
        self._total = total
        self._ranged_total = total if ranged_total is None else ranged_total

    def fetch(self, _command: object, _path: str, offset: int = 0, length: Optional[int] = None) -> session.Reply:
        """Part of the file, one byte short of what was asked for when a length was."""
        end = len(self._content) - 1 if length is None else offset + length - 1
        return session.Reply([], self._content[offset:end], {'total': str(self._total)})

    def fetch_ranges(self, _command: object, _path: str, ranges: list[tuple[int, int]]) -> session.Ranged:
        """Each range one byte short."""
        return session.Ranged(
            [self._content[offset : offset + length - 1] for offset, length in ranges], str(self._ranged_total)
        )


@pytest.mark.parametrize('case', [(None, 1), ((0, 2), 1), (None, 2)], ids=['whole', 'band', 'scaled'])
def test_a_read_that_comes_back_the_wrong_length_is_an_error(case: tuple[Optional[tuple[int, int]], int]) -> None:
    """Fewer bytes than a read asked for, whatever the unit said the file's size was, are never made into a picture."""
    content = pngs.stored_png(pngs.pixels(8, 8))
    with pytest.raises(session.SessionError, match='not the'):
        shot.fetch_picture(_ShortLink(content, len(content)), CARD, *case)


_rows_text: dict[str, tuple[str, Optional[tuple[int, int]]]] = {
    'a_band': ('10:20', (10, 20)),
    'from_the_top': ('0:1', (0, 1)),
    'nothing': ('', None),
    'no_colon': ('10', None),
    'a_word': ('a:b', None),
    'a_sign': ('-1:5', None),
    'a_third_part': ('1:2:3', None),
    'empty_ends': (':', None),
    'a_plus': ('+1:5', None),
    'nine_digits': ('0:999999999', (0, 999999999)),
    'ten_digits': ('0:1000000000', None),
    'more_digits_than_int_takes': ('0:' + '9' * 5000, None),
    'arabic_indic_digits': ('\u0661:\u0662', None),
}


@pytest.mark.parametrize('case', _rows_text.values(), ids=list(_rows_text))
def test_rows_are_two_decimal_numbers_around_a_colon(case: tuple[str, Optional[tuple[int, int]]]) -> None:
    """`A:B` and nothing else."""
    text, expected = case
    if expected is None:
        with pytest.raises(commands.ValidationError):
            shot.parse_rows(text)
    else:
        assert shot.parse_rows(text) == expected


def _snaps(rt4k: FakeRT4K) -> list[str]:
    """The lines of the capture dialogue the fake was sent."""
    return [line for line in rt4k.lines if line.split()[0] in ('snap', 'rm')]


def _code(result: Any) -> str:
    """The error code of a Result that failed."""
    assert not result.ok
    return str(result.error['code'])


def test_a_capture_is_asked_for_and_polled_until_the_unit_is_idle(rt4k: FakeRT4K, sleeps: list[float]) -> None:
    """`snap`, `snap 2` for the output, then `snap` every SNAP_POLL_S until it says idle; nothing is fetched."""
    result = shot.take('output', None, None, 1, False)
    assert result.ok and result.raw == ['/screenshots/snap 0.png']
    assert result.data == {
        'path': '/screenshots/snap 0.png',
        'width': 8,
        'height': 6,
        'saved': None,
        'sdr': None,
        'removed': False,
    }
    assert _snaps(rt4k) == ['snap', 'snap 2', 'snap', 'snap', 'snap']
    assert sleeps.count(shot.SNAP_POLL_S) == 3
    assert not _gets(rt4k) and '/screenshots/snap 0.png' in rt4k.files


def test_the_input_is_slot_one(rt4k: FakeRT4K) -> None:
    """`input` is `snap 1`."""
    assert shot.take('input', None, None, 1, False).ok
    assert _snaps(rt4k)[1] == 'snap 1'


def test_a_second_capture_is_a_second_file(rt4k: FakeRT4K) -> None:
    """The unit numbers its captures; each run reports its own."""
    paths = [shot.take('output', None, None, 1, False).data['path'] for _ in range(2)]
    assert paths == ['/screenshots/snap 0.png', '/screenshots/snap 1.png']
    assert set(paths) <= set(rt4k.files)


def test_the_timing_is_the_proven_one(rt4k: FakeRT4K, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reply to `snap 1|2` is waited for 2 s, and a capture polled every 2 s for at most 900 s."""
    firsts: list[object] = []
    real = session.Session.send

    def spy(link: session.Session, command: Any, value: Optional[str] = None, **fields: Any) -> session.Reply:
        firsts.append((command.name, fields.get('first')))
        return real(link, command, value, **fields)

    monkeypatch.setattr(session.Session, 'send', spy)
    assert rt4k.running
    assert shot.take('input', None, None, 1, False).ok
    assert ('snap-take', 2.0) in firsts and (shot.SNAP_REPLY_S, shot.SNAP_POLL_S, shot.SNAP_MAX_S) == (2.0, 2.0, 900)


def test_a_capture_is_saved_to_the_file(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """With a file, the picture is fetched whole as stored, saved, and still on the card."""
    target = tmp_path / 'out.png'
    result = shot.take('output', str(target), None, 1, False)
    assert result.ok and result.data['saved'] == str(target) and result.data['removed'] is False
    assert target.read_bytes() == rt4k.files['/screenshots/snap 0.png']
    assert [line.split()[0] for line in _snaps(rt4k)] == ['snap'] * 5 and len(_gets(rt4k)) == 1


def test_a_band_and_a_scale_go_to_the_picture_saved(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """The rows and step are those of `fetch_picture`, with the capture's name from the unit."""
    rt4k.faults.snap.size = (8, 12)
    target = tmp_path / 'band.png'
    assert shot.take('output', str(target), (4, 8), 2, False).ok
    assert pngs.decoded(target.read_bytes())[0] == 4 and len(pngs.decoded(target.read_bytes())[1]) == 2


def test_a_firmware_without_snap_is_unsupported_and_snap_is_never_sent(rt4k: FakeRT4K) -> None:
    """1.99.8 is below the first firmware with `snap`."""
    rt4k.firmware = '1.99.8'
    result = shot.take('output', None, None, 1, False)
    assert _code(result) == 'unsupported' and _snaps(rt4k) == []


def test_a_unit_already_capturing_is_refused_and_no_capture_is_started(rt4k: FakeRT4K) -> None:
    """State 2 at the start: nothing but the status is sent."""
    rt4k.faults.snap.busy = True
    result = shot.take('output', None, None, 1, False)
    assert _code(result) == 'refused' and 'already running' in (result.error or {})['message']
    assert _snaps(rt4k) == ['snap']


def test_lost_rows_are_a_protocol_error_that_says_where_the_capture_is(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """A capture with lost rows is not fetched, and the operator is told where it is."""
    rt4k.faults.snap.lost = 3
    result = shot.take('output', str(tmp_path / 'out.png'), None, 1, False)
    assert _code(result) == 'protocol' and '3 rows' in (result.error or {})['message']
    assert result.data['path'] == '/screenshots/snap 0.png' and 'snap 0.png' in (result.error or {})['message']
    assert not _gets(rt4k) and not (tmp_path / 'out.png').exists()


def test_a_capture_that_never_ends_is_given_up_on_at_the_real_deadline(rt4k: FakeRT4K, clock: Any) -> None:
    """900 s of the virtual clock, polled every 2 s, then a protocol error: the constant itself is what is tested."""
    rt4k.faults.snap.polls = 10**9
    result = shot.take('output', None, None, 1, False)
    assert _code(result) == 'protocol' and 'still running after 900 s' in (result.error or {})['message']
    assert 900 <= clock.now[0] < 920 + 900 * 0.2
    assert 350 < len(_snaps(rt4k)) < 460


_garbled: dict[str, tuple[str, list[str]]] = {
    'a_status_without_its_numbers': ('snap', ['[COM] snap state x row 0 lost 0']),
    'a_status_that_is_something_else': ('snap', ['[COM] hello']),
    'no_name': ('snap 2', ['[COM] snap: 8x6']),
    'a_garbled_size': ('snap 2', ['[COM] snap: snap 0.png 8xsix']),
    'a_name_that_is_not_a_screenshot': ('snap 2', ['[COM] snap: ../x 8x6']),
    'a_wildcard': ('snap 2', ['[COM] snap: *.png 8x6']),
    'a_semicolon': ('snap 2', ['[COM] snap: a;b.png 8x6']),
    'a_name_starting_with_a_space': ('snap 2', ['[COM] snap:  .png 8x6']),
    'a_dollar': ('snap 2', ['[COM] snap: $(x).png 8x6']),
    'a_name_too_long': ('snap 2', [f'[COM] snap: {"a" * 65}.png 8x6']),
    'a_name_that_is_not_a_picture': ('snap 2', ['[COM] snap: snap 0.txt 8x6']),
}


@pytest.mark.parametrize('case', _garbled.values(), ids=list(_garbled))
def test_an_answer_that_cannot_be_read_is_a_protocol_error(rt4k: FakeRT4K, case: tuple[str, list[str]]) -> None:
    """A garbled number is dropped by the parser, and a dropped key is never read as idle or as done."""
    rt4k.replies[case[0]] = case[1]
    assert _code(shot.take('output', None, None, 1, False)) == 'protocol'


def test_a_refusal_of_snap_is_refused(rt4k: FakeRT4K) -> None:
    """The unit's `Bad Command` is a refusal."""
    rt4k.replies['snap 2'] = ['[COM] Bad Command: snap 2']
    assert _code(shot.take('output', None, None, 1, False)) == 'refused'


def test_a_failure_after_the_capture_says_where_it_is_and_saves_nothing(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """The fetch fails: the capture stays on the card, the file is not made, and the message names the capture."""
    rt4k.faults.claim_total = 7
    target = tmp_path / 'out.png'
    result = shot.take('output', str(target), None, 1, False)
    assert _code(result) == 'protocol' and result.data['path'] == '/screenshots/snap 0.png'
    assert '/screenshots/snap 0.png' in (result.error or {})['message']
    assert not target.exists() and '/screenshots/snap 0.png' in rt4k.files


def test_a_file_that_cannot_be_written_is_io_and_the_capture_stays(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write fails after the fetch: `io`, with the capture still on the card and said to be."""

    def full(_path: str, _content: bytes) -> None:
        raise OSError('disk full')

    monkeypatch.setattr(api, 'save', full)
    result = shot.take('output', str(tmp_path / 'out.png'), None, 1, False)
    assert _code(result) == 'io' and 'disk full' in (result.error or {})['message']
    assert '/screenshots/snap 0.png' in (result.error or {})['message'] and '/screenshots/snap 0.png' in rt4k.files


_never_opened: dict[str, tuple[str, Optional[str], Any, int]] = {
    'a_source_that_is_neither': ('menu', None, None, 1),
    'rows_without_a_file': ('output', None, (0, 2), 1),
    'a_step_without_a_file': ('output', None, None, 2),
    'a_missing_folder': ('output', 'NO/out.png', None, 1),
    'a_step_too_large': ('output', 'OUT', None, 17),
    'a_step_of_zero': ('output', 'OUT', None, 0),
    'reversed_rows': ('output', 'OUT', (5, 1), 1),
}


@pytest.mark.parametrize('case', _never_opened.values(), ids=list(_never_opened))
def test_an_argument_that_is_not_allowed_never_opens_the_port_for_a_capture(
    rt4k: FakeRT4K, tmp_path: Path, case: tuple[str, Optional[str], Any, int]
) -> None:
    """Source, file, rows and step are all checked first."""
    source, out, rows, step = case
    out = None if out is None else out.replace('NO', str(tmp_path / 'no')).replace('OUT', str(tmp_path / 'out.png'))
    assert _code(shot.take(source, out, rows, step, False)) == 'invalid_argument'
    assert rt4k.written == b''


def test_the_real_clock_and_wait_are_the_monotonic_clock_and_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the tests replace is `time.monotonic` and `time.sleep`."""
    before = time.monotonic()
    assert before <= _real_now() <= time.monotonic()
    waited: list[float] = []
    monkeypatch.setattr(time, 'sleep', waited.append)
    _real_sleep(2.0)
    assert waited == [2.0]


def _wire(rt4k: FakeRT4K) -> list[str]:
    """Every line of the capture dialogue and every read, in the order sent."""
    return [line.split(' --')[0] for line in rt4k.lines if line.split()[0] in ('snap', 'rm', 'get')]


def test_the_capture_just_taken_is_removed_after_it_is_saved(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """One `rm` of that file, sent after the last read, and the file on the card is gone."""
    target = tmp_path / 'out.png'
    result = shot.take('output', str(target), None, 1, True)
    assert result.ok and result.data['removed'] is True and result.data['saved'] == str(target)
    assert [line for line in rt4k.lines if line.startswith('rm')] == ['rm /screenshots/snap 0.png']
    last_read = max(at for at, line in enumerate(rt4k.lines) if line.startswith('get '))
    assert rt4k.lines.index('rm /screenshots/snap 0.png') > last_read
    assert '/screenshots/snap 0.png' not in rt4k.files
    assert target.read_bytes() == pngs.stored_png(pngs.pixels(8, 6))


def test_only_the_capture_this_run_took_is_removed(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """Older captures on the card, even the one the next would be numbered after, are not touched."""
    older = pngs.stored_png(pngs.pixels(2, 2))
    rt4k.files['/screenshots/snap 0.png'] = older
    rt4k.files['/screenshots/other.png'] = older
    assert shot.take('output', str(tmp_path / 'out.png'), None, 1, False).ok
    result = shot.take('output', str(tmp_path / 'out2.png'), None, 1, True)
    assert result.data['path'] == '/screenshots/snap 1.png'
    assert [line for line in rt4k.lines if line.startswith('rm')] == ['rm /screenshots/snap 1.png']
    assert sorted(rt4k.files) == ['/screenshots/other.png', '/screenshots/snap 0.png']


def test_a_failed_fetch_sends_no_rm_and_leaves_the_capture(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """The picture could not be read, so the only copy stays on the card."""
    rt4k.faults.claim_total = 7
    result = shot.take('output', str(tmp_path / 'out.png'), None, 1, True)
    assert _code(result) == 'protocol' and result.data['path'] == '/screenshots/snap 0.png'
    assert not [line for line in rt4k.lines if line.startswith('rm')]
    assert '/screenshots/snap 0.png' in rt4k.files and not (tmp_path / 'out.png').exists()


def test_a_failed_save_sends_no_rm_and_leaves_the_capture(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The picture was read but not kept, so the capture is not removed."""

    def full(_path: str, _content: bytes) -> None:
        raise OSError('disk full')

    monkeypatch.setattr(api, 'save', full)
    result = shot.take('output', str(tmp_path / 'out.png'), None, 1, True)
    assert _code(result) == 'io'
    assert not [line for line in rt4k.lines if line.startswith('rm')] and '/screenshots/snap 0.png' in rt4k.files


def test_lost_rows_send_no_rm_either(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """A capture with lost rows is neither fetched nor removed."""
    rt4k.faults.snap.lost = 1
    assert _code(shot.take('output', str(tmp_path / 'out.png'), None, 1, True)) == 'protocol'
    assert not [line for line in rt4k.lines if line.startswith(('rm', 'get'))]


def test_a_refused_rm_is_a_failure_that_says_the_picture_is_saved(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """The picture is safe in its file; the capture is still on the card, and the unit's refusal is the code."""
    rt4k.replies['rm /screenshots/snap 0.png'] = ['[COM] rm err: busy']
    target = tmp_path / 'out.png'
    result = shot.take('output', str(target), None, 1, True)
    assert _code(result) == 'refused' and result.data['removed'] is False and result.data['saved'] == str(target)
    assert f'saved in {target}' in (result.error or {})['message']
    assert target.exists() and '/screenshots/snap 0.png' in rt4k.files


def test_rm_needs_a_file_and_the_port_stays_closed(rt4k: FakeRT4K) -> None:
    """Removing what was never fetched would lose the picture."""
    result = shot.take('output', None, None, 1, True)
    assert _code(result) == 'invalid_argument' and rt4k.written == b''


def test_the_wire_order_is_status_take_polls_reads_then_rm(rt4k: FakeRT4K, tmp_path: Path) -> None:
    """Nothing but the capture's own rm is sent after the picture is read."""
    assert shot.take('output', str(tmp_path / 'out.png'), None, 1, True).ok
    wire = _wire(rt4k)
    assert wire[:2] == ['snap', 'snap 2'] and wire[-1] == 'rm /screenshots/snap 0.png'
    assert set(wire[2:-2]) <= {'snap'} | {line for line in wire if line.startswith('get ')}


@pytest.mark.parametrize('height', [4, 40, 200])
def test_a_scaled_picture_costs_two_stays_at_the_transfer_speed_whatever_its_height(
    rt4k: FakeRT4K, height: int
) -> None:
    """The header, then every kept row: four `baud` lines for each of two stays, never a pair for each row."""
    _card(rt4k, 16, height)
    assert shot.get(CARD, None, 4).ok
    assert len([line for line in rt4k.lines if line.startswith('baud')]) <= 8
    assert len(_gets(rt4k)) == 1 + len(range(0, height, 4))


def test_a_band_costs_two_stays_too(rt4k: FakeRT4K) -> None:
    """The header, then one run."""
    _card(rt4k, 16, 40)
    assert shot.get(CARD, (5, 25), 1).ok
    assert len([line for line in rt4k.lines if line.startswith('baud')]) == 8


def test_a_size_that_changes_between_the_header_and_the_rows_is_an_error() -> None:
    """The unit's size for the file must agree with the header in the read of the rows too."""
    content = pngs.stored_png(pngs.pixels(8, 8))
    with pytest.raises(session.SessionError, match='its header implies|it has'):
        shot.fetch_picture(_ShortLink(content, len(content), len(content) + 1), CARD, (0, 2), 1)


@pytest.mark.parametrize('name', ['snap 0.png', 'SNAP-1_x.PNG', 'a.b.png', 'a' * 64 + '.png'])
def test_a_plain_capture_name_is_accepted_and_removed_by_that_name(rt4k: FakeRT4K, tmp_path: Path, name: str) -> None:
    """Letters, digits, spaces, dots, dashes and underscores: the name the unit gave is the one removed."""
    rt4k.replies['snap 2'] = [f'[COM] snap: {name} 8x6']
    rt4k.files[f'/screenshots/{name}'] = pngs.stored_png(pngs.pixels(8, 6))
    assert shot.take('output', str(tmp_path / 'out.png'), None, 1, True).ok
    assert [line for line in rt4k.lines if line.startswith('rm')] == [f'rm /screenshots/{name}']


@pytest.mark.parametrize('name', ['*.png', 'a;b.png', ' .png', '.hidden.png'])
def test_an_odd_capture_name_is_a_protocol_error_and_nothing_is_fetched_or_removed(
    rt4k: FakeRT4K, tmp_path: Path, name: str
) -> None:
    """The unit's name is untrusted: a wildcard or a separator is never put in a command."""
    rt4k.replies['snap 2'] = [f'[COM] snap: {name} 8x6']
    result = shot.take('output', str(tmp_path / 'out.png'), None, 1, True)
    assert _code(result) == 'protocol'
    assert not [line for line in rt4k.lines if line.startswith(('rm', 'get'))]


def _damaged(rt4k: FakeRT4K, row: int, at: int, value: int, width: int = 6, height: int = 8) -> None:
    """Change one byte of a row's block header or filter byte in the stored capture on the card."""
    _card(rt4k, width, height)
    content = bytearray(rt4k.files[CARD])
    content[shot.row_offset(shot.Header(width, height, 41, False), row) - 6 + at] = value
    rt4k.files[CARD] = bytes(content)


_bad_rows: dict[str, tuple[int, int]] = {
    'a_compressed_block': (0, 0x02),
    'a_length_that_is_not_the_row': (1, 0x05),
    'a_check_that_does_not_match': (3, 0x00),
    'a_filter_of_sub': (5, 1),
    'a_filter_of_paeth': (5, 4),
}


@pytest.mark.parametrize('case', _bad_rows.values(), ids=list(_bad_rows))
@pytest.mark.parametrize('how', [((2, 5), 1), (None, 2)], ids=['band', 'scaled'])
def test_a_row_that_is_not_one_unfiltered_stored_block_is_a_protocol_error(
    rt4k: FakeRT4K, case: tuple[int, int], how: tuple[Optional[tuple[int, int]], int]
) -> None:
    """Pixels are never taken from a row whose filter or block would change what they mean."""
    _damaged(rt4k, 4, *case)
    result = shot.get(CARD, *how)
    assert _code(result) == 'protocol' and 'unfiltered block' in (result.error or {})['message']
    assert result.content == b''


def test_a_row_outside_the_ones_read_is_not_looked_at(rt4k: FakeRT4K) -> None:
    """Only the rows asked for are checked."""
    _damaged(rt4k, 7, 5, 1)
    assert shot.get(CARD, (0, 4), 1).ok


class _NoSend:
    """A session that fails the test if anything is sent on it."""

    def send(self, *_args: object, **_fields: object) -> None:
        """Never expected."""
        raise AssertionError('something was sent')


class _IdleLink:
    """A session that says the capture is done, and fails the test if an `rm` is sent."""

    def send(self, command: Any, *_args: object, **_fields: object) -> session.Reply:
        """The idle status; nothing else is expected."""
        assert command.name == 'snap-status'
        return session.Reply(['snap state 0 row 6 lost 0'])


def test_the_rm_itself_refuses_to_go_without_a_saved_picture() -> None:
    """The guard is in the function that sends it, not only in `take`'s check of its arguments."""
    removed = getattr(shot, '_removed')
    with pytest.raises(ValueError, match='not removed unless'):
        removed(_NoSend(), '/screenshots/snap 0.png', None)


def test_finishing_a_capture_to_remove_with_no_file_sends_nothing() -> None:
    """Asked directly to remove without saving, the capture's wrap-up stops before the `rm`."""
    finished = getattr(shot, '_finished')
    keep = getattr(shot, '_Keep')(None, None, 1, True)
    taken = {'width': 8, 'height': 6}
    with pytest.raises(ValueError, match='not removed unless'):
        finished(_IdleLink(), '/screenshots/snap 0.png', taken, keep)


def test_the_rm_waits_as_long_for_its_first_line_as_the_capture_does(
    rt4k: FakeRT4K, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting a large file can take longer than the usual wait for a reply."""
    firsts: list[tuple[str, object]] = []
    real = session.Session.send

    def spy(link: session.Session, command: Any, value: Optional[str] = None, **fields: Any) -> session.Reply:
        firsts.append((command.name, fields.get('first')))
        return real(link, command, value, **fields)

    monkeypatch.setattr(session.Session, 'send', spy)
    assert rt4k.running
    assert shot.take('output', str(tmp_path / 'out.png'), None, 1, True).ok
    assert ('rm', shot.SNAP_REPLY_S) in firsts and shot.SNAP_REPLY_S == 2.0


def test_a_capture_reply_without_the_snap_line_is_refused(rt4k: FakeRT4K) -> None:
    """Lines that are not the capture's own reply are not taken for it."""
    rt4k.replies['snap 2'] = ['[COM] something else']
    assert _code(shot.take('output', None, None, 1, False)) == 'refused'
