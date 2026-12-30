"""Concurrency tests for the OS-level single-instance lock."""

import ast
import multiprocessing
from pathlib import Path

from modules.instance_lock import SingleInstanceLock


ROOT = Path(__file__).resolve().parents[1]


def _lock_worker(path, barrier, release_event, results):
    lock = SingleInstanceLock(path)
    barrier.wait(timeout=15)
    acquired = lock.acquire()
    results.put(acquired)
    if acquired:
        release_event.wait(timeout=15)
        lock.release()


def test_two_concurrent_processes_cannot_both_acquire_instance_lock(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    path = str(tmp_path / "aegis.instance.lock")
    barrier = ctx.Barrier(3)
    release_event = ctx.Event()
    results = ctx.Queue()
    workers = [
        ctx.Process(target=_lock_worker, args=(path, barrier, release_event, results))
        for _ in range(2)
    ]
    for worker in workers:
        worker.start()
    barrier.wait(timeout=15)
    outcomes = [results.get(timeout=15), results.get(timeout=15)]
    assert sorted(outcomes) == [False, True]
    release_event.set()
    for worker in workers:
        worker.join(timeout=15)
        assert worker.exitcode == 0
    assert Path(path).exists()


def test_lock_can_be_reacquired_after_owner_releases(tmp_path):
    path = tmp_path / "aegis.instance.lock"
    first = SingleInstanceLock(path)
    second = SingleInstanceLock(path)
    assert first.acquire() is True
    first.release()
    assert second.acquire() is True
    second.release()


def test_startup_acquires_lock_before_environment_checks_and_releases_in_finally():
    source = (ROOT / "start_aegis.py").read_text(encoding="utf-8")
    main = ast.parse(source)
    entry = next(node for node in main.body if isinstance(node, ast.FunctionDef) and node.name == "main")
    calls = [
        node.func.attr
        for node in ast.walk(entry)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    ]
    acquire = next(
        node for node in ast.walk(entry)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "acquire"
    )
    checks = [
        node for node in ast.walk(entry)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "check_environment"
    ]
    assert checks
    assert acquire.lineno < checks[0].lineno
    assert "instance_lock.release()" in source
    assert any(isinstance(node, ast.Try) and node.finalbody for node in ast.walk(entry))
