# src/bussola/providers.py
"""Factory di modelli: l'unico punto del codice che sa quale fornitore usiamo."""

from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel

from bussola.config import Settings


def get_embeddings(settings: Settings) -> Embeddings:
    match settings.embedding_provider:
        case "ollama":
            from langchain_ollama import OllamaEmbeddings

            return OllamaEmbeddings(
                model=settings.embedding_model, base_url=settings.ollama_base_url
            )
        case "bedrock":
            from langchain_aws import BedrockEmbeddings

            # Titan Text Embeddings V2: 1024 dimensioni di default
            return BedrockEmbeddings(model_id=settings.embedding_model)
        case "azure_openai":
            from langchain_openai import AzureOpenAIEmbeddings

            # text-embedding-3-* supporta la riduzione delle dimensioni
            return AzureOpenAIEmbeddings(
                azure_deployment=settings.embedding_model, dimensions=settings.embedding_dim
            )
        case other:
            raise ValueError(f"EMBEDDING_PROVIDER non supportato: {other}")


def get_chat_model(settings: Settings) -> BaseChatModel:
    from langchain.chat_models import init_chat_model

    kwargs: dict[str, Any] = {"temperature": 0}
    if settings.llm_provider == "ollama":
        kwargs["base_url"] = settings.ollama_base_url
        kwargs["reasoning"] = False  # niente blocchi <think> nella risposta (qwen3 & co.)
        kwargs["num_ctx"] = settings.llm_num_ctx  # da LLM_NUM_CTX: limita memoria e contesto
    return init_chat_model(settings.llm_model, model_provider=settings.llm_provider, **kwargs)
