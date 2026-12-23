import httpx

from . import config, telemetry

_client = httpx.Client(
    base_url=config.PROVIDER_BASE_URL,
    headers={"Authorization": f"Bearer {config.PROVIDER_API_KEY}"},
    timeout=20.0,
)


def chat(messages: list[dict]) -> tuple[str, dict]:
    """Devolve o texto gerado e o objeto usage do provider."""
    with telemetry.tracer.start_as_current_span("llm.chat") as span:
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.request.model", config.CHAT_MODEL)
        if telemetry.should_capture_content():
            system_msgs = "\n\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "system")
            user_msgs = "\n\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "user")
            span.set_attribute("app.prompt.system", system_msgs)
            span.set_attribute("app.prompt.user", user_msgs)

        response = _client.post("/chat/completions", json={"model": config.CHAT_MODEL, "messages": messages})
        response.raise_for_status()
        body = response.json()
        content = body["choices"][0]["message"]["content"]
        usage = body.get("usage", {})

        input_tokens = int(usage.get("prompt_tokens", 0))
        output_tokens = int(usage.get("completion_tokens", 0))
        cached_tokens = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
        span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
        span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
        span.set_attribute("gen_ai.usage.cache_read.input_tokens", cached_tokens)
        if telemetry.should_capture_content():
            span.set_attribute("gen_ai.response.text", content)

        return content, usage


def embed(texts: list[str]) -> list[list[float]]:
    with telemetry.tracer.start_as_current_span("llm.embed") as span:
        span.set_attribute("gen_ai.operation.name", "embeddings")
        span.set_attribute("gen_ai.request.model", config.EMBEDDING_MODEL)
        response = _client.post("/embeddings", json={"model": config.EMBEDDING_MODEL, "input": texts})
        response.raise_for_status()
        payload = response.json()
        span.set_attribute("gen_ai.usage.input_tokens", int(payload.get("usage", {}).get("prompt_tokens", 0)))
        data = sorted(payload["data"], key=lambda item: item["index"])
        return [item["embedding"] for item in data]
