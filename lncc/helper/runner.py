"""Command execution abstraction used by privileged operations.

The real runner never uses a shell.  Tests inject a fake runner so no system
state is touched.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass
class CommandResult:
    argv: list[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class CommandError(RuntimeError):
    def __init__(self, argv: Sequence[str], result: CommandResult):
        self.argv = list(argv)
        self.result = result
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        message = detail[-1] if detail else f"command exited with {result.returncode}"
        super().__init__(f"{' '.join(argv)}: {message}")


class SubprocessRunner:
    def run(self, argv: Sequence[str], *, input: str | None = None,
            timeout: float | None = 30.0, env: dict[str, str] | None = None) -> CommandResult:
        argv = list(argv)
        try:
            proc = subprocess.run(
                argv, input=input, capture_output=True, text=True,
                timeout=timeout, check=False, env=env,
            )
            return CommandResult(argv, proc.returncode, proc.stdout, proc.stderr)
        except FileNotFoundError:
            return CommandResult(argv, 127, "", f"command not found: {argv[0]}")
        except subprocess.TimeoutExpired:
            return CommandResult(argv, 124, "", f"timeout after {timeout}s")

    def run_checked(self, argv: Sequence[str], **kwargs) -> CommandResult:
        result = self.run(argv, **kwargs)
        if not result.ok:
            raise CommandError(argv, result)
        return result


class FakeRunner:
    """Test double: records commands and returns queued/static responses."""

    def __init__(self, responses: dict[tuple[str, ...], CommandResult] | None = None):
        self.calls: list[dict] = []
        self.responses = responses or {}

    def run(self, argv: Sequence[str], *, input: str | None = None,
            timeout: float | None = 30.0, env: dict[str, str] | None = None) -> CommandResult:
        argv = list(argv)
        self.calls.append({"argv": argv, "input": input, "env": env})
        key = tuple(argv)
        if key in self.responses:
            base = self.responses[key]
            return CommandResult(argv, base.returncode, base.stdout, base.stderr)
        # Match by command name only (first element) as fallback.
        for k, v in self.responses.items():
            if k and k[0] == argv[0]:
                return CommandResult(argv, v.returncode, v.stdout, v.stderr)
        return CommandResult(argv, 0, "", "")
