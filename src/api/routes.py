# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license.
# See LICENSE file in the project root for full license information.
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

import fastapi
from azure.ai.inference.aio import ChatCompletionsClient, EmbeddingsClient
from azure.ai.inference.prompts import PromptTemplate
from fastapi import Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from .auth import resolve_authenticated_user
from .chat_store import ChatStore
from .file_processing import (
    build_retrieval_context,
    chunk_text,
    embed_texts,
    extract_text_from_path,
    is_supported_extension,
    normalize_text,
    rank_chunks_by_similarity,
)
from .search_index_manager import SearchIndexManager
from .util import ChatTurnRequest, CreateThreadRequest, UpdateThreadRequest, get_logger

try:
    from anthropic import AnthropicFoundry
except ImportError:
    try:
        from anthropic import Anthropic as AnthropicFoundry
    except ImportError:
        AnthropicFoundry = None

security = HTTPBasic()

username = os.getenv("WEB_APP_USERNAME")
password = os.getenv("WEB_APP_PASSWORD")
basic_auth = username and password


def authenticate(credentials: Optional[HTTPBasicCredentials] = Depends(security)) -> None:
    if not basic_auth:
        logger.info("Skipping authentication: WEB_APP_USERNAME or WEB_APP_PASSWORD not set.")
        return

    correct_username = secrets.compare_digest(credentials.username, username)
    correct_password = secrets.compare_digest(credentials.password, password)
    if not (correct_username and correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )


# If auth is disabled, this value is None and FastAPI treats it as a normal default.
auth_dependency = Depends(authenticate) if basic_auth else None

logger = get_logger(
    name="azureaiapp_routes",
    log_level=logging.INFO,
    log_file_name=os.getenv("APP_LOG_FILE"),
    log_to_console=True,
)

router = fastapi.APIRouter()
templates = Jinja2Templates(directory="api/templates")


def get_chat_client(request: Request) -> ChatCompletionsClient:
    return request.app.state.chat


def get_embed_client(request: Request) -> EmbeddingsClient:
    return request.app.state.embed_client


def get_chat_model(request: Request) -> str:
    return request.app.state.chat_model


def get_chat_models(request: Request) -> list[str]:
    return request.app.state.chat_models


def get_anthropic_base_url(request: Request) -> str:
    return request.app.state.anthropic_base_url


def get_anthropic_api_key(request: Request) -> str:
    return request.app.state.anthropic_api_key


def get_anthropic_models(request: Request) -> list[str]:
    return request.app.state.anthropic_models


def get_anthropic_max_tokens(request: Request) -> int:
    return request.app.state.anthropic_max_tokens


def get_embed_model(request: Request) -> str:
    return request.app.state.embed_model


def get_embed_dimensions(request: Request) -> Optional[int]:
    return request.app.state.embed_dimensions


def get_search_index_manager(request: Request) -> SearchIndexManager:
    return request.app.state.search_index_manager


def get_chat_store(request: Request) -> ChatStore:
    return request.app.state.chat_store


def get_max_attachment_bytes(request: Request) -> int:
    return request.app.state.max_attachment_bytes


def get_max_attachments_per_thread(request: Request) -> int:
    return request.app.state.max_attachments_per_thread


def serialize_sse_event(data: Dict[str, Any]) -> str:
    return f"data: {json.dumps(data)}\n\n"


def _build_storage_path(store: ChatStore, user_id: str, thread_id: str, file_name: str) -> Path:
    extension = Path(file_name).suffix.lower()
    folder = store.upload_dir / user_id / thread_id
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{uuid.uuid4()}{extension}"


def _build_system_prompt(
    main_context: str,
    retrieval_context: str,
    web_search_enabled: bool = False,
) -> list[dict[str, Any]]:
    parts = ["You are a helpful assistant."]
    if web_search_enabled:
        parts.append(
            "Web search is available. For requests requiring current or live information (for example weather, news, prices, scores), "
            "use web search and cite sources. Do not claim you cannot browse."
        )
    if main_context.strip():
        parts.append(
            "Main Context (apply this context to all answers in this thread unless explicitly overridden by the user):\n"
            f"{main_context.strip()}"
        )
    if retrieval_context.strip():
        parts.append(
            "Use the following attachment context when relevant. Prefer citing the numbered sources [n] that support your answer.\n"
            f"{retrieval_context.strip()}"
        )
    prompt = "\n\n".join(parts)
    return PromptTemplate.from_string(prompt).create_messages()


def _extract_anthropic_text(message: Any) -> str:
    content = message.get("content") if isinstance(message, dict) else getattr(message, "content", None)
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return str(content or "")

    text_parts: list[str] = []
    for block in content:
        block_type = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
        if block_type != "text":
            continue
        text = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
        if text:
            text_parts.append(text)

    if text_parts:
        return "".join(text_parts)
    return json.dumps(content, ensure_ascii=False)


def _get_anthropic_block_content(block: Any, key: str, default: Any = None) -> Any:
    if isinstance(block, dict):
        return block.get(key, default)
    return getattr(block, key, default)


def _dedupe_annotations(annotations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for annotation in annotations:
        url = str(annotation.get("url") or "").strip()
        source = str(annotation.get("source") or annotation.get("text") or "").strip()
        key = f"{url}|{source}"
        if key in seen:
            continue
        seen.add(key)
        deduped.append(annotation)
    return deduped


def _extract_anthropic_result(message: Any) -> tuple[str, list[dict[str, Any]]]:
    content = message.get("content") if isinstance(message, dict) else getattr(message, "content", None)
    if not isinstance(content, list):
        return _extract_anthropic_text(message).strip(), []

    text_parts: list[str] = []
    annotations: list[dict[str, Any]] = []

    for block in content:
        block_type = _get_anthropic_block_content(block, "type")
        if block_type == "text":
            text = _get_anthropic_block_content(block, "text")
            if isinstance(text, str) and text:
                text_parts.append(text)

            citations = _get_anthropic_block_content(block, "citations", [])
            if isinstance(citations, list):
                for citation in citations:
                    if not isinstance(citation, dict):
                        continue
                    if citation.get("type") != "web_search_result_location":
                        continue
                    url = str(citation.get("url") or "").strip()
                    if not url:
                        continue
                    cited_text = str(citation.get("cited_text") or "").strip()
                    annotations.append(
                        {
                            "source": url,
                            "url": url,
                            "text": cited_text or url,
                        }
                    )
            continue

        if block_type != "web_search_tool_result":
            continue

        search_results = _get_anthropic_block_content(block, "content", [])
        if not isinstance(search_results, list):
            continue
        for result in search_results:
            result_type = _get_anthropic_block_content(result, "type")
            if result_type != "web_search_result":
                continue
            url = str(_get_anthropic_block_content(result, "url", "") or "").strip()
            title = str(_get_anthropic_block_content(result, "title", "") or "").strip()
            if not url and not title:
                continue
            annotations.append(
                {
                    "source": title or url,
                    "url": url,
                    "text": title or url,
                }
            )

    text_output = "".join(text_parts).strip() or _extract_anthropic_text(message).strip()
    return text_output, _dedupe_annotations(annotations)


def _build_anthropic_request(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, str]]]:
    system_parts: list[str] = []
    anthropic_messages: list[dict[str, str]] = []

    for message in messages:
        role = str(message.get("role", "")).lower()
        content = message.get("content", "")
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)

        if role == "system":
            if content.strip():
                system_parts.append(content)
            continue

        if role in {"user", "assistant"}:
            anthropic_messages.append({"role": role, "content": content})

    return "\n\n".join(system_parts), anthropic_messages


def _should_use_anthropic_model(
    model_name: str,
    anthropic_base_url: str,
    anthropic_api_key: str,
    anthropic_models: list[str],
) -> bool:
    if not anthropic_base_url or not anthropic_api_key or not model_name:
        return False
    if model_name in anthropic_models:
        return True
    return model_name.startswith("claude-")


def _resolve_web_search_max_uses(raw_value: Optional[int]) -> int:
    if raw_value is None:
        return 3
    return max(1, min(raw_value, 10))


async def _run_anthropic_completion(
    model_name: str,
    messages: list[dict[str, Any]],
    anthropic_base_url: str,
    anthropic_api_key: str,
    anthropic_max_tokens: int,
    web_search_enabled: bool,
    web_search_max_uses: int,
) -> tuple[str, list[dict[str, Any]]]:
    if AnthropicFoundry is None:
        raise RuntimeError("Anthropic SDK is not installed. Install dependency 'anthropic' to use Claude deployments.")

    system_prompt, anthropic_messages = _build_anthropic_request(messages)
    if not anthropic_messages:
        raise RuntimeError("No user or assistant messages were available for Anthropic request.")

    def _send_request() -> tuple[str, list[dict[str, Any]]]:
        client = AnthropicFoundry(api_key=anthropic_api_key, base_url=anthropic_base_url)
        request_payload: dict[str, Any] = {
            "model": model_name,
            "messages": anthropic_messages,
            "max_tokens": anthropic_max_tokens,
            "stream": False,
        }
        if system_prompt:
            request_payload["system"] = system_prompt
        if web_search_enabled:
            request_payload["tools"] = [
                {
                    "type": "web_search_20250305",
                    "name": "web_search",
                    "max_uses": web_search_max_uses,
                }
            ]
        response = client.messages.create(**request_payload)
        return _extract_anthropic_result(response)

    return await asyncio.to_thread(_send_request)


async def _run_legacy_flow(
    chat_request: ChatTurnRequest,
    chat_client: ChatCompletionsClient,
    model_deployment_name: str,
    search_index_manager: SearchIndexManager,
    use_anthropic: bool,
    anthropic_base_url: str,
    anthropic_api_key: str,
    anthropic_max_tokens: int,
    web_search_enabled: bool,
    web_search_max_uses: int,
):
    messages = [{"role": message.role, "content": message.content} for message in (chat_request.messages or [])]

    prompt_messages = PromptTemplate.from_string("You are a helpful assistant").create_messages()
    if use_anthropic and web_search_enabled:
        prompt_messages = (
            PromptTemplate.from_string(
                "Web search is available. For requests requiring current or live information (for example weather, news, prices, scores), "
                "use web search and cite sources. Do not claim you cannot browse."
            ).create_messages()
            + prompt_messages
        )
    if search_index_manager is not None and chat_request.messages:
        context = await search_index_manager.search(chat_request)
        if context:
            prompt_messages = PromptTemplate.from_string(
                "You are a helpful assistant that answers some questions with the help of some context data.\n\n"
                "Here is the context data:\n\n{{context}}"
            ).create_messages(data=dict(context=context))

    if use_anthropic:
        accumulated_message, anthropic_annotations = await _run_anthropic_completion(
            model_name=model_deployment_name,
            messages=prompt_messages + messages,
            anthropic_base_url=anthropic_base_url,
            anthropic_api_key=anthropic_api_key,
            anthropic_max_tokens=anthropic_max_tokens,
            web_search_enabled=web_search_enabled,
            web_search_max_uses=web_search_max_uses,
        )
        yield serialize_sse_event(
            {
                "content": accumulated_message,
                "type": "completed_message",
                "annotations": anthropic_annotations,
            }
        )
        return

    accumulated_message = ""
    chat_coroutine = await chat_client.complete(
        model=model_deployment_name,
        messages=prompt_messages + messages,
        stream=True,
    )
    async for event in chat_coroutine:
        if event.choices:
            first_choice = event.choices[0]
            if first_choice.delta.content:
                message = first_choice.delta.content
                accumulated_message += message
                yield serialize_sse_event({"content": message, "type": "message"})

    yield serialize_sse_event({"content": accumulated_message, "type": "completed_message"})


@router.get("/", response_class=HTMLResponse)
async def index_name(request: Request, _=auth_dependency):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={},
    )


@router.get("/api/threads")
async def list_threads(
    request: Request,
    chat_store: ChatStore = Depends(get_chat_store),
    _=auth_dependency,
):
    user = resolve_authenticated_user(request)
    chat_store.upsert_user(user.user_id, user.email, user.name)
    threads = chat_store.list_threads(user.user_id)
    return {"threads": threads}


@router.get("/api/models")
async def list_chat_models(
    model_deployment_name: str = Depends(get_chat_model),
    chat_models: list[str] = Depends(get_chat_models),
    _=auth_dependency,
):
    return {"default_model": model_deployment_name, "available_models": chat_models}


@router.post("/api/threads")
async def create_thread(
    request: Request,
    payload: Optional[CreateThreadRequest] = None,
    chat_store: ChatStore = Depends(get_chat_store),
    _=auth_dependency,
):
    user = resolve_authenticated_user(request)
    chat_store.upsert_user(user.user_id, user.email, user.name)
    thread = chat_store.create_thread(user.user_id, title=payload.title if payload else None)
    return {"thread": thread}


@router.get("/api/threads/{thread_id}/messages")
async def get_thread_messages(
    thread_id: str,
    request: Request,
    chat_store: ChatStore = Depends(get_chat_store),
    _=auth_dependency,
):
    user = resolve_authenticated_user(request)
    thread = chat_store.get_thread(user.user_id, thread_id)
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")

    messages = chat_store.list_messages(user.user_id, thread_id)
    attachments = chat_store.list_attachments(user.user_id, thread_id)
    return {"thread": thread, "messages": messages, "attachments": attachments}


@router.patch("/api/threads/{thread_id}")
async def update_thread(
    thread_id: str,
    payload: UpdateThreadRequest,
    request: Request,
    chat_store: ChatStore = Depends(get_chat_store),
    _=auth_dependency,
):
    user = resolve_authenticated_user(request)
    thread = chat_store.update_thread(
        user_id=user.user_id,
        thread_id=thread_id,
        title=payload.title,
        main_context=payload.main_context,
    )
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")
    return {"thread": thread}


@router.delete("/api/threads/{thread_id}")
async def delete_thread(
    thread_id: str,
    request: Request,
    chat_store: ChatStore = Depends(get_chat_store),
    _=auth_dependency,
):
    user = resolve_authenticated_user(request)
    deleted = chat_store.soft_delete_thread(user.user_id, thread_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")
    return {"ok": True}


@router.post("/api/threads/{thread_id}/attachments")
async def upload_attachments(
    thread_id: str,
    request: Request,
    files: list[UploadFile] = File(...),
    chat_store: ChatStore = Depends(get_chat_store),
    embed_client: EmbeddingsClient = Depends(get_embed_client),
    embed_model: str = Depends(get_embed_model),
    embed_dimensions: Optional[int] = Depends(get_embed_dimensions),
    max_attachment_bytes: int = Depends(get_max_attachment_bytes),
    max_attachments_per_thread: int = Depends(get_max_attachments_per_thread),
    _=auth_dependency,
):
    user = resolve_authenticated_user(request)

    thread = chat_store.get_thread(user.user_id, thread_id)
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")

    if not embed_model:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="AZURE_AI_EMBED_DEPLOYMENT_NAME must be configured for attachment retrieval.",
        )

    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No files provided")

    active_count = chat_store.count_active_attachments(user.user_id, thread_id)
    if active_count + len(files) > max_attachments_per_thread:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Too many attachments for thread. Limit is {max_attachments_per_thread}.",
        )

    for file in files:
        file_name = file.filename or "upload"
        if not is_supported_extension(file_name):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported file type for '{file_name}'.",
            )

        data = await file.read()
        if not data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File '{file_name}' is empty.",
            )
        if len(data) > max_attachment_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File '{file_name}' exceeds max attachment size.",
            )

        storage_path = _build_storage_path(chat_store, user.user_id, thread_id, file_name)
        storage_path.write_bytes(data)

        attachment = chat_store.create_attachment(
            thread_id=thread_id,
            user_id=user.user_id,
            original_name=file_name,
            mime_type=file.content_type or "application/octet-stream",
            size_bytes=len(data),
            storage_path=str(storage_path),
            status="uploading",
        )

        try:
            raw_text = extract_text_from_path(storage_path)
            normalized = normalize_text(raw_text)
            if not normalized:
                raise ValueError("No extractable text found in attachment.")

            chunks = chunk_text(normalized)
            vectors = await embed_texts(
                embeddings_client=embed_client,
                model_name=embed_model,
                texts=chunks,
                dimensions=embed_dimensions,
            )
            chunk_records = [(idx, chunks[idx], vectors[idx]) for idx in range(min(len(chunks), len(vectors)))]
            chat_store.replace_attachment_chunks(attachment["id"], chunk_records)
            chat_store.update_attachment_status(attachment["id"], "processed")
        except Exception as exc:
            chat_store.update_attachment_status(attachment["id"], "error")
            logger.exception("Failed processing attachment %s: %s", file_name, exc)

    attachments = chat_store.list_attachments(user.user_id, thread_id)
    return {"attachments": attachments}


@router.delete("/api/attachments/{attachment_id}")
async def delete_attachment(
    attachment_id: str,
    request: Request,
    chat_store: ChatStore = Depends(get_chat_store),
    _=auth_dependency,
):
    user = resolve_authenticated_user(request)
    deleted = chat_store.delete_attachment(user.user_id, attachment_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attachment not found")
    return {"ok": True}


@router.post("/chat")
async def chat_stream_handler(
    chat_request: ChatTurnRequest,
    request: Request,
    chat_client: ChatCompletionsClient = Depends(get_chat_client),
    embed_client: EmbeddingsClient = Depends(get_embed_client),
    model_deployment_name: str = Depends(get_chat_model),
    embed_model: str = Depends(get_embed_model),
    embed_dimensions: Optional[int] = Depends(get_embed_dimensions),
    chat_store: ChatStore = Depends(get_chat_store),
    search_index_manager: SearchIndexManager = Depends(get_search_index_manager),
    anthropic_base_url: str = Depends(get_anthropic_base_url),
    anthropic_api_key: str = Depends(get_anthropic_api_key),
    anthropic_models: list[str] = Depends(get_anthropic_models),
    anthropic_max_tokens: int = Depends(get_anthropic_max_tokens),
    _=auth_dependency,
) -> fastapi.responses.StreamingResponse:
    headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "Content-Type": "text/event-stream",
    }
    if chat_client is None:
        raise HTTPException(status_code=500, detail="Chat client not initialized")

    requested_model = (chat_request.model or "").strip()
    effective_model_deployment_name = requested_model or model_deployment_name
    web_search_enabled = bool(chat_request.web_search)
    web_search_max_uses = _resolve_web_search_max_uses(chat_request.web_search_max_uses)
    use_anthropic_model = _should_use_anthropic_model(
        model_name=effective_model_deployment_name,
        anthropic_base_url=anthropic_base_url,
        anthropic_api_key=anthropic_api_key,
        anthropic_models=anthropic_models,
    )

    async def response_stream():
        # New thread-aware flow.
        if chat_request.thread_id and chat_request.message:
            user = resolve_authenticated_user(request)
            chat_store.upsert_user(user.user_id, user.email, user.name)

            thread = chat_store.get_thread(user.user_id, chat_request.thread_id)
            if not thread:
                yield serialize_sse_event({"content": "Thread not found", "type": "completed_message"})
                yield serialize_sse_event({"type": "stream_end"})
                return

            chat_store.add_message(
                thread_id=chat_request.thread_id,
                role="user",
                content=chat_request.message,
                citations=[],
            )

            history = chat_store.list_messages(user.user_id, chat_request.thread_id)
            history_messages = [{"role": msg["role"], "content": msg["content"]} for msg in history]

            retrieval_context = ""
            annotations: list[dict[str, Any]] = []
            if embed_model:
                chunks = chat_store.get_thread_chunks(user.user_id, chat_request.thread_id)
                if chunks:
                    query_vector = (
                        await embed_client.embed(
                            input=chat_request.message,
                            model=embed_model,
                            dimensions=embed_dimensions,
                        )
                    )["data"][0]["embedding"]
                    ranked = rank_chunks_by_similarity(query_vector, chunks, top_k=6)
                    retrieval_context, annotations = build_retrieval_context(ranked)

            system_messages = _build_system_prompt(
                main_context=thread.get("main_context") or "",
                retrieval_context=retrieval_context,
                web_search_enabled=web_search_enabled and use_anthropic_model,
            )

            try:
                if use_anthropic_model:
                    accumulated_message, anthropic_annotations = await _run_anthropic_completion(
                        model_name=effective_model_deployment_name,
                        messages=system_messages + history_messages,
                        anthropic_base_url=anthropic_base_url,
                        anthropic_api_key=anthropic_api_key,
                        anthropic_max_tokens=anthropic_max_tokens,
                        web_search_enabled=web_search_enabled,
                        web_search_max_uses=web_search_max_uses,
                    )
                    annotations = _dedupe_annotations(annotations + anthropic_annotations)
                else:
                    accumulated_message = ""
                    chat_coroutine = await chat_client.complete(
                        model=effective_model_deployment_name,
                        messages=system_messages + history_messages,
                        stream=True,
                    )
                    async for event in chat_coroutine:
                        if event.choices:
                            first_choice = event.choices[0]
                            if first_choice.delta.content:
                                message = first_choice.delta.content
                                accumulated_message += message
                                yield serialize_sse_event(
                                    {
                                        "content": message,
                                        "type": "message",
                                    }
                                )

                chat_store.add_message(
                    thread_id=chat_request.thread_id,
                    role="assistant",
                    content=accumulated_message,
                    citations=annotations,
                )
                yield serialize_sse_event(
                    {
                        "content": accumulated_message,
                        "type": "completed_message",
                        "annotations": annotations,
                    }
                )
            except Exception as e:
                error_text = str(e)
                logger.error(error_text)
                yield serialize_sse_event({"content": error_text, "type": "completed_message"})

            yield serialize_sse_event({"type": "stream_end"})
            return

        # Backward-compatible legacy flow.
        if chat_request.messages:
            try:
                async for event in _run_legacy_flow(
                    chat_request=chat_request,
                    chat_client=chat_client,
                    model_deployment_name=effective_model_deployment_name,
                    search_index_manager=search_index_manager,
                    use_anthropic=use_anthropic_model,
                    anthropic_base_url=anthropic_base_url,
                    anthropic_api_key=anthropic_api_key,
                    anthropic_max_tokens=anthropic_max_tokens,
                    web_search_enabled=web_search_enabled,
                    web_search_max_uses=web_search_max_uses,
                ):
                    yield event
            except Exception as e:
                error_text = str(e)
                logger.error(error_text)
                yield serialize_sse_event({"content": error_text, "type": "completed_message"})

            yield serialize_sse_event({"type": "stream_end"})
            return

        yield serialize_sse_event(
            {
                "content": "Invalid chat request. Provide {thread_id, message} or legacy {messages}.",
                "type": "completed_message",
            }
        )
        yield serialize_sse_event({"type": "stream_end"})

    return StreamingResponse(response_stream(), headers=headers)
