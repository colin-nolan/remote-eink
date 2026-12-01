import logging
import traceback
from collections.abc import Callable
from multiprocessing import get_context
from multiprocessing.connection import Connection, Pipe
from typing import Any

import cloudpickle

logger = logging.getLogger(__name__)


class RequestReceiver:
    """
    Receiver used to get requests over a multiprocessor pipe.
    """

    RUN_POISON = "+kill"

    def __init__(self, connection: Connection):
        """
        Constructor.
        :param connection: multiprocessor connection
        """
        self._connection = connection

    def run(self):
        """
        Runs the receiver. Will exit when `RUN_POISON` is received as a message.
        """
        while True:
            received = cloudpickle.loads(self._connection.recv_bytes())
            if received == RequestReceiver.RUN_POISON:
                return

            callable, args, kwargs = received
            raised = False
            try:
                result = callable(*args, **kwargs)
            except Exception as e:
                result = e
                traceback.print_exc()
                raised = True
            self._connection.send_bytes(cloudpickle.dumps((result, raised)))


class RequestSender:
    """
    Sender of requests over a multiprocessor pipe.
    """

    def __init__(self, connection: Connection):
        """
        Constructor.
        :param connection: multiprocessor connection
        """
        self._connection = connection
        self._lock = get_context("spawn").Lock()

    def communicate(self, callable: Callable, *args, **kwargs) -> Any:
        """
        Communicates a callable via the connection.
        :param callable: the callable
        :param args: args for the callable
        :param kwargs: kwargs for the callable
        :return: the result received in response
        """
        with self._lock:
            logger.debug(callable, args, kwargs)
            self._connection.send_bytes(cloudpickle.dumps((callable, args, kwargs)))
            result, raised = cloudpickle.loads(self._connection.recv_bytes())
            if raised:
                raise result
            return result

    def stop_receiver(self):
        """
        Stop the connected receiver.
        """
        with self._lock:
            self._connection.send_bytes(cloudpickle.dumps(RequestReceiver.RUN_POISON))


class CommunicationPipe:
    """
    Communication pipe that can be used to connect two multiprocessor processes.

    The forked process is expected to be the sender, and the original process is the receiver.
    """

    @property
    def sender(self) -> RequestSender:
        return self._sender

    @property
    def receiver(self) -> RequestReceiver:
        return self._receiver

    def __init__(self):
        """
        Constructor.
        """
        parent_connection, child_connection = Pipe(duplex=True)
        self._receiver = RequestReceiver(parent_connection)
        self._sender = RequestSender(child_connection)
