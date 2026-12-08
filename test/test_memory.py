import unittest
from threading import Event, Thread

from remote_eink.memory import MemoryBudget

WAIT = 5.0


class _Work:
    """Work run in its own thread, that holds its reservation until told to finish."""

    def __init__(self, budget: MemoryBudget, needed: int, *, held: int = 0, started: list | None = None):
        self.started = Event()
        self.finish = Event()
        self._started_order = started
        self._thread = Thread(target=self._run, args=(budget, needed, held), daemon=True)
        self._thread.start()

    def _run(self, budget: MemoryBudget, needed: int, held: int):
        with budget.reserve(needed, held=held):
            if self._started_order is not None:
                self._started_order.append(self)
            self.started.set()
            self.finish.wait(WAIT)

    def done(self):
        self.finish.set()
        self._thread.join(WAIT)


class TestMemoryBudget(unittest.TestCase):
    def test_runs_work_together_while_it_fits(self):
        budget = MemoryBudget(100)
        first, second = _Work(budget, 40), _Work(budget, 60)
        self.assertTrue(first.started.wait(WAIT))
        self.assertTrue(second.started.wait(WAIT))
        self.assertEqual(100, budget.reserved)
        first.done()
        second.done()
        self.assertEqual(0, budget.reserved)

    def test_work_waits_until_it_fits(self):
        budget = MemoryBudget(100)
        first = _Work(budget, 70)
        self.assertTrue(first.started.wait(WAIT))
        second = _Work(budget, 40)
        self.assertFalse(second.started.wait(0.1))
        first.done()
        self.assertTrue(second.started.wait(WAIT))
        second.done()

    def test_work_larger_than_the_budget_runs_alone(self):
        budget = MemoryBudget(100)
        small = _Work(budget, 10)
        self.assertTrue(small.started.wait(WAIT))
        large = _Work(budget, 500)
        self.assertFalse(large.started.wait(0.1))
        small.done()
        self.assertTrue(large.started.wait(WAIT))
        other = _Work(budget, 1)
        self.assertFalse(other.started.wait(0.1))
        large.done()
        self.assertTrue(other.started.wait(WAIT))
        other.done()

    def test_work_is_not_overtaken_by_later_work(self):
        budget = MemoryBudget(100)
        started = []
        running = _Work(budget, 60, started=started)
        self.assertTrue(running.started.wait(WAIT))
        large = _Work(budget, 80, started=started)
        self.assertFalse(large.started.wait(0.1))
        # Would fit now, but the large work asked first.
        small = _Work(budget, 10, started=started)
        self.assertFalse(small.started.wait(0.1))
        running.done()
        self.assertTrue(large.started.wait(WAIT))
        self.assertTrue(small.started.wait(WAIT))
        self.assertEqual([running, large, small], started)
        large.done()
        small.done()

    def test_memory_already_held_is_counted_while_waiting(self):
        budget = MemoryBudget(100)
        running = _Work(budget, 90)
        self.assertTrue(running.started.wait(WAIT))
        waiting = _Work(budget, 50, held=5)
        self.assertFalse(waiting.started.wait(0.1))
        self.assertEqual(95, budget.reserved)
        running.done()
        self.assertTrue(waiting.started.wait(WAIT))
        self.assertEqual(55, budget.reserved)
        waiting.done()
        self.assertEqual(0, budget.reserved)

    def test_reservation_ends_when_work_fails(self):
        budget = MemoryBudget(100)
        with self.assertRaises(RuntimeError), budget.reserve(60, held=10):
            raise RuntimeError("Failed")
        self.assertEqual(0, budget.reserved)
        with budget.reserve(100):
            self.assertEqual(100, budget.reserved)

    def test_growing_the_budget_lets_waiting_work_start(self):
        budget = MemoryBudget(100)
        running = _Work(budget, 80)
        self.assertTrue(running.started.wait(WAIT))
        waiting = _Work(budget, 50)
        self.assertFalse(waiting.started.wait(0.1))
        budget.size = 200
        self.assertTrue(waiting.started.wait(WAIT))
        running.done()
        waiting.done()

    def test_rejects_invalid_amounts(self):
        with self.assertRaises(ValueError):
            MemoryBudget(0)
        budget = MemoryBudget(100)
        with self.assertRaises(ValueError):
            budget.size = -1
        for needed, held in ((-1, 0), (0, -1)):
            with (
                self.subTest(needed=needed, held=held),
                self.assertRaises(ValueError),
                budget.reserve(needed, held=held),
            ):
                pass
        self.assertEqual(100, budget.size)


if __name__ == "__main__":
    unittest.main()
