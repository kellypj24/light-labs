import io
import tempfile
import unittest
from pathlib import Path

from light_labs import services

PRINT = {
    "com.pjkelly.light-labs.workouts": (
        "gui/501/com.pjkelly.light-labs.workouts = {\n\tstate = running\n\truns = 44\n"
        "\tpid = 100\n\tendpoints = {\n\t\tstate = active\n\t}\n}\n"
    ),
    "com.pjkelly.light-labs.rush": (
        "gui/501/com.pjkelly.light-labs.rush = {\n\tstate = not running\n\truns = 610\n"
        "\tlast exit code = 0\n}\n"
    ),
    "com.pjkelly.light-labs.ollama": (
        "x = {\n\tstate = running\n\truns = 1\n\tpid = 300\n\tlast exit code = (never exited)\n}\n"
    ),
}
LSOF = (
    "p101\nf3\nn127.0.0.1:8788\np300\nf4\nn127.0.0.1:11434\nf5\nn[::1]:11434\np999\nf9\nn*:7000\n"
)
PS = "100 1\n101 100\n300 1\n999 1\n"
SERVE = (
    "http://mac:8080 (tailnet only)\nhttp://mac.tail1.ts.net:8080 (tailnet only)\n"
    "|-- / proxy http://127.0.0.1:8788\n"
)


class ServicesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.agents = Path(tmp.name)
        for label in [*PRINT, "com.pjkelly.light-labs.brief", "com.google.keystone.agent"]:
            (self.agents / f"{label}.plist").write_text("")
        self.codes = {"http://127.0.0.1:8788/": 403, "http://127.0.0.1:11434/": 200,
                      "http://mac.tail1.ts.net:8080": 200}  # fmt: skip

    def run_(self, *cmd):
        if cmd[0] == "launchctl":
            return PRINT.get(cmd[2].split("/")[-1], "")
        return {"lsof": LSOF, "ps": PS, "tailscale": SERVE}[cmd[0]]

    def take(self):
        return services.snapshot(run=self.run_, probe=self.codes.get, agents=self.agents)

    def text(self, **kw):
        out = io.StringIO()
        models = lambda: [{"name": "qwen2.5:14b", "size_gb": 9.0}]
        ok = services.status(out=out, take=self.take, models=models, sleep=lambda s: None, **kw)
        return ok, out.getvalue().splitlines()

    def test_one_line_per_job_of_ours(self):
        ok, lines = self.text()
        self.assertTrue(ok)
        ollama = "ollama   running  pid 300  last exit (never exited)  runs 1  :11434 200"
        self.assertEqual(lines, [
            "brief    paused (not loaded)",
            f"{ollama}  loaded: qwen2.5:14b 9.0 GB",
            "rush     not running  last exit 0  runs 610",
            "workouts running  pid 100  runs 44  :8788 403  http://mac.tail1.ts.net:8080 200",
        ])  # fmt: skip

    def test_a_port_held_by_a_child_is_the_jobs_and_a_dead_one_says_so(self):
        del self.codes["http://127.0.0.1:8788/"]
        workouts = next(j for j in self.take() if j["label"].endswith("workouts"))
        self.assertEqual([p["port"] for p in workouts["ports"]], [8788])
        self.assertFalse(services.up(workouts))
        self.assertIn(":8788 no answer", services.line(workouts))

    def test_wait_holds_until_the_job_answers(self):
        naps = []

        def nap(seconds):
            naps.append(seconds)
            if len(naps) == 2:
                self.codes["http://127.0.0.1:8788/"] = 200

        self.codes["http://127.0.0.1:8788/"] = 502
        out = io.StringIO()
        ok = services.status(wait="workouts", out=out, take=self.take, models=list, sleep=nap)
        self.assertTrue(ok)
        self.assertEqual(naps, [services.WAIT_EVERY] * 2)
        self.assertIn(":8788 200", out.getvalue())

    def test_wait_that_runs_out_or_names_no_job_fails(self):
        ok, lines = self.text(wait="rush", timeout=0)
        self.assertFalse(ok)
        self.assertEqual(lines[-1], "rush is not up after 0 s")
        ok, lines = self.text(wait="nope", timeout=0)
        self.assertFalse(ok)
        self.assertEqual(lines[-1], "no job named nope: brief, ollama, rush, workouts")
