"""CrewAI listener for Kyvvu."""

from .crewai import KyvvuCrewAIListener
from kyvvu_crewai.__version__ import __version__
from kyvvu import register_client

# Names this package on every request to the platform (#791), after the SDK
# (when there is one) has registered itself, so the integration wins.
register_client("kyvvu-crewai", __version__)

__all__ = ["KyvvuCrewAIListener", "__version__"]
