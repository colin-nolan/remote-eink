from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Condition

# Suits a device with 512MB of memory, such as a Raspberry Pi Zero 2 W, that also runs the display and its API.
DEFAULT_PICTURE_MEMORY = 128 * 1024 * 1024


class MemoryBudget:
    """
    Memory shared by work that needs a lot of it for a short time, such as decoding pictures.

    Work reserves the memory it expects to need before it starts, and waits its turn until that fits within the budget.
    Work that needs more than the whole budget runs on its own, rather than never.

    This limits the work that is started, not what it allocates, so estimates should err on the high side.
    """

    @property
    def size(self) -> int:
        """Bytes that may be reserved at once."""
        return self._size

    @size.setter
    def size(self, size: int):
        if size < 1:
            raise ValueError(f"Memory budget must be positive: {size}")
        with self._condition:
            self._size = size
            self._condition.notify_all()

    @property
    def reserved(self) -> int:
        """Bytes currently reserved (including those held by work waiting its turn)."""
        with self._condition:
            return self._reserved

    def __init__(self, size: int):
        """
        Constructor.
        :param size: bytes that may be reserved at once
        """
        self._condition = Condition()
        self._reserved = 0
        self._running = 0
        # Work waiting for memory, in the order it asked, so that work needing a lot isn't overtaken indefinitely.
        self._waiting: deque[object] = deque()
        self.size = size

    @contextmanager
    def reserve(self, needed: int, *, held: int = 0) -> Iterator[None]:
        """
        Waits until the memory needed fits within the budget, then reserves it until the context exits.
        :param needed: bytes the work is expected to allocate
        :param held: bytes the work already holds (e.g. a picture's file), which are counted straight away, without
            waiting, so that other work sees them in use
        """
        if needed < 0 or held < 0:
            raise ValueError(f"Memory amounts cannot be negative: needed={needed}, held={held}")
        turn = object()
        with self._condition:
            self._reserved += held
            self._waiting.append(turn)
            try:
                self._condition.wait_for(lambda: self._waiting[0] is turn and self._fits(needed))
            except BaseException:
                self._waiting.remove(turn)
                self._reserved -= held
                self._condition.notify_all()
                raise
            self._waiting.popleft()
            self._reserved += needed
            self._running += 1
            # The next in line may also fit.
            self._condition.notify_all()
        try:
            yield
        finally:
            with self._condition:
                self._reserved -= needed + held
                self._running -= 1
                self._condition.notify_all()

    def _fits(self, needed: int) -> bool:
        return self._running == 0 or self._reserved + needed <= self._size


# Shared by everything in the process that decodes pictures: the API (e.g. for thumbnails) and the display's own
# transformations. Resize it to suit the device.
picture_memory = MemoryBudget(DEFAULT_PICTURE_MEMORY)
