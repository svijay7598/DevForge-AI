"""Every task module must be named to the worker.

taskiq imports the broker module and nothing else, so a ``@broker.task``
living in a module the worker was never told to import is simply absent: the
API enqueues it, Redis accepts it, the worker logs ``task ... is not found``
once at WARNING, and the run sits at ``queued`` for ever.

That is exactly how ``requirements.extract`` failed the first time it was
driven in a browser -- the whole backend suite was green, because the suite
calls the task function directly. The failure lives in the gap between the
code and the deployment, so the test has to look at the deployment.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
import yaml

BACKEND = Path(__file__).resolve().parents[2]
WORKERS = BACKEND / "app" / "workers"
COMPOSE = BACKEND.parent / "docker-compose.yml"


def _declares_a_task(path: Path) -> bool:
    """Does this module register anything with ``@broker.task``?"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        for decorator in node.decorator_list:
            call = decorator.func if isinstance(decorator, ast.Call) else decorator
            if isinstance(call, ast.Attribute) and call.attr == "task":
                return True
    return False


def task_modules() -> set[str]:
    """Dotted names of every worker module that declares a task."""
    return {
        f"app.workers.{path.stem}"
        for path in sorted(WORKERS.glob("*.py"))
        if path.stem not in {"__init__", "broker"} and _declares_a_task(path)
    }


def worker_command() -> list[str]:
    service = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["worker"]
    command = service["command"]
    # Compose accepts a list or a string; only the list form is used here,
    # but reading both keeps the test honest if that ever changes.
    return command if isinstance(command, list) else json.loads(command)


@pytest.mark.skipif(not COMPOSE.exists(), reason="compose file is outside this checkout")
class TestWorkerRegistration:
    def test_every_task_module_is_passed_to_the_worker(self) -> None:
        missing = task_modules() - set(worker_command())

        assert not missing, (
            f"{sorted(missing)} declare broker tasks but the worker is never told "
            "to import them, so enqueuing one would strand the job for ever. "
            "Add them to the worker command in docker-compose.yml."
        )

    def test_the_known_task_modules_are_all_present(self) -> None:
        """Pins the set that exists, so deleting the glob cannot pass vacuously."""
        assert task_modules() == {
            "app.workers.document_tasks",
            "app.workers.requirement_tasks",
            "app.workers.analysis_tasks",
        }

    def test_the_worker_is_told_about_its_broker(self) -> None:
        assert "app.workers.broker:broker" in worker_command()
