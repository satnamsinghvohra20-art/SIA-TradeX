"""Public convenience exports; network adapters are lazy."""
from importlib import import_module
from .paper_account import PaperAccount
from .profit_protector import ProfitProtector
from .risk_manager import RiskManager, risk_manager

_EXPORTS = {'PaperAccount': 'paper_account', 'RiskManager': 'risk_manager', 'risk_manager': 'risk_manager', 'ProfitProtector': 'profit_protector', 'BinanceExecutor': 'binance_executor', 'SmartOrderRouter': 'smart_router'}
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
