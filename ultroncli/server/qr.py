"""Tiny QR code generator - stdlib only, no dependencies.

UltronCLI ships zero third-party packages, but "open this on your phone"
is much nicer with a scannable code than with a URL the user has to type
on a touch keyboard.  This module implements the part of ISO/IEC 18004
that UltronCLI actually needs:

  * byte mode (UTF-8) - every URL fits
  * error correction level M (robust enough for a screen, small matrix)
  * versions 1-10 (up to 213 bytes of payload)
  * automatic mask selection using the four standard penalty rules

    >>> for row in matrix("http://192.168.1.20:8787/"):
    ...     print("".join("##" if m else "  " for m in row))
"""

from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

# --------------------------------------------------------------------------
# tables (error correction level M)
# --------------------------------------------------------------------------
# version -> (ec codewords per block, [(block count, data codewords), ...])
_BLOCKS_M: Dict[int, Tuple[int, Sequence[Tuple[int, int]]]] = {
    1: (10, ((1, 16),)),
    2: (16, ((1, 28),)),
    3: (26, ((1, 44),)),
    4: (18, ((2, 32),)),
    5: (24, ((2, 43),)),
    6: (16, ((4, 27),)),
    7: (18, ((4, 31),)),
    8: (22, ((2, 38), (2, 39))),
    9: (22, ((3, 36), (2, 37))),
    10: (26, ((4, 43), (1, 44))),
}

# version -> (total codewords, remainder bits)
_TOTAL_CODEWORDS = {1: 26, 2: 44, 3: 70, 4: 100, 5: 134,
                    6: 172, 7: 196, 8: 242, 9: 292, 10: 346}
_REMAINDER_BITS = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7,
                   7: 0, 8: 0, 9: 0, 10: 0}

# version -> alignment pattern centre coordinates
_ALIGN = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}

_MAX_VERSION = 10
_ECC_M_BITS = 0b00          # format-info bits for level M
_QUIET = 4                  # quiet zone modules on every side


def data_capacity(version: int) -> int:
    """Data codewords available in ``version`` at level M."""
    return sum(count * size for count, size in _BLOCKS_M[version][1])


def _count_bits(version: int) -> int:
    """Character-count indicator width for byte mode."""
    return 8 if version <= 9 else 16


def pick_version(payload: bytes) -> int:
    """Smallest version that can hold ``payload`` in byte mode."""
    for version in range(1, _MAX_VERSION + 1):
        needed = 4 + _count_bits(version) + 8 * len(payload)
        if needed <= data_capacity(version) * 8:
            return version
    raise ValueError(f"payload too long for QR versions 1-{_MAX_VERSION}: "
                     f"{len(payload)} bytes")


# --------------------------------------------------------------------------
# GF(256) arithmetic + Reed-Solomon
# --------------------------------------------------------------------------
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256


def _init_gf() -> None:
    x = 1
    for i in range(255):
        _GF_EXP[i] = x
        _GF_LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _GF_EXP[i] = _GF_EXP[i - 255]


_init_gf()


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(nsym: int) -> List[int]:
    poly = [1]
    for i in range(nsym):
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, _GF_EXP[i])
        poly = nxt
    return poly


def _rs_ecc(data: Sequence[int], nsym: int) -> List[int]:
    gen = _rs_generator(nsym)
    remainder = [0] * nsym
    for byte in data:
        factor = byte ^ remainder[0]
        remainder = remainder[1:] + [0]
        if factor:
            for i in range(nsym):
                remainder[i] ^= _gf_mul(gen[i + 1], factor)
    return remainder


# --------------------------------------------------------------------------
# bit stream
# --------------------------------------------------------------------------
def _bit_buffer(data: bytes, version: int) -> List[int]:
    bits: List[int] = []

    def push(value: int, width: int) -> None:
        for i in range(width - 1, -1, -1):
            bits.append((value >> i) & 1)

    push(0b0100, 4)                     # byte mode
    push(len(data), _count_bits(version))
    for byte in data:
        push(byte, 8)

    capacity = data_capacity(version) * 8
    push(0, min(4, capacity - len(bits)))   # terminator
    while len(bits) % 8:
        bits.append(0)
    pads = (0xEC, 0x11)
    i = 0
    while len(bits) < capacity:
        push(pads[i % 2], 8)
        i += 1
    return bits


def _codewords(data: bytes, version: int) -> List[int]:
    bits = _bit_buffer(data, version)
    words = [int("".join(str(b) for b in bits[i:i + 8]), 2)
             for i in range(0, len(bits), 8)]
    ec_len, groups = _BLOCKS_M[version]
    blocks: List[List[int]] = []
    pos = 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(words[pos:pos + size])
            pos += size
    ecs = [_rs_ecc(block, ec_len) for block in blocks]

    out: List[int] = []
    for i in range(max(len(b) for b in blocks)):
        for block in blocks:
            if i < len(block):
                out.append(block[i])
    for i in range(ec_len):
        for ec in ecs:
            out.append(ec[i])
    if len(out) != _TOTAL_CODEWORDS[version]:
        raise AssertionError(f"codeword count {len(out)} != "
                             f"{_TOTAL_CODEWORDS[version]}")
    return out


# --------------------------------------------------------------------------
# matrix construction
# --------------------------------------------------------------------------
def _empty(size: int) -> List[List[int]]:
    return [[-1] * size for _ in range(size)]    # -1 = not set yet


def _place_finder(m: List[List[int]], row: int, col: int) -> None:
    size = len(m)
    for r in range(-1, 8):
        for c in range(-1, 8):
            rr, cc = row + r, col + c
            if not (0 <= rr < size and 0 <= cc < size):
                continue
            dark = (0 <= r <= 6 and c in (0, 6)) or \
                   (0 <= c <= 6 and r in (0, 6)) or \
                   (2 <= r <= 4 and 2 <= c <= 4)
            m[rr][cc] = 1 if dark else 0


def _place_alignment(m: List[List[int]], version: int) -> None:
    centres = _ALIGN[version]
    size = len(m)
    for r in centres:
        for c in centres:
            # skip the three finder corners
            if (r, c) in ((6, 6), (6, size - 7), (size - 7, 6)):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    m[r + dr][c + dc] = 1 if dark else 0


def _place_timing(m: List[List[int]]) -> None:
    size = len(m)
    for i in range(size):
        if m[6][i] == -1:
            m[6][i] = 1 if i % 2 == 0 else 0
        if m[i][6] == -1:
            m[i][6] = 1 if i % 2 == 0 else 0


def _place_dark_module(m: List[List[int]]) -> None:
    m[len(m) - 8][8] = 1


def _bch(value: int, poly: int, poly_bits: int) -> int:
    """Remainder of ``value`` shifted left by ``poly_bits - 1`` / ``poly``."""
    rem = value << (poly_bits - 1)
    while rem.bit_length() >= poly_bits:
        rem ^= poly << (rem.bit_length() - poly_bits)
    return rem


def _format_bits(mask: int) -> int:
    data = (_ECC_M_BITS << 3) | mask
    rem = _bch(data, 0b10100110111, 11)
    return ((data << 10) | rem) ^ 0b101010000010010


def _version_bits(version: int) -> int:
    rem = _bch(version, 0b1111100100101, 13)
    return (version << 12) | rem


def _place_format(m: List[List[int]], mask: int) -> None:
    size = len(m)
    bits = _format_bits(mask)
    for i in range(15):
        bit = (bits >> i) & 1
        # vertical strip next to the top-left finder
        if i < 6:
            m[i][8] = bit
        elif i < 8:
            m[i + 1][8] = bit
        else:
            m[size - 15 + i][8] = bit
        # horizontal strip
        if i < 8:
            m[8][size - 1 - i] = bit
        elif i < 9:
            m[8][15 - i] = bit
        else:
            m[8][15 - i - 1] = bit
    m[size - 8][8] = 1        # dark module


def _place_version(m: List[List[int]], version: int) -> None:
    if version < 7:
        return
    size = len(m)
    bits = _version_bits(version)
    for i in range(18):
        bit = (bits >> i) & 1
        r, c = i // 3, size - 11 + i % 3
        m[r][c] = bit
        m[c][r] = bit


def _reserve(m: List[List[int]], version: int) -> None:
    """Mark the function/format areas that data must not touch."""
    size = len(m)
    for i in range(9):              # top-left: 9 x 9
        for j in range(9):
            if m[i][j] == -1:
                m[i][j] = 0
    for i in range(9):              # top-right: 9 x 8
        for j in range(8):
            if m[i][size - 1 - j] == -1:
                m[i][size - 1 - j] = 0
    for i in range(8):              # bottom-left: 8 x 9
        for j in range(9):
            if m[size - 1 - i][j] == -1:
                m[size - 1 - i][j] = 0
    if version >= 7:
        for i in range(6):
            for j in range(3):
                if m[i][size - 11 + j] == -1:
                    m[i][size - 11 + j] = 0
                if m[size - 11 + j][i] == -1:
                    m[size - 11 + j][i] = 0


_MASKS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
)


def _place_data(m: List[List[int]], bits: List[int], version: int,
                mask: int) -> None:
    size = len(m)
    fn = _MASKS[mask]
    idx = 0
    up = True
    col = size - 1
    while col > 0:
        if col == 6:                      # skip the vertical timing column
            col -= 1
            continue
        rows = range(size - 1, -1, -1) if up else range(size)
        for row in rows:
            for c in (col, col - 1):
                if m[row][c] != -1:
                    continue
                bit = bits[idx] if idx < len(bits) else 0
                idx += 1
                if fn(row, c):
                    bit ^= 1
                m[row][c] = bit
        up = not up
        col -= 2


def _penalty(m: List[List[int]]) -> int:
    size = len(m)
    score = 0
    lines = [row for row in m]
    lines += [[m[r][c] for r in range(size)] for c in range(size)]
    for line in lines:
        run = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
        text = "".join("1" if v else "0" for v in line)
        for pattern in ("10111010000", "00001011101"):
            start = text.find(pattern)
            while start != -1:
                score += 40
                start = text.find(pattern, start + 1)
    for r in range(size - 1):
        for c in range(size - 1):
            v = m[r][c]
            if v == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1]:
                score += 3
    dark = sum(sum(row) for row in m)
    total = size * size
    ratio = dark * 100 // total
    score += 10 * (abs(ratio - 50) // 5)
    return score


def _build(payload: bytes, version: int, mask: int) -> List[List[int]]:
    size = version * 4 + 17
    m = _empty(size)
    _place_finder(m, 0, 0)
    _place_finder(m, 0, size - 7)
    _place_finder(m, size - 7, 0)
    _place_alignment(m, version)
    _place_timing(m)
    _place_dark_module(m)
    _place_version(m, version)
    _reserve(m, version)
    _place_format(m, mask)
    bits = [int(b) for b in
            "".join(f"{w:08b}" for w in _codewords(payload, version))]
    bits += [0] * _REMAINDER_BITS[version]
    _place_data(m, bits, version, mask)
    return m


def matrix(text: str) -> List[List[int]]:
    """Return the QR module matrix (1 = dark) for ``text``."""
    payload = text.encode("utf-8")
    version = pick_version(payload)
    best: List[List[int]] = []
    best_score = None
    for mask in range(8):
        candidate = _build(payload, version, mask)
        score = _penalty(candidate)
        if best_score is None or score < best_score:
            best, best_score = candidate, score
    return best


def to_svg(text: str, module: int = 5, quiet: int = _QUIET) -> str:
    """Render ``text`` as a standalone SVG with a white background.

    Coordinates are in module units and scaled by ``module`` for display,
    so the code stays crisp at any zoom level.
    """
    m = matrix(text)
    size = len(m)
    units = size + quiet * 2
    px = units * module
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{px}" '
        f'height="{px}" viewBox="0 0 {units} {units}" '
        'shape-rendering="crispEdges">',
        f'<rect width="{units}" height="{units}" fill="#ffffff"/>',
        '<path fill="#000000" d="',
    ]
    for r, row in enumerate(m):
        run_start = None
        for c, value in enumerate(row):
            if value and run_start is None:
                run_start = c
            elif not value and run_start is not None:
                parts.append(f"M{quiet + run_start} {quiet + r}"
                             f"h{c - run_start}v1h-{c - run_start}z")
                run_start = None
        if run_start is not None:
            parts.append(f"M{quiet + run_start} {quiet + r}"
                         f"h{size - run_start}v1h-{size - run_start}z")
    parts.append('"/>')
    parts.append('</svg>')
    return "".join(parts)
