"""Native BitKnit2 encoder helpers."""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from math import log2

from .decompress.bitknit import (
    BITKNIT2_BLOCK_OUTPUT_SIZE,
    BITKNIT2_MARKER,
    BitKnitDllAdaptiveModel,
    BitKnitRecentDistanceState,
    BitKnitSymbolRange,
    decode_bitknit_state7_stream,
    make_dll_long_distance_table_profile,
    make_dll_literal_table_profile,
    make_dll_short_distance_table_profile,
)


BITKNIT2_STORED_PREFIX = b"\xb1\x75\x00\x00"
BITKNIT2_STORED_BLOCK_MARKER = b"\x00\x00"
BITKNIT2_MAX_SIMPLE_DISTANCE = 65535
BITKNIT2_NEAR_EXHAUSTIVE_DISTANCE = 512
BITKNIT2_MAX_FAR_CANDIDATES = 64
BITKNIT2_RECENT_MATCH_BONUS = 2
BITKNIT2_LAZY_MATCH_GAIN = 1
BITKNIT2_LAZY_MATCH_LIMIT = 32
BITKNIT2_MAX_SIMPLE_MATCH_LENGTH = 8191
BITKNIT2_DP_MIN_INPUT_SIZE = 32768
BITKNIT2_DP_MAX_INPUT_SIZE = 49152
BITKNIT2_DP_MAX_MATCH_PROBE = 128


@dataclass(frozen=True)
class _RangeOp:
    symbol_range: BitKnitSymbolRange
    swap: bool = True


@dataclass(frozen=True)
class _BitsOp:
    count: int
    value: int
    stream: str = "extra"


_BitKnitOp = _RangeOp | _BitsOp


@dataclass(frozen=True)
class _RansSym:
    start: int
    freq: int
    swap: bool = True


@dataclass(frozen=True)
class _Token:
    kind: str
    length: int
    distance: int = 0


@dataclass
class _DpState:
    cost: float
    prev_offset: int
    token: _Token
    literal_models: list[BitKnitDllAdaptiveModel]
    long_distance_models: list[BitKnitDllAdaptiveModel]
    short_distance_model: BitKnitDllAdaptiveModel
    recent: BitKnitRecentDistanceState
    last_distance: int


def encode_bitknit2_stored(data: bytes) -> bytes:
    """Encode *data* as BitKnit2 stored/raw-copy blocks."""

    if not data:
        return b""
    output = bytearray(BITKNIT2_STORED_PREFIX)
    for offset in range(0, len(data), BITKNIT2_BLOCK_OUTPUT_SIZE):
        if offset:
            output.extend(BITKNIT2_STORED_BLOCK_MARKER)
        block = data[offset:offset + BITKNIT2_BLOCK_OUTPUT_SIZE]
        output.extend(block)
        if len(block) & 1:
            output.append(0)
    return bytes(output)


def encode_bitknit2_native_safe(data: bytes) -> bytes:
    """Encode BitKnit2 bytes accepted by Granny's native decompressor."""

    return encode_bitknit2_best_effort(data)


def encode_bitknit2_best_effort(data: bytes) -> bytes:
    """Encode *data* using native BitKnit2 pieces currently implemented."""

    if not data:
        return b""
    stored = encode_bitknit2_stored(data)
    candidates = [stored]
    lz_settings = [
        (True, True, True, 0, 0),
        (True, True, True, 8, 0),
        (True, False, True, 0, 20),
    ]
    if os.environ.get("GR2_BITKNIT2_EXHAUSTIVE") == "1":
        lz_settings.extend(
            [
                (False, True, True, 0, 0),
                (True, False, True, 0, 0),
                (False, False, True, 0, 0),
                (True, True, False, 0, 0),
                (False, True, False, 0, 0),
                (True, False, False, 0, 0),
                (False, False, False, 0, 0),
            ]
        )
    for far_matches, prefer_recent, lazy_match, short_recent_distance_min, far_min_length in lz_settings:
        try:
            encoded = _encode_bitknit2_simple_lz(
                data,
                far_matches=far_matches,
                prefer_recent=prefer_recent,
                min_match=3,
                lazy_match=lazy_match,
                short_recent_distance_min=short_recent_distance_min,
                far_min_length=far_min_length,
            )
            decoded = decode_bitknit_state7_stream(encoded, len(data)).output
        except Exception:
            continue
        if decoded == data:
            candidates.append(encoded)
    if len(data) <= BITKNIT2_BLOCK_OUTPUT_SIZE:
        try:
            encoded = encode_bitknit2_literals(data)
            decoded = decode_bitknit_state7_stream(encoded, len(data)).output
        except Exception:
            pass
        else:
            if decoded == data:
                candidates.append(encoded)
    if (
        os.environ.get("GR2_BITKNIT2_ENABLE_DP") == "1"
        and BITKNIT2_DP_MIN_INPUT_SIZE <= len(data) <= BITKNIT2_DP_MAX_INPUT_SIZE
    ):
        try:
            encoded = _encode_bitknit2_dp_lz(data)
            decoded = decode_bitknit_state7_stream(encoded, len(data)).output
        except Exception:
            pass
        else:
            if decoded == data:
                candidates.append(encoded)
    return min(candidates, key=len)


def encode_bitknit2_literals(data: bytes) -> bytes:
    """Encode *data* as one state-7 literal-only BitKnit2 block.

    This is a correctness milestone, not final compression.  Real BitKnit2
    export needs match tokens too; literal-only output is often larger than raw.
    """

    if not data:
        return b""
    if len(data) == 1:
        return encode_bitknit2_stored(data)
    if len(data) > BITKNIT2_BLOCK_OUTPUT_SIZE:
        raise ValueError("literal BitKnit2 encoder supports one block for now")

    literal_ranges = _literal_event_ranges(data)
    return _encode_state7_events(literal_ranges, data[0], len(data))


def encode_bitknit2_simple_lz(data: bytes) -> bytes:
    """Encode state-7 blocks with literals plus simple near LZ matches."""

    return _encode_bitknit2_simple_lz(
        data,
        far_matches=True,
        prefer_recent=True,
        min_match=3,
        lazy_match=True,
    )


def _encode_bitknit2_simple_lz_near(data: bytes) -> bytes:
    return _encode_bitknit2_simple_lz(
        data,
        far_matches=False,
        prefer_recent=True,
        min_match=3,
        lazy_match=True,
    )


def _encode_bitknit2_simple_lz_unbiased(data: bytes) -> bytes:
    return _encode_bitknit2_simple_lz(
        data,
        far_matches=True,
        prefer_recent=False,
        min_match=3,
        lazy_match=True,
    )


def _encode_bitknit2_simple_lz_near_unbiased(data: bytes) -> bytes:
    return _encode_bitknit2_simple_lz(
        data,
        far_matches=False,
        prefer_recent=False,
        min_match=3,
        lazy_match=True,
    )


def _encode_bitknit2_simple_lz(
    data: bytes,
    *,
    far_matches: bool,
    prefer_recent: bool,
    min_match: int,
    lazy_match: bool,
    short_recent_distance_min: int = 0,
    far_min_length: int = 0,
) -> bytes:
    """Encode state-7 blocks with literals plus simple LZ matches."""

    if not data:
        return b""
    if len(data) == 1:
        return encode_bitknit2_stored(data)

    literal_models = [BitKnitDllAdaptiveModel(make_dll_literal_table_profile()) for _ in range(4)]
    long_distance_models = [
        BitKnitDllAdaptiveModel(make_dll_long_distance_table_profile()) for _ in range(4)
    ]
    short_distance_model = BitKnitDllAdaptiveModel(make_dll_short_distance_table_profile())
    recent = BitKnitRecentDistanceState.initial()
    output = bytearray(data[:1])
    last_distance = 1
    offset = 1
    block_index = 0
    stream = bytearray(BITKNIT2_STORED_PREFIX[:2])

    while offset < len(data) or block_index == 0:
        block_end = min((block_index + 1) * BITKNIT2_BLOCK_OUTPUT_SIZE, len(data))
        event_ops, last_distance = _simple_lz_event_ops(
            data,
            output,
            offset,
            block_end,
            literal_models,
            long_distance_models,
            short_distance_model,
            recent,
            last_distance,
            far_matches,
            prefer_recent,
            min_match,
            lazy_match,
            short_recent_distance_min,
            far_min_length,
        )
        events: list[_RansSym] = []
        if block_index == 0:
            events.append(_RansSym(data[0], 0x8008))
        events.extend(_ops_to_rans_symbols(event_ops))
        stream.extend(_flush_rans_symbols(events))
        offset = block_end
        block_index += 1
    return bytes(stream)


def _encode_bitknit2_dp_lz(data: bytes) -> bytes:
    """Encode state-7 blocks using a clean shortest-path parser."""

    if not data:
        return b""
    if len(data) == 1:
        return encode_bitknit2_stored(data)

    output = bytearray(data[:1])
    last_distance = 1
    block_index = 0
    stream = bytearray(BITKNIT2_STORED_PREFIX[:2])
    literal_models = [BitKnitDllAdaptiveModel(make_dll_literal_table_profile()) for _ in range(4)]
    long_distance_models = [
        BitKnitDllAdaptiveModel(make_dll_long_distance_table_profile()) for _ in range(4)
    ]
    short_distance_model = BitKnitDllAdaptiveModel(make_dll_short_distance_table_profile())
    recent = BitKnitRecentDistanceState.initial()

    while len(output) < len(data) or block_index == 0:
        block_start = len(output)
        block_end = min((block_index + 1) * BITKNIT2_BLOCK_OUTPUT_SIZE, len(data))
        tokens = _dp_lz_tokens(
            data,
            block_start,
            block_end,
            literal_models,
            long_distance_models,
            short_distance_model,
            recent,
            last_distance,
        )
        event_ops, last_distance = _tokens_to_ops(
            data,
            output,
            tokens,
            literal_models,
            long_distance_models,
            short_distance_model,
            recent,
            last_distance,
        )
        events: list[_RansSym] = []
        if block_index == 0:
            events.append(_RansSym(data[0], 0x8008))
        events.extend(_ops_to_rans_symbols(event_ops))
        stream.extend(_flush_rans_symbols(events))
        block_index += 1
    return bytes(stream)


def _encode_state7_events(
    event_ranges: list[BitKnitSymbolRange],
    seed_literal: int,
    size: int,
) -> bytes:
    return _encode_state7_ops([_RangeOp(symbol_range) for symbol_range in event_ranges], seed_literal, size)


def _encode_state7_ops(
    event_ops: list[_BitKnitOp],
    seed_literal: int,
    size: int,
) -> bytes:
    if size <= 0:
        return b""
    events = [_RansSym(seed_literal, 0x8008)]
    events.extend(_ops_to_rans_symbols(event_ops))
    stream = bytearray(BITKNIT2_STORED_PREFIX[:2] + _flush_rans_symbols(events))
    return bytes(stream)


def _ops_to_rans_symbols(event_ops: list[_BitKnitOp]) -> list[_RansSym]:
    events: list[_RansSym] = []
    for op in event_ops:
        if isinstance(op, _BitsOp):
            events.extend(_encode_putbits_symbols(op.value, op.count, swap=op.stream != "extra"))
            continue
        width = op.symbol_range.high - op.symbol_range.low
        if width <= 0:
            raise ValueError("empty BitKnit symbol range")
        events.append(_RansSym(op.symbol_range.low, width, op.swap))
    return events


def _encode_putbits_symbols(value: int, count: int, *, swap: bool = True) -> list[_RansSym]:
    if count < 0:
        raise ValueError("extra bit count must be non-negative")
    if count == 0:
        return []
    mask = (1 << count) - 1
    value &= mask
    if count < 16:
        return [_RansSym(value, 0x8000 | count, swap)]
    return [
        _RansSym(value >> 16, 0x8000 | (count - 16), swap),
        _RansSym(value & 0xFFFF, 0xC000, swap),
    ]


def _flush_rans_symbols(events: list[_RansSym]) -> bytes:
    """Mirror Granny 2.11.8 `ransenc_attempt_flush`.

    `RansEncSym` is two little-endian u16s: start, freq.  The native encoder
    pushes symbols forward, then flushes backward into the same memory arena.
    """

    if not events:
        return b""
    symbol_end = len(events) * 4
    arena = bytearray(symbol_end + 64)
    for index, event in enumerate(events):
        struct.pack_into("<HH", arena, index * 4, event.start & 0xFFFF, event.freq & 0xFFFF)

    write_offset = symbol_end
    range_state = 0x10000
    extra_state = 0x10000
    cursor = len(events)
    while cursor:
        event = events[cursor - 1]
        cursor -= 1
        state_low = range_state & 0xFFFF
        if event.freq < 0x8000:
            active_state = range_state if event.swap else extra_state
            active_low = active_state & 0xFFFF
            if (event.freq << 17) <= active_state:
                write_offset -= 2
                active_state >>= 16
                struct.pack_into("<H", arena, write_offset, active_low)
            quotient, remainder = divmod(active_state, event.freq)
            previous_state = (event.start & 0xFFFF) + quotient * 0x8000 + remainder
            if event.swap:
                range_state, extra_state = extra_state, previous_state
            else:
                extra_state = previous_state
            continue

        if event.freq == 0xC000:
            write_offset -= 2
            struct.pack_into("<H", arena, write_offset, event.start & 0xFFFF)
            continue

        bit_count = event.freq & 0x7FFF
        if event.swap:
            if bit_count and (1 << ((0x20 - bit_count) & 0x1F)) <= range_state:
                write_offset -= 2
                range_state >>= 16
                struct.pack_into("<H", arena, write_offset, state_low)
            shifted = (range_state << (bit_count & 0x1F)) & 0xFFFFFFFF
            range_state, extra_state = extra_state, shifted | (event.start & 0xFFFF)
        else:
            if bit_count and (1 << ((0x20 - bit_count) & 0x1F)) <= range_state:
                write_offset -= 2
                range_state >>= 16
                struct.pack_into("<H", arena, write_offset, state_low)
            range_state = ((range_state << (bit_count & 0x1F)) | (event.start & 0xFFFF)) & 0xFFFFFFFF

    tail_offset = write_offset - 2
    high_bit = 31
    if range_state:
        while (range_state >> high_bit) == 0:
            high_bit -= 1
    struct.pack_into("<H", arena, tail_offset, range_state & 0xFFFF)

    extra_bits = high_bit - 16
    if extra_bits and (1 << ((0x20 - extra_bits) & 0x1F)) <= extra_state:
        tail_offset = write_offset - 4
        struct.pack_into("<H", arena, tail_offset, extra_state & 0xFFFF)
        extra_state >>= 16

    shifted_extra = (extra_state << (extra_bits & 0x1F)) & 0xFFFFFFFF
    final_word = (
        ((1 << (extra_bits & 0x1F)) - 1) & (range_state >> 16)
    ) | shifted_extra
    if final_word > 0x0FFFFFFF:
        tail_offset -= 2
        struct.pack_into("<H", arena, tail_offset, final_word & 0xFFFF)
        final_word = shifted_extra >> 16

    start_offset = tail_offset - 4
    initial_word = ((final_word << 4) | (extra_bits & 0xFFFFFFFF)) & 0xFFFFFFFF
    struct.pack_into("<H", arena, start_offset, (initial_word >> 16) & 0xFFFF)
    struct.pack_into("<H", arena, start_offset + 2, initial_word & 0xFFFF)
    return bytes(arena[start_offset:symbol_end])


def _literal_event_ranges(data: bytes) -> list[BitKnitSymbolRange]:
    models = [BitKnitDllAdaptiveModel(make_dll_literal_table_profile()) for _ in range(4)]
    ranges: list[BitKnitSymbolRange] = []
    for offset in range(1, len(data)):
        symbol = (data[offset] - data[offset - 1]) & 0xFF
        model = models[offset & 3]
        symbol_range = model.lookup(model.cumulative[symbol])
        if symbol_range.symbol != symbol:
            raise AssertionError("literal model lookup produced wrong symbol")
        ranges.append(symbol_range)
        model.update(symbol)
    return ranges


def _dp_lz_tokens(
    data: bytes,
    block_start: int,
    block_end: int,
    literal_models: list[BitKnitDllAdaptiveModel],
    long_distance_models: list[BitKnitDllAdaptiveModel],
    short_distance_model: BitKnitDllAdaptiveModel,
    recent: BitKnitRecentDistanceState,
    last_distance: int,
) -> list[_Token]:
    states: list[_DpState | None] = [None] * (block_end + 1)
    states[block_start] = _DpState(
        cost=0.0,
        prev_offset=block_start,
        token=_Token("start", 0),
        literal_models=_clone_models(literal_models),
        long_distance_models=_clone_models(long_distance_models),
        short_distance_model=_clone_model(short_distance_model),
        recent=_clone_recent(recent),
        last_distance=last_distance,
    )

    for offset in range(block_start, block_end):
        state = states[offset]
        if state is None:
            continue
        token = _Token("literal", 1)
        next_offset = offset + 1
        candidate_cost = _dp_token_cost(data, offset, state, token)
        if _is_better_cost(states, next_offset, candidate_cost):
            next_state = _advance_dp_state(data, offset, state, token)
            _keep_better_state(states, next_offset, next_state)
        for distance, length in _dp_match_candidates(data, offset, block_end, state.recent):
            token = _Token("match", length, distance)
            next_offset = offset + length
            candidate_cost = _dp_token_cost(data, offset, state, token)
            if _is_better_cost(states, next_offset, candidate_cost):
                next_state = _advance_dp_state(data, offset, state, token)
                _keep_better_state(states, next_offset, next_state)

    final_state = states[block_end]
    if final_state is None:
        raise ValueError("BitKnit2 DP parser failed to reach block end")
    tokens: list[_Token] = []
    offset = block_end
    while offset > block_start:
        state = states[offset]
        if state is None:
            raise ValueError("BitKnit2 DP parser chain missing state")
        tokens.append(state.token)
        offset = state.prev_offset
    tokens.reverse()
    return tokens


def _keep_better_state(states: list[_DpState | None], offset: int, candidate: _DpState) -> None:
    current = states[offset]
    if current is None or candidate.cost < current.cost:
        states[offset] = candidate


def _is_better_cost(states: list[_DpState | None], offset: int, cost: float) -> bool:
    current = states[offset]
    return current is None or cost < current.cost


def _dp_token_cost(data: bytes, offset: int, state: _DpState, token: _Token) -> float:
    if token.kind == "literal":
        base = data[offset - state.last_distance] if state.last_distance <= offset else 0
        symbol = (data[offset] - base) & 0xFF
        model = state.literal_models[offset & 3]
        symbol_range = model.lookup(model.cumulative[symbol])
        return state.cost + _range_cost(symbol_range)

    if token.kind == "match":
        context = offset & 3
        length_symbol, length_extra_bits, _ = _length_symbol(token.length)
        length_model = state.literal_models[context]
        length_range = length_model.lookup(length_model.cumulative[length_symbol])
        cost = state.cost + _range_cost(length_range) + length_extra_bits

        distance_model = state.long_distance_models[context]
        recent_symbol = _recent_symbol_for_distance(state.recent, token.distance)
        if recent_symbol is not None:
            distance_range = distance_model.lookup(distance_model.cumulative[recent_symbol])
            return cost + _range_cost(distance_range)

        distance_symbol, short_symbol, _ = _direct_distance_symbols(token.distance)
        distance_range = distance_model.lookup(distance_model.cumulative[distance_symbol])
        short_range = state.short_distance_model.lookup(
            state.short_distance_model.cumulative[short_symbol]
        )
        return cost + _range_cost(distance_range) + _range_cost(short_range) + short_symbol

    raise ValueError(f"unknown BitKnit2 DP token: {token.kind}")


def _advance_dp_state(data: bytes, offset: int, state: _DpState, token: _Token) -> _DpState:
    literal_models = _clone_models(state.literal_models)
    long_distance_models = _clone_models(state.long_distance_models)
    short_distance_model = _clone_model(state.short_distance_model)
    recent = _clone_recent(state.recent)
    last_distance = state.last_distance
    cost = state.cost

    if token.kind == "literal":
        for index in range(token.length):
            current_offset = offset + index
            base = data[current_offset - last_distance] if last_distance <= current_offset else 0
            symbol = (data[current_offset] - base) & 0xFF
            model = literal_models[current_offset & 3]
            symbol_range = model.lookup(model.cumulative[symbol])
            cost += _range_cost(symbol_range)
            model.update(symbol)
    elif token.kind == "match":
        context = offset & 3
        length_symbol, length_extra_bits, _ = _length_symbol(token.length)
        length_model = literal_models[context]
        length_range = length_model.lookup(length_model.cumulative[length_symbol])
        cost += _range_cost(length_range) + length_extra_bits
        length_model.update(length_symbol)

        distance_model = long_distance_models[context]
        recent_symbol = _recent_symbol_for_distance(recent, token.distance)
        if recent_symbol is not None:
            distance_range = distance_model.lookup(distance_model.cumulative[recent_symbol])
            cost += _range_cost(distance_range)
            distance_model.update(recent_symbol)
            recent.take_recent(recent_symbol)
        else:
            distance_symbol, short_symbol, _ = _direct_distance_symbols(token.distance)
            distance_range = distance_model.lookup(distance_model.cumulative[distance_symbol])
            cost += _range_cost(distance_range)
            distance_model.update(distance_symbol)
            short_range = short_distance_model.lookup(short_distance_model.cumulative[short_symbol])
            cost += _range_cost(short_range) + short_symbol
            short_distance_model.update(short_symbol)
            recent.insert_direct(token.distance)
        last_distance = token.distance
    else:
        raise ValueError(f"unknown BitKnit2 DP token: {token.kind}")

    return _DpState(
        cost=cost,
        prev_offset=offset,
        token=token,
        literal_models=literal_models,
        long_distance_models=long_distance_models,
        short_distance_model=short_distance_model,
        recent=recent,
        last_distance=last_distance,
    )


def _tokens_to_ops(
    data: bytes,
    output: bytearray,
    tokens: list[_Token],
    literal_models: list[BitKnitDllAdaptiveModel],
    long_distance_models: list[BitKnitDllAdaptiveModel],
    short_distance_model: BitKnitDllAdaptiveModel,
    recent: BitKnitRecentDistanceState,
    last_distance: int,
) -> tuple[list[_BitKnitOp], int]:
    ops: list[_BitKnitOp] = []
    for token in tokens:
        offset = len(output)
        if token.kind == "literal":
            for _ in range(token.length):
                base = output[-last_distance] if last_distance <= len(output) else 0
                symbol = (data[len(output)] - base) & 0xFF
                model = literal_models[len(output) & 3]
                symbol_range = model.lookup(model.cumulative[symbol])
                ops.append(_RangeOp(symbol_range))
                model.update(symbol)
                output.append(data[len(output)])
            continue

        if token.kind != "match":
            raise ValueError(f"unknown BitKnit2 token: {token.kind}")
        length_symbol, length_extra_bits, length_extra_value = _length_symbol(token.length)
        context = offset & 3
        length_model = literal_models[context]
        length_range = length_model.lookup(length_model.cumulative[length_symbol])
        ops.append(_RangeOp(length_range))
        length_model.update(length_symbol)
        if length_extra_bits:
            ops.append(_BitsOp(length_extra_bits, length_extra_value, stream="swapped"))

        distance_model = long_distance_models[context]
        recent_symbol = _recent_symbol_for_distance(recent, token.distance)
        if recent_symbol is not None:
            distance_range = distance_model.lookup(distance_model.cumulative[recent_symbol])
            ops.append(_RangeOp(distance_range))
            distance_model.update(recent_symbol)
            recent.take_recent(recent_symbol)
        else:
            distance_symbol, short_symbol, extra_value = _direct_distance_symbols(token.distance)
            distance_range = distance_model.lookup(distance_model.cumulative[distance_symbol])
            ops.append(_RangeOp(distance_range))
            distance_model.update(distance_symbol)
            short_range = short_distance_model.lookup(short_distance_model.cumulative[short_symbol])
            ops.append(_RangeOp(short_range, swap=False))
            short_distance_model.update(short_symbol)
            if short_symbol:
                ops.append(_BitsOp(short_symbol, extra_value))
            recent.insert_direct(token.distance)
        output.extend(data[offset:offset + token.length])
        last_distance = token.distance
    return ops, last_distance


def _dp_match_candidates(
    data: bytes,
    offset: int,
    block_end: int,
    recent: BitKnitRecentDistanceState,
) -> list[tuple[int, int]]:
    candidates: dict[int, int] = {}
    for distance in range(1, min(32, offset) + 1):
        length = _match_length_at(data, offset, block_end, distance)
        length = _adjust_tail_match_length(offset, block_end, distance, length)
        if length >= 3:
            candidates[distance] = length

    for distance in recent.distances:
        if distance <= 0 or distance > offset:
            continue
        length = _match_length_at(data, offset, block_end, distance)
        length = _adjust_tail_match_length(offset, block_end, distance, length)
        if length >= 2:
            candidates[distance] = max(length, candidates.get(distance, 0))

    if offset + 4 <= block_end:
        key = data[offset:offset + 4]
        search_start = max(0, offset - BITKNIT2_MAX_SIMPLE_DISTANCE)
        search_end = offset
        hash_candidates = 0
        while hash_candidates < BITKNIT2_MAX_FAR_CANDIDATES:
            pos = data.rfind(key, search_start, search_end)
            if pos < search_start:
                break
            distance = offset - pos
            length = _match_length_at(data, offset, block_end, distance)
            length = _adjust_tail_match_length(offset, block_end, distance, length)
            if length >= 3:
                candidates[distance] = max(length, candidates.get(distance, 0))
            search_end = pos
            hash_candidates += 1

    ranked = sorted(candidates.items(), key=lambda item: (item[1], -item[0]), reverse=True)
    return ranked[:12]


def _match_length_at(data: bytes, offset: int, block_end: int, distance: int) -> int:
    length = 0
    while (
        length < BITKNIT2_DP_MAX_MATCH_PROBE
        and offset + length < block_end
        and data[offset - distance + (length % distance)] == data[offset + length]
    ):
        length += 1
    return length


def _range_cost(symbol_range: BitKnitSymbolRange) -> float:
    return log2(symbol_range.total / (symbol_range.high - symbol_range.low))


def _clone_model(model: BitKnitDllAdaptiveModel) -> BitKnitDllAdaptiveModel:
    clone = object.__new__(BitKnitDllAdaptiveModel)
    clone.cumulative = model.cumulative.copy()
    clone.weights = model.weights.copy()
    clone.update_weight = model.update_weight
    clone.rebuild_interval = model.rebuild_interval
    clone.countdown = model.countdown
    return clone


def _clone_models(models: list[BitKnitDllAdaptiveModel]) -> list[BitKnitDllAdaptiveModel]:
    return [_clone_model(model) for model in models]


def _clone_recent(recent: BitKnitRecentDistanceState) -> BitKnitRecentDistanceState:
    return BitKnitRecentDistanceState(recent.distances.copy(), recent.selector)


def _simple_lz_event_ops(
    data: bytes,
    output: bytearray,
    offset: int,
    block_end: int,
    literal_models: list[BitKnitDllAdaptiveModel],
    long_distance_models: list[BitKnitDllAdaptiveModel],
    short_distance_model: BitKnitDllAdaptiveModel,
    recent: BitKnitRecentDistanceState,
    last_distance: int,
    far_matches: bool,
    prefer_recent: bool,
    min_match: int,
    lazy_match: bool,
    short_recent_distance_min: int,
    far_min_length: int,
) -> tuple[list[_BitKnitOp], int]:
    ops: list[_BitKnitOp] = []
    force_literals = 0
    while offset < block_end:
        if force_literals:
            base = output[-last_distance] if last_distance <= len(output) else 0
            symbol = (data[offset] - base) & 0xFF
            model = literal_models[len(output) & 3]
            symbol_range = model.lookup(model.cumulative[symbol])
            ops.append(_RangeOp(symbol_range))
            model.update(symbol)
            output.append(data[offset])
            offset += 1
            force_literals -= 1
            continue
        match_distance, match_length = _find_near_match(
            data,
            output,
            offset,
            block_end,
            recent,
            far_matches=far_matches,
            prefer_recent=prefer_recent,
            min_match=min_match,
            far_min_length=far_min_length,
        )
        if (
            lazy_match
            and match_length >= min_match
            and match_length <= BITKNIT2_LAZY_MATCH_LIMIT
            and offset + 1 < block_end
            and _lazy_next_match_is_better(
                data,
                output,
                offset,
                block_end,
                recent,
                match_length,
                far_matches,
                prefer_recent,
                min_match,
                far_min_length,
            )
        ):
            match_distance = 0
            match_length = 0
        if match_length < min_match and prefer_recent and short_recent_distance_min:
            recent_distance, recent_length = _best_recent_match(
                data,
                output,
                offset,
                block_end,
                recent,
            )
            if recent_distance >= short_recent_distance_min and recent_length >= 2:
                match_distance = recent_distance
                match_length = 2
        if match_length >= min_match or match_length == 2:
            length_symbol, length_extra_bits, length_extra_value = _length_symbol(match_length)
            context = len(output) & 3
            length_model = literal_models[context]
            length_range = length_model.lookup(length_model.cumulative[length_symbol])
            ops.append(_RangeOp(length_range))
            length_model.update(length_symbol)
            if length_extra_bits:
                ops.append(_BitsOp(length_extra_bits, length_extra_value, stream="swapped"))
            distance_model = long_distance_models[context]
            recent_symbol = _recent_symbol_for_distance(recent, match_distance)
            if recent_symbol is not None:
                distance_symbol = recent_symbol
                distance_range = distance_model.lookup(distance_model.cumulative[distance_symbol])
                ops.append(_RangeOp(distance_range))
                distance_model.update(distance_symbol)
                recent.take_recent(distance_symbol)
                force_literals = 0
            else:
                distance_symbol, short_symbol, extra_value = _direct_distance_symbols(match_distance)
                distance_range = distance_model.lookup(distance_model.cumulative[distance_symbol])
                ops.append(_RangeOp(distance_range))
                distance_model.update(distance_symbol)
                short_range = short_distance_model.lookup(short_distance_model.cumulative[short_symbol])
                ops.append(_RangeOp(short_range, swap=False))
                short_distance_model.update(short_symbol)
                if short_symbol:
                    ops.append(_BitsOp(short_symbol, extra_value))
                    force_literals = min(4, block_end - (offset + match_length))
                else:
                    force_literals = 0
                recent.insert_direct(match_distance)
            output.extend(data[offset:offset + match_length])
            last_distance = match_distance
            offset += match_length
            continue

        base = output[-last_distance] if last_distance <= len(output) else 0
        symbol = (data[offset] - base) & 0xFF
        model = literal_models[len(output) & 3]
        symbol_range = model.lookup(model.cumulative[symbol])
        ops.append(_RangeOp(symbol_range))
        model.update(symbol)
        output.append(data[offset])
        offset += 1
    return ops, last_distance


def _lazy_next_match_is_better(
    data: bytes,
    output: bytearray,
    offset: int,
    block_end: int,
    recent: BitKnitRecentDistanceState,
    current_length: int,
    far_matches: bool,
    prefer_recent: bool,
    min_match: int,
    far_min_length: int,
) -> bool:
    output.append(data[offset])
    try:
        _, next_length = _find_near_match(
            data,
            output,
            offset + 1,
            block_end,
            recent,
            far_matches=far_matches,
            prefer_recent=prefer_recent,
            min_match=min_match,
            far_min_length=far_min_length,
        )
    finally:
        output.pop()
    return next_length >= current_length + BITKNIT2_LAZY_MATCH_GAIN


def _recent_symbol_for_distance(
    recent: BitKnitRecentDistanceState,
    distance: int,
) -> int | None:
    if distance <= 0:
        return None
    for symbol in range(len(recent.distances)):
        slot = (recent.selector >> (symbol * 3)) & 7
        if recent.distances[slot] == distance:
            return symbol
    return None


def _find_near_match(
    data: bytes,
    output: bytearray,
    offset: int,
    block_end: int,
    recent: BitKnitRecentDistanceState,
    *,
    far_matches: bool,
    prefer_recent: bool,
    min_match: int,
    far_min_length: int = 0,
) -> tuple[int, int]:
    best_distance = 0
    best_length = 0
    max_distance = min(BITKNIT2_NEAR_EXHAUSTIVE_DISTANCE, len(output))
    for distance in range(1, max_distance + 1):
        length = _match_length(data, output, offset, block_end, distance)
        length = _adjust_tail_match_length(offset, block_end, distance, length)
        if length > best_length:
            best_distance = distance
            best_length = length
    if prefer_recent:
        recent_distance, recent_length = _best_recent_match(data, output, offset, block_end, recent)
        if recent_length >= min_match and recent_length + BITKNIT2_RECENT_MATCH_BONUS >= best_length:
            best_distance = recent_distance
            best_length = recent_length
    if far_matches and offset + 4 <= block_end and offset > BITKNIT2_NEAR_EXHAUSTIVE_DISTANCE:
        key = data[offset:offset + 4]
        search_start = max(0, offset - BITKNIT2_MAX_SIMPLE_DISTANCE)
        search_end = offset
        candidates = 0
        while candidates < BITKNIT2_MAX_FAR_CANDIDATES:
            pos = data.rfind(key, search_start, search_end)
            if pos < search_start:
                break
            distance = offset - pos
            if distance > BITKNIT2_NEAR_EXHAUSTIVE_DISTANCE:
                length = _match_length(data, output, offset, block_end, distance)
                length = _adjust_tail_match_length(offset, block_end, distance, length)
                if length > best_length and length >= far_min_length:
                    best_distance = distance
                    best_length = length
            search_end = pos
            candidates += 1
    if best_length < min_match:
        return 0, 0
    return best_distance, best_length


def _best_recent_match(
    data: bytes,
    output: bytearray,
    offset: int,
    block_end: int,
    recent: BitKnitRecentDistanceState,
) -> tuple[int, int]:
    best_distance = 0
    best_length = 0
    seen: set[int] = set()
    for distance in recent.distances:
        if distance in seen or distance <= 0 or distance > len(output):
            continue
        seen.add(distance)
        length = _match_length(data, output, offset, block_end, distance)
        length = _adjust_tail_match_length(offset, block_end, distance, length)
        if length > best_length:
            best_distance = distance
            best_length = length
    return best_distance, best_length


def _adjust_tail_match_length(
    offset: int,
    block_end: int,
    distance: int,
    length: int,
) -> int:
    if block_end - offset <= 8:
        return 0
    if offset + length == block_end:
        try:
            _, short_symbol, _ = _direct_distance_symbols(distance)
        except ValueError:
            short_symbol = 0
        if short_symbol:
            tail_literals = 8
            if length <= tail_literals:
                return 0
            length -= tail_literals
    if length and block_end - (offset + length) < 8:
        try:
            _, short_symbol, _ = _direct_distance_symbols(distance)
        except ValueError:
            short_symbol = 0
        if short_symbol:
            return 0
    if offset + length == block_end and distance < 8:
        length = max(0, length - (8 - distance))
    if offset + length == block_end and length < 8:
        return 0
    return length


def _match_length(
    data: bytes,
    output: bytearray,
    offset: int,
    block_end: int,
    distance: int,
) -> int:
    length = 0
    while (
        length < BITKNIT2_MAX_SIMPLE_MATCH_LENGTH
        and offset + length < block_end
        and output[len(output) - distance + (length % distance)] == data[offset + length]
    ):
        length += 1
    return length


def _direct_distance_symbols(distance: int) -> tuple[int, int, int]:
    if distance <= 0:
        raise ValueError("direct distance must be positive")
    if distance <= 32:
        return distance + 7, 0, 0
    for short_symbol in range(1, 21):
        low = (1 << (5 + short_symbol)) - 31
        high = (1 << (6 + short_symbol)) - 32
        if low <= distance <= high:
            delta = distance - ((1 << (5 + short_symbol)) - 39)
            extra_value = (delta - 8) // 32
            long_symbol = delta - extra_value * 32
            if 8 <= long_symbol < 40:
                return long_symbol, short_symbol, extra_value
    raise ValueError(f"direct distance cannot be encoded yet: {distance}")


def _length_symbol(length: int) -> tuple[int, int, int]:
    if length < 2:
        raise ValueError("BitKnit2 match length must be at least 2")
    if length <= 33:
        return length + 0xFE, 0, 0
    value = length - 0x20
    extra_bits = value.bit_length() - 1
    if extra_bits <= 0:
        raise ValueError(f"BitKnit2 extended length cannot be encoded: {length}")
    symbol = 0x11F + extra_bits
    if symbol >= 0x12C:
        raise ValueError(f"BitKnit2 extended length exceeds literal model: {length}")
    extra_value = value - (1 << extra_bits)
    return symbol, extra_bits, extra_value
