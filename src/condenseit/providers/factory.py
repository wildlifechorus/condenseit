"""Build summarizer from config and secrets."""

from condenseit.config import AppConfig
from condenseit.providers.base import SummarizerProvider
from condenseit.providers.budget import BudgetTracker
from condenseit.providers.fallback_chain import FallbackChainProvider
from condenseit.providers.ollama_provider import OllamaSummarizer
from condenseit.providers.openai_provider import OpenAISummarizer
from condenseit.providers.openrouter_models import pick_cheapest_text_model
from condenseit.providers.openrouter_provider import OpenRouterSummarizer
from condenseit.store.database import ContentStore
from condenseit.store.secure_keys import SecureKeyStore


def _build_ollama(config: AppConfig) -> OllamaSummarizer:
    return OllamaSummarizer(
        model=config.model,
        host=config.llm.ollama_host,
        max_key_takeaways=config.max_key_takeaways,
        max_summary_paragraphs=config.max_summary_paragraphs,
        digest_language=config.digest_language,
        detect_contentless=config.drop_contentless,
    )


def _build_cloud_provider(
    target: str,
    config: AppConfig,
    store: ContentStore,
    keys: SecureKeyStore,
    digest_run_id: str = "",
) -> SummarizerProvider:
    if target == "openai":
        api_key = keys.get_key("openai") or config.llm.openai_api_key
        if not config.llm.openai_base_url:
            raise ValueError(
                "OpenAI-compatible base URL required "
                "(llm.openai_base_url or OPENAI_API_BASE_URL)"
            )
        budget: BudgetTracker | None = None
        if (
            config.llm.openai_daily_budget_usd is not None
            or config.llm.openai_monthly_budget_usd is not None
        ):
            budget = BudgetTracker(
                store,
                config.llm.openai_daily_budget_usd,
                config.llm.openai_monthly_budget_usd,
                digest_run_id=digest_run_id,
                provider="openai",
            )
        return OpenAISummarizer(
            model=config.llm.openai_model or config.model,
            base_url=config.llm.openai_base_url,
            api_key=api_key,
            max_key_takeaways=config.max_key_takeaways,
            max_summary_paragraphs=config.max_summary_paragraphs,
            digest_language=config.digest_language,
            max_tokens=config.llm.openai_max_tokens,
            temperature=config.llm.openai_temperature,
            extra_body=config.llm.openai_extra_body,
            detect_contentless=config.drop_contentless,
            budget=budget,
        )

    if target == "openrouter":
        or_key = keys.get_key("openrouter") or config.llm.openrouter_api_key
        if not or_key:
            raise ValueError(
                "OpenRouter API key required (admin or OPENROUTER_API_KEY)"
            )

        budget = BudgetTracker(
            store,
            config.llm.openrouter_daily_budget_usd,
            config.llm.openrouter_monthly_budget_usd,
            digest_run_id=digest_run_id,
            provider="openrouter",
        )
        or_model = config.llm.openrouter_model or config.model
        if config.llm.openrouter_pick_cheapest:
            picked = pick_cheapest_text_model()
            if picked:
                or_model = picked

        return OpenRouterSummarizer(
            or_model,
            or_key,
            budget=budget,
            max_key_takeaways=config.max_key_takeaways,
            max_summary_paragraphs=config.max_summary_paragraphs,
            digest_language=config.digest_language,
            detect_contentless=config.drop_contentless,
        )

    raise ValueError(f"Unknown llm.fallback_provider: {target}")


def build_summarizer(
    config: AppConfig,
    store: ContentStore,
    digest_run_id: str = "",
) -> SummarizerProvider:
    keys = SecureKeyStore(store)
    provider = config.llm.provider.lower()

    if provider == "ollama":
        return _build_ollama(config)

    if provider in ("openai", "openrouter"):
        return _build_cloud_provider(
            provider,
            config,
            store,
            keys,
            digest_run_id=digest_run_id,
        )

    if provider == "fallback":
        fallback_target = config.llm.fallback_provider.lower()
        cloud = _build_cloud_provider(
            fallback_target,
            config,
            store,
            keys,
            digest_run_id=digest_run_id,
        )
        return FallbackChainProvider(_build_ollama(config), cloud)

    raise ValueError(f"Unknown llm.provider: {provider}")
