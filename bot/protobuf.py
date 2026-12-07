"""Минимальный protobuf и кадры gRPC-web — для API triplink без сгенерированных классов."""

import struct
from collections import defaultdict

# Поле сообщения: номер → значения в порядке появления (int, bytes или double как bytes по 8).
Fields = dict[int, list[int | bytes]]

VARINT = 0
FIXED64 = 1
LEN = 2
FIXED32 = 5
TRAILER_FLAG = 0x80


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def encode(fields: list[tuple[int, int | str | bytes]]) -> bytes:
    """Сообщение из пар (номер поля, значение): int — varint, str/bytes — length-delimited."""
    out = bytearray()
    for number, value in fields:
        if isinstance(value, int):
            out += _varint(number << 3 | VARINT) + _varint(value)
        else:
            data = value.encode() if isinstance(value, str) else value
            out += _varint(number << 3 | LEN) + _varint(len(data)) + data
    return bytes(out)


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return result, pos


def decode(data: bytes) -> Fields:
    """Поля сообщения верхнего уровня; вложенные сообщения остаются bytes — декодировать по схеме."""
    fields: Fields = defaultdict(list)
    pos = 0
    while pos < len(data):
        key, pos = _read_varint(data, pos)
        number, wire = key >> 3, key & 7
        if wire == VARINT:
            value, pos = _read_varint(data, pos)
            fields[number].append(value)
        elif wire == LEN:
            size, pos = _read_varint(data, pos)
            fields[number].append(data[pos:pos + size])
            pos += size
        elif wire == FIXED64:
            fields[number].append(data[pos:pos + 8])
            pos += 8
        elif wire == FIXED32:
            fields[number].append(data[pos:pos + 4])
            pos += 4
        else:
            raise ValueError(f"неизвестный wire type {wire}")
    return fields


def text(fields: Fields, number: int) -> str:
    """Строковое поле или пустая строка."""
    value = fields.get(number)
    return value[0].decode() if value and isinstance(value[0], bytes) else ""


def number(fields: Fields, number_: int) -> int:
    """Целое (varint) поле или 0."""
    value = fields.get(number_)
    return value[0] if value and isinstance(value[0], int) else 0


def double(fields: Fields, number_: int) -> float:
    """Поле double (fixed64) или 0."""
    value = fields.get(number_)
    if value and isinstance(value[0], bytes) and len(value[0]) == 8:
        return struct.unpack("<d", value[0])[0]
    return 0.0


def message(fields: Fields, number_: int) -> Fields:
    """Вложенное сообщение или пустое."""
    value = fields.get(number_)
    return decode(value[0]) if value and isinstance(value[0], bytes) else defaultdict(list)


def messages(fields: Fields, number_: int) -> list[Fields]:
    """Повторяющееся вложенное сообщение."""
    return [decode(v) for v in fields.get(number_, []) if isinstance(v, bytes)]


def grpc_web_frame(payload: bytes) -> bytes:
    """Кадр запроса gRPC-web: флаг 0, длина big-endian, сообщение."""
    return b"\x00" + struct.pack(">I", len(payload)) + payload


def parse_grpc_web(body: bytes) -> tuple[bytes, dict[str, str]]:
    """Сообщение ответа и трейлеры (grpc-status, grpc-message) из тела gRPC-web."""
    payload = b""
    trailers: dict[str, str] = {}
    pos = 0
    while pos + 5 <= len(body):
        flag = body[pos]
        size = struct.unpack(">I", body[pos + 1:pos + 5])[0]
        chunk = body[pos + 5:pos + 5 + size]
        pos += 5 + size
        if flag & TRAILER_FLAG:
            for line in chunk.decode(errors="replace").split("\r\n"):
                name, _, value = line.partition(":")
                if name:
                    trailers[name.strip().lower()] = value.strip()
        else:
            payload = chunk
    return payload, trailers
