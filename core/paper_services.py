"""Explicit boundaries for the supported paper engine.

The offline composition has no exchange-order executor. Production readers and
optional notification/AI adapters are imported only when requested.
"""
from dataclasses import dataclass
from typing import Any, Callable, Optional


@dataclass
class PaperServices:
    journal: Any
    market: Any
    stream: Any
    microstructure: Any
    hybrid_ai: Any
    gemini: Any
    telegram: Any
    whatsapp: Any
    polymarket: Any
    news: Any
    attach_dashboard: Optional[Callable] = None


def default_paper_services(queue) -> PaperServices:
    from storage.database import db
    from data.market_data import market_data
    from data.binance_stream import binance_stream
    from data.polymarket import PolymarketFeed
    from data.news_client import NewsFeed
    from ai.gemini_service import gemini_service
    from ai.hybrid_pipeline import hybrid_ai
    from strategies.microstructure import microstructure_alpha
    from ui.telegram_service import telegram_service
    from ui.whatsapp_service import whatsapp_service
    from ui.web_server import set_engine

    return PaperServices(
        journal=db, market=market_data, stream=binance_stream,
        microstructure=microstructure_alpha, hybrid_ai=hybrid_ai,
        gemini=gemini_service, telegram=telegram_service, whatsapp=whatsapp_service,
        polymarket=PolymarketFeed(queue), news=NewsFeed(queue), attach_dashboard=set_engine,
    )
