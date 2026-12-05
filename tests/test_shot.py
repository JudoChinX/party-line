"""Tests for screenshots: the layout of a stored capture, rebuilding a picture, and taking and fetching one."""

from __future__ import annotations

import struct
from typing import Any
from typing import Optional

import pytest

from party_line import commands
from party_line import session
from party_line import shot
from tests import pngs
from tests.fake_rt4k import FakeRT4K

CARD = '/screenshots/snap 0.png'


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

    def __init__(self, content: bytes, total: int) -> None:
        self._content = content
        self._total = total

    def fetch(self, _command: object, _path: str, offset: int = 0, length: Optional[int] = None) -> session.Reply:
        """Part of the file, one byte short of what was asked for when a length was."""
        end = len(self._content) - 1 if length is None else offset + length - 1
        return session.Reply([], self._content[offset:end], {'total': str(self._total)})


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
