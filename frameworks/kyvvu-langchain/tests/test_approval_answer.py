"""Public approval answer validation without a LangGraph runtime."""
import pytest


@pytest.mark.parametrize('value', ['native question', {}, {'kind': 'other', 'kyvvu_approval': 'abc'},
                                   {'kind': 'kyvvu.approval', 'kyvvu_approval': ''}])
def test_refuses_unrelated_interrupt(value):
    from kyvvu_langchain import approval_answer

    with pytest.raises(ValueError, match='approval interrupt'):
        approval_answer(value, True)


@pytest.mark.parametrize('approved', [1, 'yes', None])
def test_requires_explicit_boolean(approved):
    from kyvvu_langchain import approval_answer

    with pytest.raises(ValueError, match='boolean'):
        approval_answer({'kind': 'kyvvu.approval', 'kyvvu_approval': 'abc'}, approved)
