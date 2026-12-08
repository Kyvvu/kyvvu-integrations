"""CrewAI listener for Kyvvu."""

from .crewai import KyvvuCrewAIListener
from kyvvu_crewai.__version__ import __version__
from kyvvu_crewai._registration import register_client

# Names this package on every request to the platform, after the decorator integration
# (when there is one) has registered itself, so the integration wins.
register_client()

__all__ = ["KyvvuCrewAIListener", "__version__"]
