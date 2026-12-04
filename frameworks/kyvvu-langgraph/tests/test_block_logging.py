"""A blocked tool is expected enforcement, with no callback warning."""
import logging
import runpy
from pathlib import Path


def test_offline_block_is_not_logged_as_callback_error(caplog):
    example = Path(__file__).resolve().parents[1] / 'examples/offline.py'
    with caplog.at_level(logging.WARNING):
        assert runpy.run_path(str(example))['run']() == ['read_record']
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]
