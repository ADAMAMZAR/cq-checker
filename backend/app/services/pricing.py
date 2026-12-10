"""What a Gemini call cost, from the per-model prices in the settings."""

import logging

from app.config import settings

logger = logging.getLogger(__name__)

_FALLBACK_MODEL = "gemini-3.5-flash-lite"


def cost_usd(model: str, input_tokens: int, output_tokens: int = 0) -> float:
    prices = settings.gemini_prices
    if model not in prices:
        logger.warning(f"No price configured for {model}; using the {_FALLBACK_MODEL} price.")
    input_price, output_price = prices.get(model) or prices[_FALLBACK_MODEL]
    return (input_tokens * input_price + output_tokens * output_price) / 1_000_000


def billed_output_tokens(usage) -> int:
    """Answer plus thinking tokens: both are billed as output and both count against the output limit."""
    counts = (getattr(usage, name, None) for name in ("candidates_token_count", "thoughts_token_count"))
    return sum(c for c in counts if isinstance(c, int))


def estimate_embedding_cost(texts) -> float:
    """The embedding response reports no token count, so this assumes four characters per token."""
    return cost_usd(settings.gemini_embedding_model, sum(len(t) for t in texts) // 4)
