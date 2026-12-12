import io
import math
import tkinter as tk
from multiprocessing import Event, Process
from multiprocessing.connection import Connection, Pipe
from multiprocessing.synchronize import Event as ProcessEvent
from queue import Empty, SimpleQueue
from threading import Thread
from typing import override

from PIL import Image, ImageTk

from remote_eink.drivers.base import BaseDisplayDriver


class LocalDisplayDriver(BaseDisplayDriver):
    """
    Local display device driver.

    Thread safe (see `BaseDisplayDriver`).
    """

    def __init__(self):
        super().__init__()
        self._connection: Connection | None = None
        self._window_process = None
        self._stop_requested = Event()

    @override
    def _display(self, image_data: bytes):
        self._send(image_data)

    @override
    def _clear(self):
        self._send(b"")

    def _send(self, image_data: bytes):
        # A closed window is opened again: writing to it would otherwise block once the pipe is full.
        if self._window_process is not None and not self._window_process.is_alive():
            self.stop()
            self.start()
        if self._connection is None:
            raise RuntimeError("Local display window not started")
        self._connection.send(image_data)

    @override
    def _sleep(self):
        pass

    @override
    def _wake(self):
        pass

    def start(self):
        # Mac (at least) requires UI updates to be made on the main thread. Running the display window as a separate
        # process to separate its need to be on the main.
        self._stop_requested.clear()
        self._connection, child_connection = Pipe()
        self._window_process = Process(target=_run_local_screen_window, args=(child_connection, self._stop_requested))
        self._window_process.start()
        # Only the window keeps the other end open, so writing fails rather than blocks once the window has gone.
        child_connection.close()

    def wait_until_closed(self, timeout: float | None = None) -> bool:
        """Wait for the window process to exit; return False if the timeout expires."""
        if self._window_process is None:
            return True
        self._window_process.join(timeout=timeout)
        return not self._window_process.is_alive()

    def stop(self):
        if self._window_process is not None:
            # A separate event also works when the image pipe is full or the GUI has exited.
            self._stop_requested.set()
            self._window_process.join(timeout=5)
            if self._window_process.is_alive():
                self._window_process.terminate()
                self._window_process.join(timeout=2)
            if self._window_process.is_alive():
                self._window_process.kill()
                self._window_process.join(timeout=2)
            if self._window_process.is_alive():
                raise TimeoutError("Local display process did not stop")
            self._window_process.close()
            self._window_process = None
        if self._connection is not None:
            self._connection.close()
            self._connection = None


def _run_local_screen_window(connection: Connection, stop_requested: ProcessEvent):
    screen_window = _LocalScreenWindow(connection, stop_requested=stop_requested)
    try:
        screen_window.run()
    except KeyboardInterrupt:
        # Ctrl+C reaches both the parent and this GUI process.
        pass
    finally:
        screen_window.stop()
        connection.close()


class _LocalScreenWindow:
    """
    Screen window that displays image data communicated on multiprocessing pipe.
    """

    DEFAULT_PIXEL_WIDTH = 500
    DEFAULT_PIXEL_HEIGHT = 500

    KILL_BYTES = b"+kill"

    @staticmethod
    def _create_window(pixel_width: int, pixel_height: int):
        window = tk.Tk()
        window.title("Local Display Device")
        window.geometry(f"{pixel_width}x{pixel_height}")
        return window

    def __init__(
        self,
        communication_pipe: Connection,
        pixel_width: int = DEFAULT_PIXEL_WIDTH,
        pixel_height: int = DEFAULT_PIXEL_HEIGHT,
        *,
        stop_requested: ProcessEvent | None = None,
    ):
        super().__init__()
        self._communication_pipe = communication_pipe
        self._pixel_width = pixel_width
        self._pixel_height = pixel_height
        self._window = None
        self._stop_requested = stop_requested if stop_requested is not None else Event()
        self._requests: SimpleQueue[bytes | None] = SimpleQueue()

    def run(self):
        self._window = self._create_window(self._pixel_width, self._pixel_height)
        # Pipe reads can block on a partial image; keep them off the Tk thread.
        Thread(target=self._receive_requests, daemon=True).start()
        self._window.protocol("WM_DELETE_WINDOW", self.stop)
        self._window.after(50, self._handle_display_requests)
        self._window.mainloop()

    def stop(self):
        self._stop_requested.set()
        if self._window is not None:
            self._window.destroy()
            self._window = None

    def _receive_requests(self):
        try:
            while not self._stop_requested.is_set():
                self._requests.put(self._communication_pipe.recv())
        except EOFError, OSError:
            self._requests.put(None)

    def _handle_display_requests(self):
        if self._stop_requested.is_set():
            self.stop()
            return
        # Limit each batch so a busy sender cannot starve window events.
        for _ in range(10):
            try:
                received = self._requests.get_nowait()
            except Empty:
                break
            if received is None or received == self.KILL_BYTES:
                self.stop()
                return
            self._display(received)
        if self._window is not None:
            self._window.after(50, self._handle_display_requests)

    def _display(self, image_data: bytes):
        if self._window is None:
            return
        for widget in self._window.winfo_children():
            widget.destroy()

        if len(image_data) > 0:
            pillow_image = Image.open(io.BytesIO(image_data))
            # Scale large images down (uniformly) to fit the window
            scaler = min(
                (self._window.winfo_width() / pillow_image.width, self._window.winfo_height() / pillow_image.height, 1)
            )
            pillow_image = pillow_image.resize(
                (math.floor(pillow_image.width * scaler), math.floor(pillow_image.height * scaler))
            )

            tk_image = ImageTk.PhotoImage(pillow_image)
            label = tk.Label(self._window, image=tk_image)
            self._photo = tk_image
            label.pack(side="bottom", fill="both", expand=True)
