"""Reference TMDS encoder and decoder (DVI 1.0, section 3.2), written from the
flowcharts in the spec with lists of bits rather than hardware-style vectors.
Symbols are 10-bit integers; bit 0 is the first bit on the wire.
"""

CTRL_SYMBOL = {0b00: 0b1101010100, 0b01: 0b0010101011, 0b10: 0b0101010100, 0b11: 0b1010101011}
CTRL_VALUE = {symbol: c for c, symbol in CTRL_SYMBOL.items()}


def encode(d, cnt):
    """Encode data byte d given the running disparity cnt. Returns (symbol, new cnt)."""
    bits = [(d >> i) & 1 for i in range(8)]
    ones = sum(bits)
    xnor = ones > 4 or (ones == 4 and bits[0] == 0)

    q_m = [bits[0]]
    for bit in bits[1:]:
        q_m.append(1 - (q_m[-1] ^ bit) if xnor else q_m[-1] ^ bit)
    q_m.append(0 if xnor else 1)

    n1 = sum(q_m[:8])
    n0 = 8 - n1
    inverted = [1 - bit for bit in q_m[:8]]
    if cnt == 0 or n1 == n0:
        out = (q_m[:8] if q_m[8] else inverted) + [q_m[8], 1 - q_m[8]]
        cnt += (n1 - n0) if q_m[8] else (n0 - n1)
    elif (cnt > 0 and n1 > n0) or (cnt < 0 and n0 > n1):
        out = inverted + [q_m[8], 1]
        cnt += 2 * q_m[8] + (n0 - n1)
    else:
        out = q_m[:8] + [q_m[8], 0]
        cnt += -2 * (1 - q_m[8]) + (n1 - n0)
    return sum(bit << i for i, bit in enumerate(out)), cnt


def decode(symbol):
    """Returns ("ctrl", c) for a control symbol, otherwise ("data", byte)."""
    if symbol in CTRL_VALUE:
        return ("ctrl", CTRL_VALUE[symbol])
    bits = [(symbol >> i) & 1 for i in range(10)]
    m = [1 - bit for bit in bits[:8]] if bits[9] else bits[:8]
    d = [m[0]]
    for i in range(1, 8):
        d.append(m[i] ^ m[i - 1] if bits[8] else 1 - (m[i] ^ m[i - 1]))
    return ("data", sum(bit << i for i, bit in enumerate(d)))


def disparity(symbol):
    """Ones minus zeros in a 10-bit symbol."""
    return 2 * bin(symbol).count("1") - 10
