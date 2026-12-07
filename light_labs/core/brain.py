"""Model backends. Every brain has `think(system, user) -> str` and records stats in `last`.

Specs, as used in dln.json and evals/contestants.yaml:
    ollama:<tag>     local model via Ollama's chat API
    claude:<model>   cloud model via the Claude Code CLI (`claude -p`)
    mock             deterministic, no model: for CI and wiring tests
"""

import json
import math
import os
import re
import subprocess
import tempfile
import time
import urllib.request

from light_labs import config
from light_labs.core import gate


class Brain:
    """Local model via Ollama."""

    def __init__(self, model, base=config.OLLAMA, timeout=300):
        self.base = base.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.last = {}

    def _chat(self, system, user, options, **extra):
        body = {
            "model": self.model,
            "stream": False,
            "options": options,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            **extra,
        }
        req = urllib.request.Request(
            f"{self.base}/api/chat",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        start = time.monotonic()
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode(), strict=False)
        self.last = {
            "latency_s": round(time.monotonic() - start, 3),
            "input_tokens": data.get("prompt_eval_count"),
            "output_tokens": data.get("eval_count"),
            "cost_usd": 0.0,
        }
        return data

    def unload(self):
        """Free the model's memory now instead of after Ollama's 5-minute keep-alive.
        Never raises: Ollama being down means nothing is loaded."""
        req = urllib.request.Request(
            f"{self.base}/api/generate",
            data=json.dumps({"model": self.model, "keep_alive": 0}).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(req, timeout=30).close()
        except OSError:
            pass

    def think(self, system, user, temperature=0.7, num_ctx=None):
        """`num_ctx` sets the context window; Ollama silently truncates a prompt past it."""
        options = {"temperature": temperature}
        if num_ctx:
            options["num_ctx"] = num_ctx
        return self._chat(system, user, options)["message"]["content"].strip()

    def choose(self, system, user, choices, num_ctx=None):
        """{choice: probability} for a one-word answer, read from the first token's
        probabilities instead of sampled: deterministic, and the spread is the confidence."""
        options = {"temperature": 0, "num_predict": 1}
        if num_ctx:
            options["num_ctx"] = num_ctx
        data = self._chat(system, user, options, logprobs=True, top_logprobs=20)
        top = (data.get("logprobs") or [{}])[0].get("top_logprobs", [])
        return choice_probs(top, choices)


def choice_probs(top_logprobs, choices):
    """Spread the first token's probability mass over the choices it begins (case and
    surrounding space ignored), normalised over the choices; uniform if none matched."""
    mass = dict.fromkeys(choices, 0.0)
    for entry in top_logprobs:
        token = entry["token"].strip().lower()
        if not token:
            continue
        hits = [c for c in choices if c.lower().startswith(token)]
        if len(hits) == 1:  # a token that begins two choices says nothing between them
            mass[hits[0]] += math.exp(entry["logprob"])
    total = sum(mass.values())
    if not total:
        return {c: 1 / len(choices) for c in choices}
    return {c: m / total for c, m in mass.items()}


def _failure(proc):
    """Why `claude -p` exited non-zero. With `--output-format json` the reason (an expired
    login, a usage limit) is the `result` on stdout and stderr is empty."""
    if proc.stderr.strip():
        return proc.stderr.strip()
    try:
        return str(json.loads(proc.stdout, strict=False).get("result") or "").strip()
    except (ValueError, AttributeError):
        return proc.stdout.strip() or f"exit {proc.returncode}"


class ClaudeCLI:
    """Cloud model through `claude -p`: one turn, no tools, run from an empty directory.

    With `tools` (e.g. "Read,Grep,Glob") and `cwd`, it may use those tools, allowed
    without prompting, in that directory instead: read-only access to a repo.

    Isolated either way, so the baseline is the model, not the user's setup: with
    ANTHROPIC_API_KEY set it runs `--bare` (billed to the key); without one it uses the
    logged-in subscription with `--setting-sources project` from an empty directory, which
    skips the user's settings, hooks (no Stop chime per call) and ~/.claude/CLAUDE.md.

    Every call passes the sensitivity gate (`gate.check`) under its `source` first.
    """

    def __init__(self, model, *, source, timeout=300, tools="", cwd=None):
        gate.carries(source)  # an unknown source fails here, not on the first call
        self.model = model
        self.source = source
        self.timeout = timeout
        self.tools, self.cwd = tools, cwd
        self.last = {}

    def think(self, system, user, temperature=None, num_ctx=None):
        verdict = gate.check(self.source, system, user, self.tools, self.cwd)
        isolated = bool(os.environ.get("ANTHROPIC_API_KEY"))  # else: subscription
        cmd = [
            "claude",
            "-p",
            "--model",
            self.model,
            "--output-format",
            "json",
            "--system-prompt",
            system,
            "--tools",
            self.tools,
            "--no-session-persistence",
            "--strict-mcp-config",
        ]
        cmd += ["--bare"] if isolated else ["--setting-sources", "project"]
        if self.tools:
            cmd += [f"--allowedTools={self.tools}"]  # variadic: a bare value eats the prompt
        if verdict.disallowed:
            cmd += [f"--disallowedTools={','.join(verdict.disallowed)}"]
        start = time.monotonic()
        with tempfile.TemporaryDirectory() as empty:
            proc = subprocess.run(
                cmd + [user],
                cwd=self.cwd or empty,
                # `claude -p` reads its stdin into the prompt: never the caller's.
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        if proc.returncode != 0:
            raise RuntimeError(f"claude -p failed: {_failure(proc)[:300]}")
        data = json.loads(proc.stdout, strict=False)
        usage = data.get("usage") or {}
        self.last = {
            "latency_s": round(time.monotonic() - start, 3),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "cost_usd": data.get("total_cost_usd"),
            "isolated": True,
        }
        if data.get("is_error"):
            raise RuntimeError(f"claude -p error: {data.get('result')}")
        return (data.get("result") or "").strip()


class Mock:
    """No model. Escalates when the message asks for work, otherwise a short reply."""

    WORK = re.compile(
        r"\b(write|review|benchmark|build|script|analy[sz]e|fix|code)\b", re.IGNORECASE
    )

    def __init__(self, model="mock"):
        self.model = model
        self.last = {}

    def think(self, system, user, temperature=None, num_ctx=None):
        message = user.split("<message>")[-1].split("</message>")[0]
        self.last = {"latency_s": 0.0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
        if self.WORK.search(message):
            # Quotes the message, so the escalation passes Rush's grounding check.
            ask = message.strip().removeprefix("Message:").strip().strip('"')[:80]
            return f"ESCALATE: mock: {ask}\nPassed to Auto; PJ will follow up."
        return "Thanks, good to hear from you."


def brain_for(spec, source=None, **kwargs):
    """A brain for `spec`. A `claude:` spec needs the gate `source` of its caller."""
    kind, _, model = spec.partition(":")
    if kind == "ollama" and model:
        return Brain(model, **kwargs)
    if kind == "claude" and model:
        if not source:
            raise ValueError(f"{spec}: a claude brain needs a gate source")
        return ClaudeCLI(model, source=source, **kwargs)
    if spec == "mock":
        return Mock()
    raise ValueError(f"unknown brain spec {spec!r} (want ollama:<tag>, claude:<model>, mock)")
