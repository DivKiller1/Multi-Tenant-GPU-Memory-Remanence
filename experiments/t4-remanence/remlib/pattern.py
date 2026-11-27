"""
remlib/pattern.py — Cryptographically-sound pattern generator

Each trial uses a unique 16-byte random nonce (from `secrets`). The nonce is
expanded into a 64-byte repeating block:

    Offset  Length  Field
    ------  ------  -----
     0      16      nonce              (random, per-trial, secrets.token_bytes)
    16       8      trial_id           (uint64 little-endian)
    24       8      position_counter   (uint64 little-endian; changes per block)
    32      16      nonce again        (for double-check on detection)
    48      16      SHA-256 prefix of (nonce + trial_id_bytes)

Properties:
- Shannon entropy ≈ 8 bits/byte (nonce is fully random)
- P(accidental full-block match) < 2^-512 — statistically negligible
- Position counter makes each 64-byte block unique even within one allocation,
  so we can pinpoint recovered byte offsets precisely

The nonce is ONLY written into a trial_record dict in the victim process and
NEVER communicated to the probe process before the scan. After scanning, the
orchestrator cross-references nonces to confirm a match is genuine.
"""

from __future__ import annotations

import hashlib
import secrets
import struct
from dataclasses import dataclass, field
from typing import List, Optional


BLOCK_SIZE = 64  # bytes per repeating block


@dataclass
class PatternBlock:
    """Metadata describing a trial's pattern."""
    nonce: bytes                # 16 bytes
    trial_id: int               # uint64
    block_size: int = BLOCK_SIZE

    def nonce_hex(self) -> str:
        return self.nonce.hex()

    def _checksum(self) -> bytes:
        """16-byte SHA-256 prefix of (nonce || trial_id_le)."""
        trial_id_bytes = struct.pack("<Q", self.trial_id)
        digest = hashlib.sha256(self.nonce + trial_id_bytes).digest()
        return digest[:16]

    def make_block(self, position: int) -> bytes:
        """
        Build a single 64-byte block at the given position counter.
        """
        pos_bytes = struct.pack("<Q", position)
        trial_bytes = struct.pack("<Q", self.trial_id)
        block = (
            self.nonce          # 16 bytes
            + trial_bytes       # 8 bytes
            + pos_bytes         # 8 bytes
            + self.nonce        # 16 bytes (repeated)
            + self._checksum()  # 16 bytes
        )
        assert len(block) == self.block_size, f"Block length {len(block)} != {self.block_size}"
        return block

    def fill_range(self, offset: int, length: int) -> bytes:
        """
        Return bytes [offset, offset+length) of the logical pattern stream.

        Byte-identical to ``fill_buffer(offset + length)[offset:]`` but
        vectorised with numpy and O(length) instead of O(offset + length):
        only the position counter (bytes 24..31) differs between blocks, so we
        tile one template block and overwrite that column with an arange.
        """
        if length <= 0:
            return b""
        import numpy as np

        first = offset // self.block_size
        last = (offset + length - 1) // self.block_size
        n_blocks = last - first + 1

        template = np.frombuffer(self.make_block(0), dtype=np.uint8)
        blocks = np.tile(template, (n_blocks, 1))
        positions = np.arange(first, first + n_blocks, dtype="<u8")
        blocks[:, 24:32] = positions.view(np.uint8).reshape(n_blocks, 8)

        start = offset - first * self.block_size
        return blocks.reshape(-1)[start:start + length].tobytes()

    def fill_buffer(self, size_bytes: int) -> bytes:
        """
        Generate `size_bytes` of pattern data, filling with consecutive blocks.
        Last block is truncated if size_bytes is not a multiple of block_size.

        Holds the whole buffer in host RAM; for multi-GiB buffers prefer
        ``GPUAllocator.write_pattern_stream`` which writes in chunks.
        """
        return self.fill_range(0, size_bytes)

    def fill_buffer_reference(self, size_bytes: int) -> bytes:
        """Original pure-Python generator, kept as the equivalence oracle."""
        data = bytearray()
        pos = 0
        while len(data) < size_bytes:
            data.extend(self.make_block(pos))
            pos += 1
        return bytes(data[:size_bytes])

    def nonce_words_8b(self) -> List[bytes]:
        """
        Return list of all non-overlapping 8-byte sub-words of the nonce.
        Used for partial-match scanning.
        """
        return [self.nonce[i:i+8] for i in range(0, len(self.nonce), 8)]

    def to_dict(self) -> dict:
        return {
            "nonce_hex": self.nonce_hex(),
            "trial_id": self.trial_id,
            "block_size": self.block_size,
            "checksum_hex": self._checksum().hex(),
        }


class PatternGenerator:
    """
    Factory for creating per-trial PatternBlock instances.

    Example:
        gen = PatternGenerator()
        pb = gen.new_trial(trial_id=42)
        raw = pb.fill_buffer(1 << 30)  # 1 GiB of pattern
    """

    def new_trial(self, trial_id: int) -> PatternBlock:
        """Generate a new PatternBlock with a fresh random nonce."""
        nonce = secrets.token_bytes(16)
        return PatternBlock(nonce=nonce, trial_id=trial_id)

    def from_nonce(self, nonce_hex: str, trial_id: int) -> PatternBlock:
        """Reconstruct a PatternBlock from a recorded nonce (for verification)."""
        nonce = bytes.fromhex(nonce_hex)
        return PatternBlock(nonce=nonce, trial_id=trial_id)
