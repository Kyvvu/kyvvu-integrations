"""Test KyvvuBlockedError propagation from on_llm_start."""
from __future__ import annotations
from .conftest import run_id

import pytest
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_engine.schemas import Action, EvalResult, PolicyResult


def test_blocked_llm_propagates(handler):
    """Engine returns block on on_llm_start — KyvvuBlockedError propagates."""
    root = run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=root, parent_run_id=None,
    )

    # Make evaluate raise for the LLM step
    handler.kv.runner.evaluate.side_effect = [
        None,  # already called for task.start — this won't be used
        KyvvuBlockedError(
            EvalResult(
                action=Action.block, risk_score=1.0,
                policies=[PolicyResult(
                    policy_id=1, name="block-llm", severity="critical",
                    violated=True,
                )],
            ),
            step_name="llm",
        ),
    ]
    # Reset side_effect to only trigger on next evaluate call
    handler.kv.runner.evaluate.side_effect = KyvvuBlockedError(
        EvalResult(
            action=Action.block, risk_score=1.0,
            policies=[PolicyResult(
                policy_id=1, name="block-llm", severity="critical",
                violated=True,
            )],
        ),
        step_name="llm",
    )

    llm_run = run_id()
    with pytest.raises(KyvvuBlockedError):
        handler.on_llm_start(
            serialized={"name": "gpt-4o"}, prompts=["blocked prompt"],
            run_id=llm_run, parent_run_id=root,
        )


# -- A block raised where the framework will not call on_chain_error ----------


def _block_step_named(handler, name: str):
    """Make the runner block only the step called *name*; return nothing else."""
    from kyvvu_engine.schemas import Action, EvalResult

    def evaluate(behavior, context):
        if behavior.step_name == name:
            raise KyvvuBlockedError(
                EvalResult(
                    action=Action.block, risk_score=1.0,
                    policies=[PolicyResult(
                        policy_id=1, name="block", severity="critical", violated=True,
                    )],
                ),
                step_name=name,
            )
        return EvalResult(action=Action.allow, risk_score=0.0)

    handler.kv.runner.evaluate.side_effect = evaluate


def _recorded_types(handler) -> list[str]:
    return [c.args[0].kind.value for c in handler.kv.runner.record.call_args_list]


def test_block_on_first_message_closes_the_task(handler):
    """on_chain_start raises, so LangChain never calls on_chain_error: the handler closes."""
    _block_step_named(handler, "user_input")
    root = run_id()

    with pytest.raises(KyvvuBlockedError):
        handler.on_chain_start(
            serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None,
        )

    assert str(root) not in handler.kv._active_tasks
    handler.kv.runner.end_task.assert_called_once_with(str(root))
    # The blocked step.message is recorded by the engine inside evaluate()
    # (D1); this mock runner does not, and the handler must not.
    assert _recorded_types(handler) == ["task.start", "task.error"]


def test_block_on_first_message_leaves_the_handler_reusable(handler):
    """The next run on the same handler starts a fresh task rather than refusing."""
    _block_step_named(handler, "user_input")
    with pytest.raises(KyvvuBlockedError):
        handler.on_chain_start(
            serialized={"name": "Agent"}, inputs={}, run_id=run_id(), parent_run_id=None,
        )

    handler.kv.runner.evaluate.side_effect = None
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    second = run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={}, run_id=second, parent_run_id=None,
    )

    assert str(second) in handler.kv._active_tasks


def test_block_on_final_message_closes_the_task(handler):
    """The root has already finished, so on_chain_error will not follow."""
    root = run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None,
    )
    _block_step_named(handler, "agent_response")

    with pytest.raises(KyvvuBlockedError):
        handler.on_chain_end(outputs={"output": "x"}, run_id=root, parent_run_id=None)

    assert str(root) not in handler.kv._active_tasks
    handler.kv.runner.end_task.assert_called_once_with(str(root))
    assert _recorded_types(handler)[-1] == "task.error"


def test_block_in_a_child_step_is_closed_once_by_the_error_callback(handler):
    """A mid-run block still leaves the task to on_chain_error, and closes it once."""
    root = run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None,
    )
    _block_step_named(handler, "danger")
    with pytest.raises(KyvvuBlockedError):
        handler.on_tool_start(
            serialized={"name": "danger"}, input_str="x", run_id=run_id(), parent_run_id=root,
        )
    assert str(root) in handler.kv._active_tasks

    handler.on_chain_error(KyvvuBlockedError(
        EvalResult(action=Action.block, risk_score=1.0), step_name="danger",
    ), run_id=root, parent_run_id=None)

    assert str(root) not in handler.kv._active_tasks
    handler.kv.runner.end_task.assert_called_once_with(str(root))
