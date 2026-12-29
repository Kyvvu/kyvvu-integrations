"""A client keeps the task of a paused run open under the key of its conversation."""
import pytest

from kyvvu import Kyvvu, KyvvuConfigError


@pytest.fixture
def kv():
    client = Kyvvu(agent_id="paused", api_key="", log_location="none", policies=[])
    yield client
    client.runner.stop()


def test_a_paused_task_stays_open_and_is_returned_once(kv):
    task_id = kv.start_task()
    kv.pause_task("thread-1", task_id)

    assert kv.current_task_id is None
    assert task_id in kv.active_task_ids
    assert kv.take_paused_task("thread-1") == task_id
    assert kv.take_paused_task("thread-1") is None
    kv.resume_task(task_id)
    kv.end_task()


def test_two_keys_keep_their_own_task(kv):
    first = kv.start_task()
    kv.pause_task("a", first)
    second = kv.start_task()
    kv.pause_task("b", second)

    assert (kv.take_paused_task("b"), kv.take_paused_task("a")) == (second, first)
    for task_id in (first, second):
        kv.end_task(task_id=task_id)


def test_the_link_goes_when_the_task_closes(kv):
    task_id = kv.start_task()
    kv.pause_task("thread-1", task_id)
    kv.end_task(task_id=task_id)

    assert kv._paused_tasks == {}
    assert kv.take_paused_task("thread-1") is None


def test_the_link_goes_when_the_task_expires(kv, monkeypatch):
    task_id = kv.start_task()
    kv.pause_task("thread-1", task_id)
    monkeypatch.setattr(kv.runner, "is_task_open", lambda _: False)

    assert kv.take_paused_task("thread-1") is None
    assert kv._paused_tasks == {}


def test_only_an_open_task_can_pause(kv):
    task_id = kv.start_task()
    kv.end_task(task_id=task_id)
    with pytest.raises(KyvvuConfigError):
        kv.pause_task("thread-1", task_id)


def test_another_client_does_not_have_the_task(kv):
    task_id = kv.start_task()
    kv.pause_task("thread-1", task_id)
    other = Kyvvu(agent_id="paused", api_key="", log_location="none", policies=[])
    try:
        assert other.take_paused_task("thread-1") is None
    finally:
        other.runner.stop()
        kv.end_task(task_id=task_id)
