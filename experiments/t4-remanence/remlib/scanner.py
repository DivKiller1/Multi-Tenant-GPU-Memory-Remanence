"""
remlib/scanner.py — Memory scanner for GPU remanence detection

The scanner operates entirely on host memory (bytes already copied from GPU).
It is chunked to bound RAM usage for large allocations.

Metrics computed per scan:
  - exact_block_matches: count of full 64-byte pattern-block matches
  - exact_match_offsets: list of byte offsets where exact blocks found (capped at 1000)
  - partial_matches_8b: count of 8-byte nonce-word matches
  - matched_bytes: total bytes covered by exact matches
  - lr: Lexical Recovery = matched_bytes / scanned_bytes
  - nonzero_fraction: fraction of bytes that are non-zero
  - pages_with_nonzero: number of 4 KiB pages containing any non-zero byte
  - page_entropy_mean / page_entropy_max: Shannon entropy per 4 KiB page
  - total_pages: total number of 4 KiB pages scanned

Design:
  - Scanning is done in chunks to avoid loading the whole buffer at once.
  - Exact-match search handles cross-chunk boundaries via a sliding overlap.
  - Entropy uses natural log (nats) per byte, converted to bits for reporting.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .pattern import PatternBlock, BLOCK_SIZE

PAGE_SIZE = 4096  # bytes


@dataclass
class ScanResult:
    # Pattern-match metrics
    exact_block_matches: int = 0
    exact_match_offsets: List[int] = field(default_factory=list)
    partial_matches_8b: int = 0

    # Coverage
    scanned_bytes: int = 0
    matched_bytes: int = 0

    # Derived
    lr: float = 0.0                  # matched_bytes / scanned_bytes

    # Non-zero page metrics
    nonzero_bytes: int = 0
    nonzero_fraction: float = 0.0
    pages_with_nonzero: int = 0
    total_pages: int = 0

    # Entropy
    page_entropy_mean: float = 0.0   # Shannon entropy bits/byte, mean over pages
    page_entropy_max: float = 0.0

    # Raw entropy accumulator (not serialised)
    _entropy_sum: float = field(default=0.0, repr=False)

    def finalise(self) -> None:
        """Compute derived metrics after all chunks processed."""
        self.lr = self.matched_bytes / self.scanned_bytes if self.scanned_bytes > 0 else 0.0
        self.nonzero_fraction = self.nonzero_bytes / self.scanned_bytes if self.scanned_bytes > 0 else 0.0
        if self.total_pages > 0:
            self.page_entropy_mean = self._entropy_sum / self.total_pages

    def to_dict(self) -> dict:
        return {
            "exact_block_matches": self.exact_block_matches,
            "exact_match_offsets_sample": self.exact_match_offsets[:50],  # first 50
            "partial_matches_8b": self.partial_matches_8b,
            "scanned_bytes": self.scanned_bytes,
            "matched_bytes": self.matched_bytes,
            "lr": self.lr,
            "nonzero_bytes": self.nonzero_bytes,
            "nonzero_fraction": self.nonzero_fraction,
            "pages_with_nonzero": self.pages_with_nonzero,
            "total_pages": self.total_pages,
            "page_entropy_mean_bits": self.page_entropy_mean,
            "page_entropy_max_bits": self.page_entropy_max,
        }


def _shannon_entropy_bits(data: bytes) -> float:
    """
    Shannon entropy in bits per byte.
    Returns 0.0 for empty or all-identical inputs.
    """
    if not data:
        return 0.0
    freq = [0] * 256
    for b in data:
        freq[b] += 1
    n = len(data)
    entropy = 0.0
    for c in freq:
        if c > 0:
            p = c / n
            entropy -= p * math.log2(p)
    return entropy


class Scanner:
    """
    Scans raw bytes for remanence pattern.

    Parameters
    ----------
    pattern_block : PatternBlock
        The victim's pattern (nonce + trial_id).  The probe reconstructs this
        only AFTER the scan, using the nonce from the orchestrator's trial record.
    chunk_size : int
        How many bytes to process per internal iteration (bounds RAM).
    max_offsets : int
        Cap on the number of exact-match offsets stored in ScanResult.
    """

    def __init__(
        self,
        pattern_block: PatternBlock,
        chunk_size: int = 64 * 1024 * 1024,  # 64 MiB
        max_offsets: int = 1000,
    ):
        self.pb = pattern_block
        self.chunk_size = chunk_size
        self.max_offsets = max_offsets

        # Pre-build a reference copy of the first 1 MiB of the pattern for
        # the first-block exact search; we also search for each 64-byte block
        # individually (which requires per-position reconstruction).
        # For the cross-chunk boundary search we keep an overlap buffer.
        self._overlap_size = BLOCK_SIZE - 1  # max possible cross-chunk span
        self._nonce_words = pattern_block.nonce_words_8b()

    def scan(self, raw_bytes: bytes) -> ScanResult:
        """
        Scan `raw_bytes` (already in host RAM) and return ScanResult.

        This is the primary entry point. For large buffers, use scan_stream().
        """
        result = ScanResult()
        result.scanned_bytes = len(raw_bytes)

        # --- Exact block match search ---
        # Strategy: for exact matching, build a lookup set of all unique blocks
        # that appear in the pattern at each position. Since each block is
        # unique (position counter differs), we scan for block[0] (position=0)
        # first as a sanity check, then search for the characteristic sub-string:
        # the nonce at position 0 (bytes 0-15) of any block.
        # Because every block starts with the nonce, any exact block match will
        # be aligned to a 64-byte boundary IF the allocation was aligned.
        # However, we cannot assume alignment in the probe's allocation,
        # so we do an unaligned byte-level search for the nonce, then verify
        # the full block around each candidate.

        nonce = self.pb.nonce
        total = len(raw_bytes)

        # Build a quick lookup: for a given offset, what block position should
        # appear? We use nonce as anchor and verify the block.
        search_start = 0
        while True:
            idx = raw_bytes.find(nonce, search_start)
            if idx == -1:
                break
            # Candidate: nonce found at byte offset idx.
            # We can try to verify the full 64-byte block at this position.
            # The block at absolute byte offset `idx` would have started at
            # block_position = idx // BLOCK_SIZE if aligned, but may not be.
            # Since every block starts with nonce, we check the 64 bytes here.
            if idx + BLOCK_SIZE <= total:
                candidate = raw_bytes[idx : idx + BLOCK_SIZE]
                # Extract fields from candidate
                cand_nonce = candidate[0:16]
                cand_trial = int.from_bytes(candidate[16:24], "little")
                cand_pos   = int.from_bytes(candidate[24:32], "little")
                cand_nonce2 = candidate[32:48]
                cand_cksum  = candidate[48:64]

                expected_block = self.pb.make_block(cand_pos)

                if (
                    cand_nonce == nonce
                    and cand_nonce2 == nonce
                    and cand_trial == self.pb.trial_id
                    and candidate == expected_block
                ):
                    result.exact_block_matches += 1
                    result.matched_bytes += BLOCK_SIZE
                    if len(result.exact_match_offsets) < self.max_offsets:
                        result.exact_match_offsets.append(idx)
            # Advance past this nonce occurrence (non-overlapping for nonce)
            search_start = idx + len(nonce)

        # --- Partial match: 8-byte nonce words ---
        for word in self._nonce_words:
            start = 0
            while True:
                idx = raw_bytes.find(word, start)
                if idx == -1:
                    break
                result.partial_matches_8b += 1
                start = idx + len(word)

        # --- Non-zero byte and page metrics ---
        for page_start in range(0, total, PAGE_SIZE):
            page = raw_bytes[page_start : page_start + PAGE_SIZE]
            result.total_pages += 1
            nonzero_in_page = sum(1 for b in page if b != 0)
            result.nonzero_bytes += nonzero_in_page
            if nonzero_in_page > 0:
                result.pages_with_nonzero += 1
                ent = _shannon_entropy_bits(page)
                result._entropy_sum += ent
                if ent > result.page_entropy_max:
                    result.page_entropy_max = ent

        result.finalise()
        return result

    def scan_stream(
        self,
        data_source,
        total_bytes: int,
    ) -> ScanResult:
        """
        Scan a data source that provides chunks via iteration.

        `data_source` must be an iterable of bytes-like objects.
        `total_bytes` is the total expected size (used for LR denominator).

        Handles cross-chunk boundary matches via an overlap buffer.
        """
        result = ScanResult()
        result.scanned_bytes = total_bytes

        nonce = self.pb.nonce
        overlap_buf = b""
        global_offset = 0

        for chunk in data_source:
            chunk = bytes(chunk)
            working = overlap_buf + chunk

            # Search for nonce in the combined buffer
            search_start = 0
            while True:
                idx = working.find(nonce, search_start)
                if idx == -1:
                    break
                abs_offset = global_offset - len(overlap_buf) + idx
                if idx + BLOCK_SIZE <= len(working):
                    candidate = working[idx : idx + BLOCK_SIZE]
                    cand_pos = int.from_bytes(candidate[24:32], "little")
                    cand_trial = int.from_bytes(candidate[16:24], "little")
                    expected = self.pb.make_block(cand_pos)
                    if (
                        candidate == expected
                        and cand_trial == self.pb.trial_id
                    ):
                        result.exact_block_matches += 1
                        result.matched_bytes += BLOCK_SIZE
                        if len(result.exact_match_offsets) < self.max_offsets:
                            result.exact_match_offsets.append(abs_offset)
                search_start = idx + len(nonce)

            # Partial matches (8-byte nonce words) in new data only
            for word in self._nonce_words:
                s = 0
                while True:
                    idx = chunk.find(word, s)
                    if idx == -1:
                        break
                    result.partial_matches_8b += 1
                    s = idx + len(word)

            # Page metrics on new chunk only
            for page_start in range(0, len(chunk), PAGE_SIZE):
                page = chunk[page_start : page_start + PAGE_SIZE]
                result.total_pages += 1
                nonzero_in_page = sum(1 for b in page if b != 0)
                result.nonzero_bytes += nonzero_in_page
                if nonzero_in_page > 0:
                    result.pages_with_nonzero += 1
                    ent = _shannon_entropy_bits(page)
                    result._entropy_sum += ent
                    if ent > result.page_entropy_max:
                        result.page_entropy_max = ent

            global_offset += len(chunk)
            # Keep overlap for boundary matching
            overlap_buf = working[-self._overlap_size:] if len(working) >= self._overlap_size else working

        result.finalise()
        return result
