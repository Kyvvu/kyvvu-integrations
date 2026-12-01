"""Boundary checks reject direct platform IO and engines in hook processes."""
from pathlib import Path

import pytest

from kyvvu_integration_tests.architecture import check_platform_boundary, check_framework_boundary, check_hook_boundary


def test_platform_transport_is_engine_owned(tmp_path: Path) -> None:
    source = tmp_path / 'mapper.py'
    source.write_text('from httpx import Client\n')
    with pytest.raises(AssertionError, match='step 8.*httpx'):
        check_platform_boundary(tmp_path)
    source.write_text('route = "/api/v1/traces"\n')
    with pytest.raises(AssertionError, match='step 8.*endpoint'):
        check_platform_boundary(tmp_path)
    source.write_text('from kyvvu_engine import PlatformClient\n')
    check_platform_boundary(tmp_path)


def test_framework_cannot_start_process_or_connect_socket(tmp_path: Path) -> None:
    source = tmp_path / 'mapper.py'
    source.write_text('import subprocess\nsubprocess.Popen(["serve"])\n')
    with pytest.raises(AssertionError, match='step 9.*process'):
        check_framework_boundary(tmp_path, ['kyvvu-engine>=2,<3'])
    source.write_text('from socket import socket as open_socket\nopen_socket()\n')
    with pytest.raises(AssertionError, match='step 9.*socket'):
        check_framework_boundary(tmp_path, [])
    source.write_text('from kyvvu_engine import KyvvuRunner\n')
    with pytest.raises(AssertionError, match='step 9.*serve'):
        check_framework_boundary(tmp_path, ['kyvvu-engine[serve]>=2,<3'])


def test_transitive_hook_import_cannot_construct_engine_or_hold_state(tmp_path: Path) -> None:
    (tmp_path / 'hooks.py').write_text('from sample import evaluation\n')
    (tmp_path / 'evaluation.py').write_text('from kyvvu_engine import KyvvuRunner\nrunner = KyvvuRunner()\n')
    with pytest.raises(AssertionError, match='step 9.*KyvvuRunner'):
        check_hook_boundary(tmp_path, 'sample', ['hooks'])
    (tmp_path / 'evaluation.py').write_text('from sample import session\n')
    (tmp_path / 'session.py').write_text('task_state = {}\n')
    with pytest.raises(AssertionError, match='step 9.*state'):
        check_hook_boundary(tmp_path, 'sample', ['hooks'])


def test_aliased_engine_builder_and_relative_hook_import_are_checked(tmp_path: Path) -> None:
    (tmp_path / 'hooks.py').write_text('from . import evaluation\n')
    (tmp_path / 'evaluation.py').write_text(
        'from kyvvu_engine import KyvvuRunner as Runner\ndef build():\n    return Runner()\n'
    )
    with pytest.raises(AssertionError, match='step 9.*KyvvuRunner'):
        check_hook_boundary(tmp_path, 'sample', ['hooks'])


def test_stdlib_transport_and_process_aliases_are_checked(tmp_path: Path) -> None:
    source = tmp_path / 'capture.py'
    source.write_text('from urllib import request\n')
    with pytest.raises(AssertionError, match='step 8.*urllib.request'):
        check_platform_boundary(tmp_path)
    source.write_text('from os import system as run\nrun("serve")\n')
    with pytest.raises(AssertionError, match='step 9.*process'):
        check_framework_boundary(tmp_path, [])


def test_hook_cannot_build_engine_through_a_factory_in_a_subpackage(tmp_path: Path) -> None:
    (tmp_path / 'hooks.py').write_text('from sample import backend\n')
    backend = tmp_path / 'backend'
    backend.mkdir()
    (backend / '__init__.py').write_text('from kyvvu_engine import KyvvuRunner as Runner\napp = Runner.create_app()\n')
    with pytest.raises(AssertionError, match='step 9.*KyvvuRunner.create_app'):
        check_hook_boundary(tmp_path, 'sample', ['hooks'])
