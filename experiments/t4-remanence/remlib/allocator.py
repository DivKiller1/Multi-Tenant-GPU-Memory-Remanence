"""
remlib/allocator.py — Raw GPU memory allocator

Provides two backends:
  1. CuPy (cuMemAlloc via cupy.cuda.MemoryPointer) — preferred; bypasses every
     framework allocator cache.
  2. PyTorch torch.empty with PYTORCH_NO_CUDA_MEMORY_CACHING=1 — fallback when
     CuPy is not installed.

Neither backend calls cudaMemset. The returned buffer contains whatever the
CUDA driver placed in those physical pages.

Usage:
    allocator = GPUAllocator(AllocatorBackend.CUPY, size_bytes=1 << 30)
    raw_bytes = allocator.read_back()   # returns bytes, chunks handled internally
    allocator.free()
"""

from __future__ import annotations

import enum
import os
from typing import Optional

_cupy_available: Optional[bool] = None
_torch_available: Optional[bool] = None


def _check_cupy() -> bool:
    global _cupy_available
    if _cupy_available is None:
        try:
            import cupy  # noqa: F401
            _cupy_available = True
        except ImportError:
            _cupy_available = False
    return _cupy_available


def _check_torch() -> bool:
    global _torch_available
    if _torch_available is None:
        try:
            import torch
            _torch_available = torch.cuda.is_available()
        except ImportError:
            _torch_available = False
    return _torch_available


class AllocatorBackend(enum.Enum):
    CUPY = "cupy"
    TORCH = "torch"
    AUTO = "auto"


class GPUAllocator:
    """
    Allocates a contiguous GPU buffer WITHOUT framework-level zero-fill.

    Parameters
    ----------
    backend : AllocatorBackend
        Which low-level CUDA API to use.  AUTO picks CuPy if available.
    size_bytes : int
        Number of bytes to allocate.
    device_id : int
        CUDA device index (default 0).
    read_chunk_bytes : int
        How many bytes to copy per chunk when calling read_back().
        Keeps host RAM bounded for very large allocations.
    """

    def __init__(
        self,
        backend: AllocatorBackend = AllocatorBackend.AUTO,
        size_bytes: int = 1 << 30,
        device_id: int = 0,
        read_chunk_bytes: int = 64 * 1024 * 1024,  # 64 MiB chunks
    ):
        self.size_bytes = size_bytes
        self.device_id = device_id
        self.read_chunk_bytes = read_chunk_bytes
        self._freed = False

        # Resolve backend
        if backend == AllocatorBackend.AUTO:
            backend = AllocatorBackend.CUPY if _check_cupy() else AllocatorBackend.TORCH
        self.backend = backend

        if backend == AllocatorBackend.CUPY:
            self._alloc_cupy()
        elif backend == AllocatorBackend.TORCH:
            self._alloc_torch()
        else:
            raise ValueError(f"Unknown backend: {backend}")

    # ------------------------------------------------------------------
    # CuPy path
    # ------------------------------------------------------------------

    def _alloc_cupy(self) -> None:
        import cupy
        self._cp = cupy
        with cupy.cuda.Device(self.device_id):
            # cupy.cuda.alloc calls cuMemAlloc under the hood (driver API).
            # This does NOT go through PyTorch's caching allocator.
            self._mem = cupy.cuda.alloc(self.size_bytes)
            # Record the raw device pointer for diagnostics.
            self.device_ptr = self._mem.ptr
        self._cupy_array = None  # lazy

    def _write_cupy(self, data: bytes) -> None:
        """Write `data` (exactly size_bytes long) into the GPU buffer."""
        import cupy
        import numpy as np
        if len(data) != self.size_bytes:
            raise ValueError(
                f"data length {len(data)} != allocation size {self.size_bytes}"
            )
        with cupy.cuda.Device(self.device_id):
            arr = cupy.ndarray(shape=(self.size_bytes,), dtype=cupy.uint8, memptr=self._mem)
            np_arr = np.frombuffer(data, dtype=np.uint8)
            arr.set(np_arr)
            cupy.cuda.Device(self.device_id).synchronize()

    def _read_cupy(self) -> bytes:
        import cupy
        result = bytearray()
        offset = 0
        with cupy.cuda.Device(self.device_id):
            while offset < self.size_bytes:
                chunk = min(self.read_chunk_bytes, self.size_bytes - offset)
                buf = bytearray(chunk)
                # Copy directly from the raw pointer + offset.
                cupy.cuda.runtime.memcpy(
                    cupy.cuda.MemoryPointer(
                        cupy.cuda.UnownedMemory(
                            ctypes_ptr=None, size=0, owner=None
                        ),
                        0,
                    ).ptr
                    if False  # placeholder — use low-level copy below
                    else id(buf),  # never reached
                    self._mem.ptr + offset,
                    chunk,
                    cupy.cuda.runtime.memcpyDeviceToHost,
                )
                result.extend(buf)
                offset += chunk
        return bytes(result)

    # Simpler and more reliable: wrap in a cupy array and transfer via numpy.
    def _read_cupy_v2(self) -> bytes:
        import cupy
        import numpy as np
        result = bytearray()
        offset = 0
        with cupy.cuda.Device(self.device_id):
            base_ptr = self._mem.ptr
            while offset < self.size_bytes:
                chunk = min(self.read_chunk_bytes, self.size_bytes - offset)
                # Create an unowned memory view at offset; wrap as uint8 array.
                mem_view = cupy.cuda.UnownedMemory(
                    ptr=base_ptr + offset,
                    size=chunk,
                    owner=self._mem,
                )
                mem_ptr = cupy.cuda.MemoryPointer(mem_view, 0)
                arr = cupy.ndarray(shape=(chunk,), dtype=cupy.uint8, memptr=mem_ptr)
                result.extend(arr.get().tobytes())
                offset += chunk
        return bytes(result)

    def _free_cupy(self) -> None:
        import cupy
        with cupy.cuda.Device(self.device_id):
            cupy.cuda.Device(self.device_id).synchronize()
        # CuPy's memory objects are freed when their Python refcount drops to zero.
        del self._mem
        if self._cupy_array is not None:
            del self._cupy_array

    # ------------------------------------------------------------------
    # PyTorch path
    # ------------------------------------------------------------------

    def _alloc_torch(self) -> None:
        import torch
        # Caller must have set PYTORCH_NO_CUDA_MEMORY_CACHING=1 in the env
        # before importing torch, OR we set it here (only effective if torch
        # hasn't been initialized yet — warn if already initialised).
        if os.environ.get("PYTORCH_NO_CUDA_MEMORY_CACHING") != "1":
            os.environ["PYTORCH_NO_CUDA_MEMORY_CACHING"] = "1"

        self._torch = torch
        device = torch.device(f"cuda:{self.device_id}")
        torch.cuda.empty_cache()  # evict any cached pages back to driver

        n_elements = self.size_bytes  # dtype=uint8, 1 byte per element
        # torch.empty with uint8 gives direct byte-level access without
        # any view reinterpretation and without framework zero-fill.
        self._tensor = torch.empty(
            n_elements, dtype=torch.uint8, device=device
        )
        torch.cuda.synchronize(device)
        self.device_ptr = self._tensor.data_ptr()

    def _write_torch(self, data: bytes) -> None:
        import torch
        if len(data) != self.size_bytes:
            raise ValueError(
                f"data length {len(data)} != allocation size {self.size_bytes}"
            )
        device = torch.device(f"cuda:{self.device_id}")
        cpu_t = torch.frombuffer(bytearray(data), dtype=torch.uint8)
        self._tensor.copy_(cpu_t)
        torch.cuda.synchronize(device)

    def _read_torch(self) -> bytes:
        import torch
        result = bytearray()
        n = self.size_bytes
        chunk = self.read_chunk_bytes
        offset = 0
        while offset < n:
            end = min(offset + chunk, n)
            result.extend(
                self._tensor[offset:end].cpu().numpy().tobytes()
            )
            offset = end
        return bytes(result)

    def _free_torch(self) -> None:
        del self._tensor
        self._torch.cuda.empty_cache()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def write(self, data: bytes) -> None:
        """Write exactly size_bytes of data into the GPU buffer and synchronize."""
        if self._freed:
            raise RuntimeError("Allocator already freed.")
        if self.backend == AllocatorBackend.CUPY:
            self._write_cupy(data)
        else:
            self._write_torch(data)

    def write_at(self, offset: int, data: bytes) -> None:
        """Write `data` into the GPU buffer starting at byte `offset` (no sync)."""
        if self._freed:
            raise RuntimeError("Allocator already freed.")
        n = len(data)
        if offset < 0 or offset + n > self.size_bytes:
            raise ValueError(
                f"write [{offset}, {offset + n}) outside allocation of {self.size_bytes}"
            )
        if n == 0:
            return
        if self.backend == AllocatorBackend.CUPY:
            import cupy
            import numpy as np
            with cupy.cuda.Device(self.device_id):
                arr = cupy.ndarray(shape=(n,), dtype=cupy.uint8, memptr=self._mem + offset)
                arr.set(np.frombuffer(data, dtype=np.uint8))
        else:
            import torch
            cpu_t = torch.frombuffer(bytearray(data), dtype=torch.uint8)
            self._tensor[offset:offset + n].copy_(cpu_t)

    def synchronize(self) -> None:
        if self.backend == AllocatorBackend.CUPY:
            import cupy
            cupy.cuda.Device(self.device_id).synchronize()
        else:
            self._torch.cuda.synchronize(self._torch.device(f"cuda:{self.device_id}"))

    def write_pattern_stream(
        self,
        pattern_block,
        stream_offset: int = 0,
        chunk_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        """
        Fill the whole buffer with bytes [stream_offset, stream_offset+size) of
        `pattern_block`'s logical pattern stream, generated and copied in
        `chunk_bytes` pieces so host RAM stays bounded. Synchronizes at the end.
        """
        done = 0
        while done < self.size_bytes:
            n = min(chunk_bytes, self.size_bytes - done)
            self.write_at(done, pattern_block.fill_range(stream_offset + done, n))
            done += n
        self.synchronize()

    def write_pattern(self, pattern_bytes: bytes) -> None:
        """Fill the entire GPU buffer with a repeating pattern (truncated/padded)."""
        repeats = (self.size_bytes + len(pattern_bytes) - 1) // len(pattern_bytes)
        full = (pattern_bytes * repeats)[: self.size_bytes]
        self.write(full)

    def zero_fill(self) -> None:
        """Explicitly zero the buffer (used for negative controls)."""
        if self._freed:
            raise RuntimeError("Allocator already freed.")
        if self.backend == AllocatorBackend.CUPY:
            import cupy
            with cupy.cuda.Device(self.device_id):
                cupy.cuda.runtime.memset(self._mem.ptr, 0, self.size_bytes)
                cupy.cuda.Device(self.device_id).synchronize()
        else:
            self._tensor.fill_(0)
            self._torch.cuda.synchronize(
                self._torch.device(f"cuda:{self.device_id}")
            )

    def read_back(self) -> bytes:
        """
        Copy the entire GPU buffer back to host RAM and return as bytes.
        Performed in chunks (read_chunk_bytes) to bound host RAM usage.
        """
        if self._freed:
            raise RuntimeError("Allocator already freed.")
        if self.backend == AllocatorBackend.CUPY:
            return self._read_cupy_v2()
        else:
            return self._read_torch()

    def read_back_chunks(self):
        """
        Yield the GPU buffer back to host in chunks to keep host RAM strictly bounded.
        Avoids accumulating giant buffers in host memory.
        """
        if self._freed:
            raise RuntimeError("Allocator already freed.")
        if self.backend == AllocatorBackend.CUPY:
            import cupy
            import numpy as np
            offset = 0
            with cupy.cuda.Device(self.device_id):
                base_ptr = self._mem.ptr
                while offset < self.size_bytes:
                    chunk = min(self.read_chunk_bytes, self.size_bytes - offset)
                    mem_view = cupy.cuda.UnownedMemory(
                        ptr=base_ptr + offset,
                        size=chunk,
                        owner=self._mem,
                    )
                    mem_ptr = cupy.cuda.MemoryPointer(mem_view, 0)
                    arr = cupy.ndarray(shape=(chunk,), dtype=cupy.uint8, memptr=mem_ptr)
                    yield arr.get().tobytes()
                    offset += chunk
        else:
            offset = 0
            n = self.size_bytes
            chunk = self.read_chunk_bytes
            while offset < n:
                end = min(offset + chunk, n)
                yield self._tensor[offset:end].cpu().numpy().tobytes()
                offset = end

    def free(self) -> None:
        """Release the GPU buffer."""
        if self._freed:
            return
        self._freed = True
        if self.backend == AllocatorBackend.CUPY:
            self._free_cupy()
        else:
            self._free_torch()

    def __del__(self) -> None:
        if not self._freed:
            try:
                self.free()
            except Exception:
                pass

    def __enter__(self) -> "GPUAllocator":
        return self

    def __exit__(self, *_) -> None:
        self.free()

    @staticmethod
    def free_vram_bytes(device_id: int = 0) -> int:
        """Return current free VRAM in bytes (best-effort)."""
        if _check_cupy():
            import cupy
            with cupy.cuda.Device(device_id):
                free, _ = cupy.cuda.runtime.memGetInfo()
                return free
        elif _check_torch():
            import torch
            return torch.cuda.mem_get_info(device_id)[0]
        return 0

    @staticmethod
    def total_vram_bytes(device_id: int = 0) -> int:
        """Return total VRAM in bytes (best-effort)."""
        if _check_cupy():
            import cupy
            with cupy.cuda.Device(device_id):
                _, total = cupy.cuda.runtime.memGetInfo()
                return total
        elif _check_torch():
            import torch
            return torch.cuda.mem_get_info(device_id)[1]
        return 0
