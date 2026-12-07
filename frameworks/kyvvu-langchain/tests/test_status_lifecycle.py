"""Two real host runs and two threads must own four complete engine tasks."""
from kyvvu_integration_tests.lifecycle import check_framework_tasks


def test_real_host_task_isolation():
    check_framework_tasks(graph=False)
