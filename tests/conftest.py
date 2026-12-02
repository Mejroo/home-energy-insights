"""Společné nastavení testů."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Povolí načtení integrace z custom_components."""
    yield
