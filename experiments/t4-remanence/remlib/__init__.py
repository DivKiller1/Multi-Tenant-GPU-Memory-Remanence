"""
remlib/__init__.py — GPU VRAM Remanence Experiment Library

Exports the core components used across victim, probe, validation, and
matrix-runner scripts.
"""

from .allocator import GPUAllocator, AllocatorBackend
from .pattern import PatternGenerator, PatternBlock
from .scanner import Scanner, ScanResult

__all__ = [
    "GPUAllocator",
    "AllocatorBackend",
    "PatternGenerator",
    "PatternBlock",
    "Scanner",
    "ScanResult",
]
