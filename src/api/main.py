# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license.
# See LICENSE file in the project root for full license information.
import contextlib
import logging
import os
from typing import Union
from urllib.parse import urlparse

import fastapi
from azure.ai.projects.aio import AIProjectClient
from azure.ai.inference.aio import ChatCompletionsClient, EmbeddingsClient
from azure.core.credentials import AzureKeyCredential
from azure.identity import (
    AzureCliCredential,
    AzureDeveloperCliCredential,
    ChainedTokenCredential,
    ManagedIdentityCredential,
)
from dotenv import load_dotenv
from fastapi.staticfiles import StaticFiles

from .chat_store import ChatStore
from .search_index_manager import SearchIndexManager
from .util import get_logger

logger = None
enable_trace = False


def _parse_model_list(raw_value: str) -> list[str]:
    models: list[str] = []
    for raw_model in raw_value.split(","):
        model_name = raw_model.strip()
        if model_name and model_name not in models:
            models.append(model_name)
    return models


@contextlib.asynccontextmanager
async def lifespan(app: fastapi.FastAPI):
    azure_credential: Union[AzureKeyCredential, ChainedTokenCredential, ManagedIdentityCredential]
    use_api_key = bool(os.getenv("AZURE_AI_API_KEY"))
    if use_api_key:
        logger.info("Using AzureKeyCredential for local development.")
        azure_credential = AzureKeyCredential(os.environ["AZURE_AI_API_KEY"])
    elif not os.getenv("RUNNING_IN_PRODUCTION"):
        if tenant_id := os.getenv("AZURE_TENANT_ID"):
            logger.info(
                "Using local chained credential (AzureDeveloperCliCredential -> AzureCliCredential) with tenant_id %s",
                tenant_id
            )
            azure_credential = ChainedTokenCredential(
                AzureDeveloperCliCredential(tenant_id=tenant_id),
                AzureCliCredential(tenant_id=tenant_id),
            )
        else:
            logger.info("Using local chained credential (AzureDeveloperCliCredential -> AzureCliCredential)")
            azure_credential = ChainedTokenCredential(
                AzureDeveloperCliCredential(),
                AzureCliCredential(),
            )
    else:
        # User-assigned identity was created and set in api.bicep
        user_identity_client_id = os.getenv("AZURE_CLIENT_ID")
        logger.info("Using ManagedIdentityCredential with client_id %s", user_identity_client_id)
        azure_credential = ManagedIdentityCredential(client_id=user_identity_client_id)

    endpoint = os.environ["AZURE_EXISTING_AIPROJECT_ENDPOINT"]
    project = None

    if enable_trace:
        if use_api_key:
            logger.warning("Tracing with AZURE_AI_API_KEY is not supported in this sample; tracing will remain disabled.")
        else:
            project = AIProjectClient(
                credential=azure_credential,
                endpoint=endpoint,
            )
        application_insights_connection_string = ""
        try:
            application_insights_connection_string = await project.telemetry.get_application_insights_connection_string() if project else ""
        except Exception as e:
            e_string = str(e)
            logger.error("Failed to get Application Insights connection string, error: %s", e_string)
        if not application_insights_connection_string:
            logger.error("Application Insights was not enabled for this project.")
            logger.error("Enable it via the 'Tracing' tab in your AI Foundry project page.")
            exit()
        else:
            from azure.monitor.opentelemetry import configure_azure_monitor
            configure_azure_monitor(connection_string=application_insights_connection_string)


    # Project endpoint has the form:   https://your-ai-services-account-name.services.ai.azure.com/api/projects/your-project-name
    # Inference endpoint has the form: https://your-ai-services-account-name.services.ai.azure.com/models
    # Strip the "/api/projects/your-project-name" part and replace with "/models":
    inference_endpoint = f"https://{urlparse(endpoint).netloc}/models"

    chat =  ChatCompletionsClient(
        endpoint=inference_endpoint,
        credential=azure_credential,
        credential_scopes=["https://ai.azure.com/.default"],
    )
    embed =  EmbeddingsClient(
        endpoint=inference_endpoint,
        credential=azure_credential,
        credential_scopes=["https://ai.azure.com/.default"],
    )

    endpoint = os.environ.get('AZURE_AI_SEARCH_ENDPOINT')
    search_index_manager = None
    embed_dimensions = None
    if os.getenv('AZURE_AI_EMBED_DIMENSIONS'):
        embed_dimensions = int(os.getenv('AZURE_AI_EMBED_DIMENSIONS'))

    if endpoint and os.getenv('AZURE_AI_SEARCH_INDEX_NAME') and os.getenv('AZURE_AI_EMBED_DEPLOYMENT_NAME'):
        search_index_manager = SearchIndexManager(
            endpoint = endpoint,
            credential = azure_credential,
            index_name = os.getenv('AZURE_AI_SEARCH_INDEX_NAME'),
            dimensions = embed_dimensions,
            model = os.getenv('AZURE_AI_EMBED_DEPLOYMENT_NAME'),
            embeddings_client=embed
        )
        # Create index and upload the documents only if index does not exist.
        logger.info(f"Creating index {os.getenv('AZURE_AI_SEARCH_INDEX_NAME')}.")
        await search_index_manager.ensure_index_created(
            vector_index_dimensions=embed_dimensions if embed_dimensions else 100)
    else:
        logger.info("The RAG search will not be used.")

    # Persistent chat/thread storage.
    chat_store = ChatStore(
        db_path=os.getenv("CHAT_DB_PATH", "api/data/chat.db"),
        upload_dir=os.getenv("CHAT_UPLOAD_DIR", "api/data/uploads"),
        retention_days=int(os.getenv("CHAT_RETENTION_DAYS", "90")),
    )
    chat_store.ensure_schema()
    chat_store.cleanup_retention()

    app.state.chat = chat
    app.state.search_index_manager = search_index_manager
    app.state.chat_model = os.environ["AZURE_AI_CHAT_DEPLOYMENT_NAME"]
    chat_models = [app.state.chat_model]
    for model_name in _parse_model_list(os.getenv("AZURE_AI_CHAT_DEPLOYMENT_NAMES", "")):
        if model_name not in chat_models:
            chat_models.append(model_name)
    app.state.anthropic_base_url = os.getenv("AZURE_AI_ANTHROPIC_BASE_URL", "").strip()
    app.state.anthropic_api_key = os.getenv("AZURE_AI_ANTHROPIC_API_KEY", os.getenv("AZURE_AI_API_KEY", "")).strip()
    app.state.anthropic_models = _parse_model_list(os.getenv("AZURE_AI_ANTHROPIC_MODELS", ""))
    app.state.anthropic_max_tokens = int(os.getenv("AZURE_AI_ANTHROPIC_MAX_TOKENS", "2048"))
    for model_name in app.state.anthropic_models:
        if model_name not in chat_models:
            chat_models.append(model_name)
    app.state.chat_models = chat_models
    app.state.embed_client = embed
    app.state.embed_model = os.getenv("AZURE_AI_EMBED_DEPLOYMENT_NAME", "")
    app.state.embed_dimensions = embed_dimensions
    app.state.chat_store = chat_store
    app.state.max_attachment_bytes = int(os.getenv("MAX_ATTACHMENT_MB", "25")) * 1024 * 1024
    app.state.max_attachments_per_thread = int(os.getenv("MAX_ATTACHMENTS_PER_THREAD", "20"))
    yield

    if project is not None:
        await project.close()
    await chat.close()
    await embed.close()
    if search_index_manager is not None:
        await search_index_manager.close()


def create_app():
    if not os.getenv("RUNNING_IN_PRODUCTION"):
        load_dotenv(override=True)

    global logger
    logger = get_logger(
        name="azureaiapp",
        log_level=logging.INFO,
        log_file_name = os.getenv("APP_LOG_FILE"),
        log_to_console=True
    )

    enable_trace_string = os.getenv("ENABLE_AZURE_MONITOR_TRACING", "")
    global enable_trace
    enable_trace = False
    if enable_trace_string == "":
        enable_trace = False
    else:
        enable_trace = str(enable_trace_string).lower() == "true"
    if enable_trace:
        logger.info("Tracing is enabled.")
        try:
            from azure.monitor.opentelemetry import configure_azure_monitor
        except ModuleNotFoundError:
            logger.error("Required libraries for tracing not installed.")
            logger.error("Please make sure azure-monitor-opentelemetry is installed.")
            exit()
    else:
        logger.info("Tracing is not enabled")

    app = fastapi.FastAPI(lifespan=lifespan)
    app.mount("/static", StaticFiles(directory="api/static"), name="static")

    from . import routes  # noqa

    app.include_router(routes.router)

    return app
