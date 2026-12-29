"""Public convenience exports; network adapters are lazy."""
from importlib import import_module

_EXPORTS = {'TelegramService': 'telegram_service', 'telegram_service': 'telegram_service', 'WhatsAppService': 'whatsapp_service', 'whatsapp_service': 'whatsapp_service', 'app': 'web_server', 'set_engine': 'web_server', 'broadcast_state': 'web_server'}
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
