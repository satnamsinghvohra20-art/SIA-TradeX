"""Public convenience exports; network adapters are lazy."""
from importlib import import_module
from .confluence import ConfluenceStrategy, confluence_strategy
from .indicators import Indicators
from .regime import MarketRegimeDetector

_EXPORTS = {'Indicators': 'indicators', 'MarketRegimeDetector': 'regime', 'ConfluenceStrategy': 'confluence', 'confluence_strategy': 'confluence', 'MicrostructureAlpha': 'microstructure', 'microstructure_alpha': 'microstructure'}
__all__ = list(_EXPORTS)

def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(name)
    module = import_module("." + _EXPORTS[name], __name__)
    # Cache all public symbols from this module, including singleton aliases.
    for public, source in _EXPORTS.items():
        if source == _EXPORTS[name]:
            globals()[public] = getattr(module, public)
    return globals()[name]
