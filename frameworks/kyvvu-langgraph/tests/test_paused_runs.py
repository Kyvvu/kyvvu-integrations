"""A run that pauses with ``interrupt()`` continues in the same task when it resumes."""
import pytest
from kyvvu_integration_tests import paused_runs as checks

GRAPH = True
modes = pytest.mark.parametrize("mode", checks.MODES)
HOWS = ("langgraph handler",)


@modes
@pytest.mark.parametrize("approved", [True, False], ids=["approved", "rejected"])
def test_a_policy_sees_the_steps_from_before_the_pause(mode, approved):
    checks.check_policy_sees_the_steps_before_the_pause(GRAPH, mode, approved)


@modes
@pytest.mark.parametrize("ask", ["approval", "interrupt", "subgraph", "tool"])
def test_a_paused_run_is_one_task(mode, ask, caplog):
    checks.check_one_task_for_a_paused_run(GRAPH, mode, ask, caplog=caplog)


@modes
def test_a_new_handler_with_the_same_client_continues_the_task(mode):
    checks.check_one_task_for_a_paused_run(GRAPH, mode, fresh_handler=True)


@modes
@pytest.mark.parametrize("gone", ["other client", "expired"])
def test_a_resume_without_the_task_is_refused(mode, gone):
    checks.check_resume_without_the_task_is_refused(GRAPH, mode, gone)


@modes
def test_two_paused_threads_keep_their_own_task(mode):
    checks.check_two_paused_threads_keep_their_own_task(GRAPH, mode)


@modes
def test_a_new_question_closes_the_paused_task(mode):
    checks.check_a_new_question_closes_the_paused_task(GRAPH, mode)


@modes
def test_none_continues_a_task_paused_by_interrupt(mode):
    checks.check_none_continues_a_task_paused_by_interrupt(GRAPH, mode)


@modes
@pytest.mark.parametrize("pause", ["interrupt_before", "interrupt_after", "error"])
def test_none_without_a_paused_task_starts_a_new_task_and_warns(mode, pause, caplog):
    checks.check_none_without_a_paused_task_warns(GRAPH, mode, pause, caplog)


# -- on_block="ask" --------------------------------------------------------------

how = pytest.mark.parametrize("how", HOWS)


@modes
@how
def test_ask_an_approved_call_runs_once(mode, how):
    checks.check_ask_approved_call_runs_once(how, mode)


@modes
@how
def test_ask_a_rejected_call_does_not_run(mode, how):
    checks.check_ask_rejected_call_does_not_run(how, mode)


@modes
@how
@pytest.mark.parametrize("approved", ["a", "b", "neither"])
def test_ask_two_calls_in_one_turn_get_their_own_answer(mode, how, approved):
    checks.check_ask_two_calls_get_their_own_answer(how, mode, approved)


@modes
@how
def test_ask_without_a_checkpointer_blocks_and_says_why(mode, how):
    checks.check_ask_without_a_checkpointer(how, mode)


@modes
@how
@pytest.mark.parametrize("approved", [True, False], ids=["approved", "rejected"])
def test_ask_a_policy_sees_the_steps_from_before_the_pause(mode, how, approved):
    checks.check_ask_keeps_the_steps_before_the_pause(how, mode, approved)


@modes
@how
def test_ask_one_answer_for_two_waiting_calls_keeps_one_gate_per_call(mode, how):
    checks.check_ask_one_of_two_answers(how, mode)


# -- A pause that does not pause the task, and what a handler keeps --------------

sync_and_async = pytest.mark.parametrize("mode", ["invoke", "ainvoke"])


@sync_and_async
@pytest.mark.parametrize("outer", ["agent", "wrapper"])
def test_a_pause_of_an_inner_graph_does_not_pause_the_task(mode, outer):
    checks.check_inner_pause_does_not_pause_the_task(GRAPH, mode, outer)


@sync_and_async
@pytest.mark.parametrize("approved", [True, False], ids=["approved", "rejected"])
@pytest.mark.parametrize("ask", ["on_block", "approval"])
def test_a_new_handler_for_each_call_keeps_one_gate_for_the_call(mode, approved, ask):
    checks.check_new_handler_for_each_call_keeps_one_gate(GRAPH, mode, approved, ask)


@sync_and_async
def test_a_resume_of_a_nested_graph_is_a_new_task_and_warns(mode, caplog):
    checks.check_nested_resume_warns(GRAPH, mode, caplog)


@sync_and_async
def test_a_blocked_start_leaves_nothing_in_the_handler(mode):
    checks.check_blocked_start_leaves_nothing(GRAPH, mode)


@sync_and_async
def test_a_subclass_of_the_interrupt_pauses_the_task(mode):
    checks.check_subclass_of_the_interrupt_pauses(GRAPH, mode)


# -- The gate that KyvvuLangGraphHandler records for an interrupt -----------------


@sync_and_async
@pytest.mark.parametrize("how", ["on_block", "approval", "approval in subgraph"])
def test_kyvvu_s_own_question_is_one_gate_for_the_call(mode, how):
    checks.check_own_question_records_no_interrupt_gate(how, mode)


@sync_and_async
def test_another_interrupt_keeps_its_gate(mode):
    checks.check_other_interrupt_keeps_its_gate(mode)
