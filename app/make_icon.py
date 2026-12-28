# -*- coding: utf-8 -*-
"""Рисует app/helpers/icon.ico - логотип из шапки окна (index.html).

Запуск: python app/make_icon.py. Только stdlib: PNG собираем руками через zlib.
Готовый .ico лежит в репозитории, скрипт нужен, чтобы иконку можно было
перерисовать, а не хранить непонятный бинарник.
"""
import os
import struct
import zlib

ARROW_A = [(6, 11), (18, 11), (15, 8), (17, 6), (23, 12), (17, 18), (15, 16),
           (18, 13), (6, 13)]
ARROW_B = [(26, 21), (14, 21), (17, 24), (15, 26), (9, 20), (15, 14), (17, 16),
           (14, 19), (26, 19)]
BLUE, WHITE, LIGHT = (0x2c, 0x5f, 0xd8), (255, 255, 255), (0xa8, 0xc4, 0xff)


def inside(poly, x, y):
    c = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            c = not c
        j = i
    return c


def in_round(x, y, r=7.0, size=32.0):
    cx = min(max(x, r), size - r)
    cy = min(max(y, r), size - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def render(n, ss=4):
    rows = []
    for py in range(n):
        row = bytearray()
        for px in range(n):
            acc = [0, 0, 0, 0]
            for sy in range(ss):
                for sx in range(ss):
                    x = (px + (sx + .5) / ss) * 32.0 / n
                    y = (py + (sy + .5) / ss) * 32.0 / n
                    if not in_round(x, y):
                        continue
                    col = LIGHT if inside(ARROW_B, x, y) else (
                        WHITE if inside(ARROW_A, x, y) else BLUE)
                    acc[0] += col[0]; acc[1] += col[1]; acc[2] += col[2]; acc[3] += 1
            cnt = ss * ss
            if acc[3]:
                row += bytes((acc[0] // acc[3], acc[1] // acc[3], acc[2] // acc[3],
                              255 * acc[3] // cnt))
            else:
                row += b"\0\0\0\0"
        rows.append(b"\0" + bytes(row))
    raw = b"".join(rows)

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    sizes = [16, 24, 32, 48, 64, 128, 256]
    pngs = [render(n) for n in sizes]
    head = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    for n, p in zip(sizes, pngs):
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32,
                               len(p), offset)
        offset += len(p)
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "helpers", "icon.ico")
    with open(out, "wb") as f:
        f.write(head + entries + b"".join(pngs))
    print("готово:", out)


if __name__ == "__main__":
    main()
