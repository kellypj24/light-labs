import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from light_labs.core import heavy

_CATCH_UP = heavy.catch_up
COOL = {"thermal": "nominal", "battery_c": 33.0, "speed_limit": 100, "load_1": 2.0, "cores": 10,
        "pressure": "normal", "swap_mb": 100.0}  # fmt: skip


def at(**kw):
    return {**COOL, **kw}


class ReadingsTest(unittest.TestCase):
    def test_too_busy(self):
        self.assertEqual(heavy.too_busy(COOL, []), "")
        self.assertIn("load 14.0 > 10", heavy.too_busy(at(load_1=14.0), []))
        self.assertIn("memory pressure warn", heavy.too_busy(at(pressure="warn"), []))
        self.assertIn("busy: 7 dbt build", heavy.too_busy(COOL, ["7 dbt build"]))

    def test_no_readings_never_block(self):
        none = dict.fromkeys(COOL)
        self.assertEqual(heavy.too_busy(none, []), "")
        self.assertEqual(heavy.hot(none), "")
        self.assertEqual(heavy.critical(none, None), "")

    def test_hot_pauses_on_heat_throttle_and_warn_pressure(self):
        self.assertEqual(heavy.hot(COOL), "")
        self.assertIn("41.5°C", heavy.hot(at(battery_c=41.5)))
        self.assertIn("throttled to 80%", heavy.hot(at(speed_limit=80)))
        self.assertEqual(heavy.hot(at(pressure="warn")), "memory pressure warn")

    def test_thermal_state(self):
        self.assertEqual(heavy.hot(at(thermal="fair")), "")
        self.assertEqual(heavy.hot(at(thermal="serious")), "thermal state serious")
        self.assertEqual(heavy.critical(at(thermal="critical"), 100.0), "thermal state critical")
        self.assertIn("thermal state serious", heavy.too_busy(at(thermal="serious"), []))

    def test_critical_stops_on_pressure_and_swap_growth(self):
        self.assertEqual(heavy.critical(at(swap_mb=2000.0), 100.0), "")
        self.assertEqual(heavy.critical(at(pressure="critical"), 100.0), "memory pressure critical")
        self.assertIn("swap grew 3000 MB", heavy.critical(at(swap_mb=3100.0), 100.0))

    def test_busy_processes_match_vms_and_dagster_runs(self):
        ps = ("  1 /sbin/launchd\n"
              "  2 .../com.apple.Virtualization.VirtualMachine.xpc/Contents/MacOS/x\n"
              "  3 python -m dagster api execute_run {...}\n"
              "  4 python -m dagster api grpc --lazy-load-user-code\n")  # fmt: skip
        self.assertEqual([p.split()[0] for p in heavy.busy_processes(ps)], ["2", "3"])

    def test_matches_the_program_not_the_line(self):
        ps = ("  1   0.2 /bin/zsh -c source snap.sh && lab git ship --body 'dbt build ok'\n"
              "  2   0.1 rg dagster api execute_run docs/\n"
              "  3  80.0 /x/.venv/bin/python /x/.venv/bin/dbt build --quiet\n"
              "  4  10.0 /x/.venv/bin/dbt build\n"
              "  5   1.0 /x/.venv/bin/python3.14 -m dagster api execute_run {...}\n"
              "  6   0.0 vim notes/qemu-system.md\n")  # fmt: skip
        busy, idle = heavy.processes(ps)
        self.assertEqual([p.split()[0] for p in busy], ["3", "4", "5"])
        self.assertEqual(idle, [])
        self.assertEqual(
            [heavy.busy_kind(p) for p in busy], ["dbt build", "dbt build", "Dagster run"]
        )

    def test_idle_vm_does_not_block(self):
        ps = ("  2   0.3 .../com.apple.Virtualization.VirtualMachine.xpc/Contents/MacOS/x\n"
              "  5  50.0 /usr/bin/qemu-system-aarch64 -m 4G\n"
              "  3   0.0 python -m dagster api execute_run {...}\n"
              "  6   0.1 dbt build --quiet\n")  # fmt: skip
        busy, idle = heavy.processes(ps)
        self.assertEqual([p.split()[0] for p in busy], ["5", "3", "6"])
        self.assertEqual([p.split()[0] for p in idle], ["2"])
        self.assertEqual(heavy.cpu(idle[0]), 0.3)
        self.assertEqual(heavy.too_busy(COOL, heavy.busy_processes(ps.splitlines()[0])), "")


class LockTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock = Path(tmp.name) / "heavy.lock"

    def test_one_holder_at_a_time(self):
        heavy.acquire("fight", self.lock)
        self.assertEqual(heavy.holder(self.lock)["job"], "fight")
        with self.assertRaisesRegex(heavy.Busy, "fight"):
            heavy.acquire("roll-keep", self.lock)
        heavy.release(self.lock)
        self.assertIsNone(heavy.holder(self.lock))

    def test_a_job_that_stood_down_is_started_when_the_heavy_job_ends(self):
        self.assertIsNone(heavy.defer("rush", self.lock))  # lock free: run now
        self.assertEqual(heavy.waiting(self.lock), [])
        started = []
        with (
            mock.patch.dict(os.environ, {"CI": ""}),
            mock.patch.object(heavy, "busy_processes", return_value=[]),
            mock.patch.object(heavy.workhours, "working", return_value=False),
            mock.patch.object(heavy, "catch_up", lambda lock: _CATCH_UP(lock, started.append)),
            heavy.job("fight", read=lambda: COOL, lock=self.lock),
        ):
            self.assertEqual(heavy.defer("rush", self.lock)["job"], "fight")
            heavy.defer("rush", self.lock)
            heavy.defer("workouts", self.lock)
            self.assertEqual(started, [])
        self.assertEqual(started, ["rush", "workouts"])
        self.assertEqual(heavy.waiting(self.lock), [])

    def test_a_note_left_by_a_job_that_died_is_cleared_by_the_next_run(self):
        self.lock.write_text(json.dumps({"job": "fight", "pid": os.getpid(), "started_at": "x"}))
        heavy.defer("rush", self.lock)
        self.lock.unlink()  # the heavy job was killed: nothing started rush
        self.assertIsNone(heavy.defer("rush", self.lock))
        self.assertEqual(heavy.waiting(self.lock), [])

    def test_a_job_that_cannot_be_started_does_not_fail_the_heavy_job(self):
        self.lock.write_text(json.dumps({"job": "fight", "pid": os.getpid(), "started_at": "x"}))
        heavy.defer("rush", self.lock)

        def broken(label):
            raise OSError("launchctl missing")

        self.assertEqual(heavy.catch_up(self.lock, start=broken), [])
        self.assertEqual(heavy.waiting(self.lock), [])

    def test_a_dead_holder_is_stale(self):
        self.lock.write_text(json.dumps({"job": "fight", "pid": 2**22 + 1, "started_at": "x"}))
        self.assertEqual(heavy.acquire("check", self.lock)["job"], "check")


class GuardTest(unittest.TestCase):
    def test_pauses_until_cool(self):
        temps = iter([45.0, 42.0, 35.0])
        slept = []
        guard = heavy.Guard(read=lambda: at(battery_c=next(temps)), sleep=slept.append,
                            max_wait=600, step=30)  # fmt: skip
        guard.check()
        self.assertEqual((slept, guard.paused_s), ([30, 30], 60))

    def test_stops_when_still_hot_at_max_wait(self):
        guard = heavy.Guard(read=lambda: at(battery_c=45.0), sleep=lambda s: None,
                            max_wait=60, step=30)  # fmt: skip
        with self.assertRaisesRegex(heavy.Overheated, "45.0°C > 40°C for 1 min"):
            guard.check()

    def test_a_watchdog_stop_raises_on_the_next_check(self):
        guard = heavy.Guard(read=lambda: COOL)
        guard.stop_reason = "memory pressure critical"
        with self.assertRaisesRegex(heavy.Overheated, "critical"):
            guard.check()


@mock.patch.dict(os.environ, {"CI": ""})
class JobTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock = Path(tmp.name) / "heavy.lock"
        for patcher in (
            mock.patch.object(heavy, "busy_processes", return_value=[]),
            mock.patch.object(heavy.workhours, "working", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_work_hours_refuse_all_but_check_unless_forced(self):
        with mock.patch.object(heavy.workhours, "working", return_value=True):
            with (
                self.assertRaisesRegex(heavy.Busy, "work hours"),
                heavy.job("fight", read=lambda: COOL, lock=self.lock),
            ):
                pass
            with heavy.job("check", read=lambda: COOL, lock=self.lock):
                self.assertEqual(heavy.holder(self.lock)["job"], "check")
            with heavy.job("fight", force="PJ said so", read=lambda: COOL, lock=self.lock):
                self.assertEqual(heavy.holder(self.lock)["job"], "fight")

    def test_a_waiting_job_starts_once_the_lock_is_free(self):
        heavy.acquire("fight", self.lock)
        naps = []

        def nap(seconds):
            naps.append(seconds)
            if len(naps) == 2:
                heavy.release(self.lock)

        code = heavy.run("check", ["true"], wait=600, sleep=nap, read=lambda: COOL, lock=self.lock)
        self.assertEqual((code, naps), (0, [heavy.WAIT_EVERY] * 2))
        self.assertIsNone(heavy.holder(self.lock))

    def test_a_wait_runs_out_and_work_hours_are_not_waited_out(self):
        heavy.acquire("fight", self.lock)
        with self.assertRaisesRegex(heavy.Busy, r"fight .* \(waited 0 min\)"):
            heavy.run("check", ["true"], wait=1e-9, read=lambda: COOL, lock=self.lock)
        with self.assertRaisesRegex(heavy.Busy, "fight") as refused:
            heavy.run("check", ["true"], read=lambda: COOL, lock=self.lock)
        self.assertNotIn("waited", str(refused.exception))
        heavy.release(self.lock)
        naps = []
        with (
            mock.patch.object(heavy.workhours, "working", return_value=True),
            self.assertRaises(heavy.Closed),
        ):
            heavy.run(
                "fight", ["true"], wait=600, sleep=naps.append, read=lambda: COOL, lock=self.lock
            )
        self.assertEqual(naps, [])

    def test_refuses_a_busy_machine_unless_forced(self):
        busy = heavy.job("fight", read=lambda: at(load_1=14.0), lock=self.lock)
        with self.assertRaisesRegex(heavy.Busy, "load 14.0"), busy:
            pass
        self.assertIsNone(heavy.holder(self.lock))
        with heavy.job("fight", force="PJ said so", read=lambda: at(load_1=14.0), lock=self.lock):
            self.assertEqual(heavy.holder(self.lock)["job"], "fight")
        self.assertIsNone(heavy.holder(self.lock))

    def test_watchdog_stops_on_critical_and_models_unload(self):
        reads = []

        def read():
            reads.append(1)
            return COOL if len(reads) == 1 else at(pressure="critical")

        stopped = []
        job = heavy.job("roll-keep", read=read, lock=self.lock, on_stop=stopped.append, every=0.01)
        with (
            mock.patch.object(heavy, "unload_models") as unload,
            self.assertRaises(heavy.Overheated),
            job as guard,
        ):
            for _ in range(500):
                guard.check()
                heavy.time.sleep(0.01)
        self.assertEqual(stopped, ["memory pressure critical"])
        unload.assert_called_once()
        self.assertIsNone(heavy.holder(self.lock))

    def test_ci_skips_the_lock(self):
        with (
            mock.patch.dict(os.environ, {"CI": "true"}),
            heavy.job("check", read=lambda: at(load_1=99.0), lock=self.lock),
        ):
            self.assertIsNone(heavy.holder(self.lock))


@mock.patch.dict(os.environ, {"CI": ""})
class WaitFreeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock = Path(tmp.name) / "heavy.lock"

    def wait(self, timeout=600, **kw):
        self.naps, self.said = [], []
        kw.setdefault("read", lambda: COOL)
        return heavy.wait_free(
            timeout, lock=self.lock, ps="", sleep=kw.pop("sleep", self.naps.append),
            out=self.said.append, **kw,
        )  # fmt: skip

    def test_free_after_two_clear_readings(self):
        self.assertEqual(self.wait(), "")
        self.assertEqual((self.naps, self.said), ([heavy.WAIT_EVERY], []))

    def test_waits_out_the_lock_then_a_busy_machine_and_says_each_once(self):
        heavy.acquire("fight", self.lock)
        readings = iter([at(pressure="warn"), at(pressure="warn"), COOL, COOL])
        naps = []

        def nap(seconds):
            naps.append(seconds)
            if len(naps) == 2:
                heavy.release(self.lock)

        self.assertEqual(self.wait(sleep=nap, read=lambda: next(readings)), "")
        self.assertEqual(len(naps), 5)
        self.assertEqual(len(self.said), 2)
        self.assertRegex(self.said[0], r"waiting: fight holds the lock \(pid \d+\)")
        self.assertEqual(self.said[1], "waiting: memory pressure warn")

    def test_says_what_still_blocks_when_the_wait_runs_out(self):
        heavy.acquire("fight", self.lock)
        self.assertRegex(self.wait(timeout=0), "fight holds the lock")
        self.assertEqual(self.naps, [])
        self.assertIsNotNone(heavy.holder(self.lock))  # waiting takes and frees nothing


class HistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock = Path(tmp.name) / "heavy.lock"
        for patcher in (
            mock.patch.object(heavy, "busy_processes", return_value=[]),
            mock.patch.object(heavy.workhours, "working", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def ends(self):
        lines = heavy.history_path(self.lock).read_text().splitlines()
        return [json.loads(line) for line in lines]

    def test_each_job_appends_its_outcome(self):
        with heavy.job("roll-keep", read=lambda: COOL, lock=self.lock, detail={"sample": 5}):
            self.assertEqual(heavy.holder(self.lock)["detail"], {"sample": 5})
        with (
            self.assertRaises(heavy.Overheated),
            mock.patch.object(heavy, "unload_models"),
            heavy.job("fight", read=lambda: COOL, lock=self.lock) as guard,
        ):
            guard.stop_reason = "swap grew 3000 MB"
            guard.check()
        ends = self.ends()
        self.assertEqual([e["outcome"] for e in ends], ["done", "stopped: swap grew 3000 MB"])
        self.assertEqual(ends[0]["swap_start"], COOL["swap_mb"])
        self.assertIn("ended_at", ends[0])


class LoadedModelsTest(unittest.TestCase):
    def test_ollama_down_is_no_models(self):
        with mock.patch.object(heavy.config, "OLLAMA", "http://127.0.0.1:9"):
            self.assertEqual(heavy.loaded_models(), [])
