import unittest
from multiprocessing import get_context
from threading import Thread

from remote_eink.images import FunctionBasedImage, ImageType
from remote_eink.multiprocess import CommunicationPipe


def _request_from_child(sender, results):
    try:
        offset = 7
        results.send(sender.communicate(lambda value: value + offset, 5))
    finally:
        results.close()


class TestCommunicationPipe(unittest.TestCase):
    def setUp(self):
        self.pipe = CommunicationPipe()
        self.receiver_thread = Thread(target=self.pipe.receiver.run, daemon=True)
        self.receiver_thread.start()

    def tearDown(self):
        self.pipe.sender.stop_receiver()
        self.receiver_thread.join(timeout=5)
        self.assertFalse(self.receiver_thread.is_alive())

    def test_nested_closure_with_arguments(self):
        offset = 7
        result = self.pipe.sender.communicate(lambda value, *, multiplier: value * multiplier + offset, 5, multiplier=3)
        self.assertEqual(22, result)

    def test_image_callback_round_trip(self):
        data = b"image data"
        image = FunctionBasedImage("image-id", lambda: data, ImageType.PNG, metadata={"rotation": 90})
        result = self.pipe.sender.communicate(lambda value: value, image)
        self.assertEqual(image.identifier, result.identifier)
        self.assertEqual(data, result.data)
        self.assertEqual(image.metadata, result.metadata)
        self.assertEqual(image.type, result.type)

    def test_remote_exception_and_subsequent_request(self):
        def fail():
            raise ValueError("remote failure")

        with self.assertRaisesRegex(ValueError, "remote failure"):
            self.pipe.sender.communicate(fail)
        self.assertEqual(42, self.pipe.sender.communicate(lambda: 42))

    def test_request_from_spawned_process(self):
        context = get_context("spawn")
        parent, child = context.Pipe()
        process = context.Process(target=_request_from_child, args=(self.pipe.sender, child))
        process.start()
        child.close()
        try:
            self.assertTrue(parent.poll(15), "Child process did not return a result")
            self.assertEqual(12, parent.recv())
            process.join(timeout=15)
            self.assertEqual(0, process.exitcode)
        finally:
            parent.close()
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
            process.close()
