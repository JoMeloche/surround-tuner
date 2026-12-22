"""A small QR code encoder (ISO/IEC 18004), enough for a pairing link.

Byte mode, error correction level M, versions 1 to 10 (up to 213 bytes).
"""

from __future__ import annotations

# Per version, for level M: (error correction bytes per block, block sizes).
_BLOCKS: dict[int, tuple[int, tuple[int, ...]]] = {
    1: (10, (16,)),
    2: (16, (28,)),
    3: (26, (44,)),
    4: (18, (32, 32)),
    5: (24, (43, 43)),
    6: (16, (27, 27, 27, 27)),
    7: (18, (31, 31, 31, 31)),
    8: (22, (38, 38, 39, 39)),
    9: (22, (36, 36, 36, 37, 37)),
    10: (26, (43, 43, 43, 43, 44)),
}
_ALIGNMENT = {1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34),
              7: (6, 22, 38), 8: (6, 24, 42), 9: (6, 26, 46), 10: (6, 28, 50)}
_LEVEL_M = 0b00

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


# ---- Reed-Solomon over GF(256) --------------------------------------------------

def _gf_mul(a: int, b: int) -> int:
    out = 0
    while b:
        if b & 1:
            out ^= a
        a <<= 1
        if a & 0x100:
            a ^= 0x11D
        b >>= 1
    return out


def _generator(degree: int) -> list[int]:
    poly = [1]
    root = 1
    for _ in range(degree):
        out = poly + [0]
        for i, coeff in enumerate(poly):
            out[i + 1] ^= _gf_mul(coeff, root)
        poly = out
        root = _gf_mul(root, 2)
    return poly


def _ecc(data: bytes, count: int) -> bytes:
    gen = _generator(count)[1:]
    rem = [0] * count
    for byte in data:
        factor = byte ^ rem.pop(0)
        rem.append(0)
        for i, coeff in enumerate(gen):
            rem[i] ^= _gf_mul(coeff, factor)
    return bytes(rem)


# ---- encoding ---------------------------------------------------------------------

def _codewords(data: bytes) -> tuple[int, bytes]:
    for version in _BLOCKS:
        ecc_len, blocks = _BLOCKS[version]
        capacity = sum(blocks)
        count_bits = 8 if version < 10 else 16
        if 4 + count_bits + 8 * len(data) <= 8 * capacity:
            break
    else:
        raise ValueError("Too much data for a QR code")

    bits = "0100" + format(len(data), f"0{count_bits}b") + "".join(format(b, "08b") for b in data)
    bits += "0" * min(4, 8 * capacity - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = bytearray(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
    for i in range(capacity - len(words)):
        words.append((0xEC, 0x11)[i % 2])

    parts, pos = [], 0
    for size in blocks:
        parts.append(bytes(words[pos:pos + size]))
        pos += size
    eccs = [_ecc(part, ecc_len) for part in parts]
    out = bytearray()
    for i in range(max(blocks)):
        out += bytes(part[i] for part in parts if i < len(part))
    for i in range(ecc_len):
        out += bytes(ecc[i] for ecc in eccs)
    return version, bytes(out)


def _bch(value: int, poly: int, bits: int) -> int:
    rem = value << bits
    while rem.bit_length() > bits:
        rem ^= poly << (rem.bit_length() - bits - 1)
    return value << bits | rem


def _function_patterns(version: int) -> tuple[list[list[bool]], list[list[bool]]]:
    """The fixed patterns, and which modules are reserved for them."""
    size = 17 + 4 * version
    dark = [[False] * size for _ in range(size)]
    used = [[False] * size for _ in range(size)]

    def put(r: int, c: int, value: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            dark[r][c] = value
            used[r][c] = True

    for i in range(size):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for r0, c0 in ((3, 3), (3, size - 4), (size - 4, 3)):
        for dr in range(-4, 5):
            for dc in range(-4, 5):
                put(r0 + dr, c0 + dc, max(abs(dr), abs(dc)) not in (2, 4))
    centres = _ALIGNMENT[version]
    for r0 in centres:
        for c0 in centres:
            if (r0, c0) in ((6, 6), (6, centres[-1]), (centres[-1], 6)):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    put(r0 + dr, c0 + dc, max(abs(dr), abs(dc)) != 1)
    # Reserve the format areas; the values are drawn per mask.
    for i in range(9):
        for r, c in ((8, i), (i, 8)):
            if not used[r][c]:
                put(r, c, False)
    for i in range(8):
        put(8, size - 1 - i, False)
        put(size - 1 - i, 8, False)
    if version >= 7:
        info = _bch(version, 0x1F25, 12)
        for i in range(18):
            bit = bool(info >> i & 1)
            put(i // 3, size - 11 + i % 3, bit)
            put(size - 11 + i % 3, i // 3, bit)
    return dark, used


def _draw_format(grid: list[list[bool]], mask: int) -> None:
    size = len(grid)
    info = _bch(_LEVEL_M << 3 | mask, 0x537, 10) ^ 0x5412
    bit = [bool(info >> i & 1) for i in range(15)]
    for i in range(6):
        grid[i][8] = bit[i]
    grid[7][8], grid[8][8], grid[8][7] = bit[6], bit[7], bit[8]
    for i in range(9, 15):
        grid[8][14 - i] = bit[i]
    for i in range(8):
        grid[8][size - 1 - i] = bit[i]
    for i in range(8, 15):
        grid[size - 15 + i][8] = bit[i]
    grid[size - 8][8] = True


def _penalty(grid: list[list[bool]]) -> int:
    size = len(grid)
    score = 0
    lines = ["".join("1" if v else "0" for v in row) for row in grid]
    lines += ["".join("1" if grid[r][c] else "0" for r in range(size)) for c in range(size)]
    for line in lines:
        run = 1
        for a, b in zip(line, line[1:] + "x"):
            if a == b:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        for pattern in ("10111010000", "00001011101"):
            score += 40 * sum(line.startswith(pattern, i) for i in range(size - 10))
    for r in range(size - 1):
        for c in range(size - 1):
            if grid[r][c] == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    dark = sum(map(sum, grid))
    score += 10 * int(abs(dark * 20 - size * size * 10) / (size * size))
    return score


def encode(text: str) -> list[list[bool]]:
    """The QR code for ``text`` as rows of modules, ``True`` for dark. Leave a
    light border of 4 modules around it when drawing."""
    version, words = _codewords(text.encode())
    base, used = _function_patterns(version)
    size = len(base)
    bits = [bool(word >> (7 - i) & 1) for word in words for i in range(8)]

    cells = []
    col, upward = size - 1, True
    while col > 0:
        if col == 6:
            col -= 1
        for r in (range(size - 1, -1, -1) if upward else range(size)):
            for c in (col, col - 1):
                if not used[r][c]:
                    cells.append((r, c))
        col, upward = col - 2, not upward

    best: tuple[int, list[list[bool]]] | None = None
    for mask, test in enumerate(_MASKS):
        grid = [row[:] for row in base]
        for i, (r, c) in enumerate(cells):
            grid[r][c] = (bits[i] if i < len(bits) else False) ^ test(r, c)
        _draw_format(grid, mask)
        score = _penalty(grid)
        if best is None or score < best[0]:
            best = (score, grid)
    return best[1]
