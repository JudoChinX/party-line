"""Tests for screenshots: the layout of a stored capture, rebuilding a picture, and taking and fetching one."""

from __future__ import annotations

import struct
from typing import Any

import pytest

from party_line import shot
from tests import pngs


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
