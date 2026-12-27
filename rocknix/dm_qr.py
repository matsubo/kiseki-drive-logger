# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""QR codes for a link shown on the screen: version 4 (33 modules a side), level L, bytes (ISO/IEC 18004).

One size is all the app needs: up to 78 bytes in a single block. The code words go in as they are, so there is no
interleaving and no version information to write.
"""

SIZE = 33
MAX_BYTES = 78
_DATA, _CHECK = 80, 20  # Code words of version 4-L.
_ALIGN = 26  # Centre of the one alignment pattern.
_MASKS = (lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0,
          lambda r, c: (r + c) % 3 == 0, lambda r, c: (r // 2 + c // 3) % 2 == 0,
          lambda r, c: r * c % 2 + r * c % 3 == 0, lambda r, c: (r * c % 2 + r * c % 3) % 2 == 0,
          lambda r, c: ((r + c) % 2 + r * c % 3) % 2 == 0)


def _times(a, b):
    """The product in GF(256) modulo x^8 + x^4 + x^3 + x^2 + 1."""
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = a << 1 ^ (0x11d if a & 0x80 else 0)
        b >>= 1
    return result


def _check_words(data):
    """The Reed-Solomon remainder."""
    generator, root = [1], 1
    for _ in range(_CHECK):
        generator = [a ^ _times(b, root) for a, b in zip(generator + [0], [0] + generator)]
        root = _times(root, 2)
    rest = list(data) + [0] * _CHECK
    for i in range(len(data)):
        factor = rest[i]
        for j, g in enumerate(generator):
            rest[i + j] ^= _times(g, factor)
    return rest[-_CHECK:]


def _words(text):
    raw = text.encode()
    if len(raw) > MAX_BYTES:
        raise ValueError('too long')
    bits = f'0100{len(raw):08b}' + ''.join(f'{b:08b}' for b in raw)
    bits += '0' * min(4, _DATA * 8 - len(bits))
    bits += '0' * (-len(bits) % 8)
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data += [(0xec, 0x11)[i % 2] for i in range(_DATA - len(data))]
    return data + _check_words(data)


def _fixed():
    """{(row, column): dark} of everything but the data and the format."""
    cells = {}
    for top, left in ((0, 0), (0, SIZE - 7), (SIZE - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= top + r < SIZE and 0 <= left + c < SIZE:
                    ring = max(abs(r - 3), abs(c - 3))
                    cells[top + r, left + c] = ring in (0, 1, 3)
    for i in range(8, SIZE - 8):
        cells[6, i] = cells[i, 6] = i % 2 == 0
    for r in range(-2, 3):
        for c in range(-2, 3):
            cells[_ALIGN + r, _ALIGN + c] = max(abs(r), abs(c)) != 1
    cells[SIZE - 8, 8] = True
    return cells


def _format(mask):
    """{(row, column): dark} of the two copies of level L and the mask."""
    value = rest = 0b01 << 3 | mask
    for _ in range(10):
        rest = rest << 1 ^ (0x537 if rest >> 9 else 0)
    bits = (value << 10 | rest) ^ 0x5412
    cells = {}
    for i in range(15):
        dark = bool(bits >> i & 1)
        cells[(i if i < 6 else i + 1 if i < 8 else SIZE - 15 + i), 8] = dark
        cells[8, (SIZE - 1 - i if i < 8 else 7 if i == 8 else 14 - i)] = dark
    return cells


def _penalty(rows):
    """How hard the pattern is to read (7.8.3.1): the mask with the least is used."""
    score = 0
    for lines in (rows, list(zip(*rows))):
        for line in lines:
            text = ''.join('1' if dark else '0' for dark in line)
            run = 1
            for a, b in zip(text, text[1:] + 'x'):
                if a == b:
                    run += 1
                else:
                    score += run - 2 if run >= 5 else 0
                    run = 1
            for i in range(SIZE - 10):
                score += 40 * (text[i:i + 11] in ('10111010000', '00001011101'))
    for r in range(SIZE - 1):
        for c in range(SIZE - 1):
            score += 3 * (rows[r][c] == rows[r][c + 1] == rows[r + 1][c] == rows[r + 1][c + 1])
    dark = sum(map(sum, rows)) * 100 / SIZE ** 2
    return score + 10 * int(abs(dark - 50) / 5)


def encode(text):
    """The modules of `text` as rows of booleans (True: dark), without the quiet zone of 4. ValueError if too long."""
    bits = ''.join(f'{word:08b}' for word in _words(text))
    fixed = _fixed()
    taken = fixed.keys() | _format(0).keys()
    free, up = [], True
    for right in (*range(SIZE - 1, 6, -2), 5, 3, 1):
        for r in (range(SIZE - 1, -1, -1) if up else range(SIZE)):
            free += [(r, c) for c in (right, right - 1) if (r, c) not in taken]
        up = not up
    # Seven cells are left over: light before the mask.
    data = dict(zip(free, (bit == '1' for bit in bits + '0' * 7), strict=True))
    best = None
    for number, mask in enumerate(_MASKS):
        cells = fixed | _format(number) | {(r, c): dark ^ mask(r, c) for (r, c), dark in data.items()}
        rows = [[cells[r, c] for c in range(SIZE)] for r in range(SIZE)]
        score = _penalty(rows)
        if best is None or score < best[0]:
            best = score, rows
    return best[1]
