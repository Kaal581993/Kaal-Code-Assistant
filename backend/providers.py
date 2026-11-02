"""Direct provider adapters. No gateway, SDK dependency or credential persistence."""
import copy
import ipaddress
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid


ENV_KEYS = {"gemini": ("GEMINI_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY"),
            "anthropic": ("ANTHROPIC_API_KEY",), "openai": ("OPENAI_API_KEY",), "ollama": ()}
BASE_URLS = {"gemini": "https://generativelanguage.googleapis.com/v1beta",
             "anthropic": "https://api.anthropic.com/v1", "openai": "https://api.openai.com/v1"}


def ollama_url(value=None):
    value = value or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    if "://" not in value:
        value = "http://" + value
    parsed = urllib.parse.urlsplit(value)
    try:
        local = ipaddress.ip_address(parsed.hostname or "").is_loopback
    except ValueError:
        local = (parsed.hostname or "").lower() == "localhost"
    if not local or parsed.scheme not in ("http", "https"):
        raise ValueError("Ollama must use localhost or a loopback address.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("The Ollama address must not contain credentials or query parameters.")
    parsed.port  # Validate malformed ports.
    url = value.rstrip("/")
    return url[:-3] if url.endswith("/v1") else url


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("The model endpoint redirected the request; check the configured endpoint.")


class HTTP:
    def request(self, url, headers=None, body=None, timeout=120):
        parsed = urllib.parse.urlsplit(url)
        handlers = [NoRedirect()]
        try:
            loopback = ipaddress.ip_address(parsed.hostname or "").is_loopback
        except ValueError:
            loopback = parsed.hostname == "localhost"
        if loopback:
            handlers.append(urllib.request.ProxyHandler({}))
        opener = urllib.request.build_opener(*handlers)
        raw = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(url, data=raw, headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with opener.open(request, timeout=timeout) as response:
                data = response.read(16 * 1024 * 1024 + 1)
            if len(data) > 16 * 1024 * 1024:
                raise ValueError("The provider response exceeded 16 MiB.")
            result = json.loads(data)
            if not isinstance(result, dict):
                raise ValueError("The provider returned an invalid JSON response.")
            return result
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                error = json.loads(exc.read(4096)).get("error", {})
                detail = error.get("message", "") if isinstance(error, dict) else str(error)
            except (ValueError, OSError):
                pass
            if exc.code in (401, 403):
                prefix = "The provider rejected this API key or model access."
            elif exc.code == 429:
                prefix = "The provider's rate limit or API billing quota was reached."
            else:
                prefix = "Provider HTTP " + str(exc.code) + "."
            raise ValueError(prefix + (" " + detail[:500] if detail else "")) from None


def get_key(provider, supplied=""):
    if provider not in ENV_KEYS:
        raise ValueError("Choose Gemini, Anthropic, OpenAI or Ollama.")
    key = supplied or next((os.environ[k] for k in ENV_KEYS[provider] if os.environ.get(k)), "")
    if provider != "ollama" and not key:
        raise ValueError("Add the " + provider + " API key using the IDE's API key button.")
    if not isinstance(key, str) or "\n" in key or "\r" in key:
        raise ValueError("The API key has an invalid format.")
    return key.strip()


def auth_headers(provider, key):
    if provider == "gemini":
        return {"x-goog-api-key": key}
    if provider == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if provider == "openai":
        return {"Authorization": "Bearer " + key}
    return {}


def discover_models(provider, key="", base_url=None, http=None):
    http = http or HTTP()
    key = get_key(provider, key)
    headers = auth_headers(provider, key)
    if provider == "ollama":
        addresses = list(dict.fromkeys(([ollama_url(base_url)] if base_url else []) +
                                      ([ollama_url()] if os.environ.get("OLLAMA_HOST") else []) +
                                      ["http://127.0.0.1:11436", "http://127.0.0.1:11434"]))
        errors = []
        for address in addresses:
            try:
                result = http.request(address + "/api/tags", timeout=5)
                if not isinstance(result.get("models"), list):
                    raise ValueError("The endpoint did not return an Ollama model inventory.")
                models = []
                for item in result["models"]:
                    if item.get("remote_host") or item.get("remote_model"):
                        continue
                    model_id = item.get("name") or item.get("model")
                    if not model_id:
                        continue
                    capabilities = item.get("capabilities")
                    if capabilities is None:
                        try:
                            capabilities = http.request(address + "/api/show", body={"model": model_id}, timeout=5).get("capabilities")
                        except (OSError, ValueError):
                            pass
                    if capabilities and "embedding" in capabilities and "completion" not in capabilities:
                        continue
                    models.append({"id": model_id, "name": model_id,
                                   "tool_call": "tools" in capabilities if capabilities is not None else None})
                return {"models": models, "base_url": address}
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
        raise ValueError("No local Ollama server responded. Start Ollama and refresh models. " + errors[0])
    base = BASE_URLS[provider]
    models, page = [], ""
    for _ in range(15):
        if provider == "gemini":
            query = "?pageSize=1000" + ("&pageToken=" + urllib.parse.quote(page, safe="") if page else "")
        elif provider == "anthropic":
            query = "?limit=100" + ("&after_id=" + urllib.parse.quote(page, safe="") if page else "")
        else:
            query = ""
        result = http.request(base + "/models" + query, headers, timeout=30)
        for model in result.get("models" if provider == "gemini" else "data", []):
            model_id = model.get("name", "").removeprefix("models/") if provider == "gemini" else model.get("id", "")
            if provider == "gemini" and "generateContent" not in model.get("supportedGenerationMethods", []):
                continue
            if any(s in model_id.lower() for s in ("embedding", "image", "tts", "transcribe", "live", "audio", "robotics")):
                continue
            if provider == "openai" and not model_id.startswith(("gpt-", "codex-", "o1", "o3", "o4")):
                continue
            if model_id:
                models.append({"id": model_id, "name": model.get("displayName") or model.get("display_name") or model_id})
        page = result.get("nextPageToken", "") if provider == "gemini" else result.get("last_id", "") if result.get("has_more") else ""
        if not page:
            break
    models = list({model["id"]: model for model in models}.values())
    return {"models": sorted(models, key=lambda m: m["id"])}


def gemini_schema(schema):
    result = {k: copy.deepcopy(v) for k, v in schema.items() if k != "additionalProperties"}
    if "type" in result:
        result["type"] = result["type"].upper()
    if "properties" in result:
        result["properties"] = {k: gemini_schema(v) for k, v in result["properties"].items()}
    if "items" in result:
        result["items"] = gemini_schema(result["items"])
    return result


class Session:
    def __init__(self, provider, model, key, system, history, base_url=None, http=None, max_output=4096):
        self.provider = provider
        self.key = get_key(provider, key)
        if not isinstance(model, str) or not model or len(model) > 200 or any(c in model for c in "\r\n?#"):
            raise ValueError("Select a model, or refresh the model list first.")
        self.model = model
        self.system = system
        self.http = http or HTTP()
        self.max_output = max(128, min(int(max_output), 8192))
        self.base = ollama_url(base_url) if provider == "ollama" else BASE_URLS[provider]
        self.headers = auth_headers(provider, self.key)
        history = [{"role": h["role"], "content": h["content"]} for h in history
                   if h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str) and h["content"].strip()][-16:]
        if provider == "gemini":
            self.messages = [{"role": "model" if h["role"] == "assistant" else "user",
                              "parts": [{"text": h["content"]}]} for h in history]
        elif provider == "ollama":
            self.messages = [{"role": "system", "content": system}] + history
        else:
            self.messages = history

    def turn(self, tools):
        if self.provider == "gemini":
            body = {"systemInstruction": {"parts": [{"text": self.system}]}, "contents": self.messages,
                    "generationConfig": {"maxOutputTokens": self.max_output}}
            if tools:
                body["tools"] = [{"functionDeclarations": [{"name": t["name"], "description": t["description"],
                                                            "parameters": gemini_schema(t["parameters"])} for t in tools]}]
            data = self.http.request(self.base + "/models/" + urllib.parse.quote(self.model, safe="") + ":generateContent", self.headers, body)
            candidates = data.get("candidates", [])
            if not candidates:
                raise ValueError("Gemini returned no answer. " + str(data.get("promptFeedback", ""))[:300])
            content = candidates[0].get("content", {"role": "model", "parts": []})
            self.messages.append(copy.deepcopy(content))  # Keep thought signatures and all native parts intact.
            text = "\n".join(p["text"] for p in content.get("parts", []) if p.get("text") and not p.get("thought"))
            calls = [{"id": p["functionCall"].get("id", str(uuid.uuid4())), "name": p["functionCall"]["name"],
                      "arguments": p["functionCall"].get("args", {}), "native_id": p["functionCall"].get("id")}
                     for p in content.get("parts", []) if "functionCall" in p]
            usage = data.get("usageMetadata", {})
            return {"text": text, "calls": calls, "input_tokens": usage.get("promptTokenCount", 0),
                    "output_tokens": usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0),
                    "truncated": candidates[0].get("finishReason") == "MAX_TOKENS"}
        if self.provider == "anthropic":
            body = {"model": self.model, "system": self.system, "messages": self.messages,
                    "max_tokens": self.max_output}
            if tools:
                body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
            data = self.http.request(self.base + "/messages", self.headers, body)
            content = data.get("content", [])
            self.messages.append({"role": "assistant", "content": copy.deepcopy(content)})
            usage = data.get("usage", {})
            return {"text": "\n".join(p["text"] for p in content if p.get("type") == "text"),
                    "calls": [{"id": p["id"], "name": p["name"], "arguments": p.get("input", {})}
                              for p in content if p.get("type") == "tool_use"],
                    "input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0),
                    "truncated": data.get("stop_reason") == "max_tokens"}
        if self.provider == "openai":
            body = {"model": self.model, "instructions": self.system, "input": self.messages,
                    "max_output_tokens": self.max_output, "store": False, "include": ["reasoning.encrypted_content"]}
            if tools:
                body["tools"] = [{"type": "function", "strict": False, **t} for t in tools]
            data = self.http.request(self.base + "/responses", self.headers, body)
            output = data.get("output", [])
            self.messages.extend(copy.deepcopy(output))  # Preserve reasoning items for stateless tool continuation.
            usage = data.get("usage", {})
            text = "\n".join(p.get("text", p.get("refusal", "")) for item in output if item.get("type") == "message"
                             for p in item.get("content", []) if p.get("type") in ("output_text", "refusal"))
            calls = [{"id": p["call_id"], "name": p["name"], "arguments": json.loads(p.get("arguments", "{}"))}
                     for p in output if p.get("type") == "function_call"]
            return {"text": text, "calls": calls, "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0), "truncated": data.get("status") == "incomplete"}
        body = {"model": self.model, "messages": self.messages, "stream": False,
                "options": {"num_ctx": 8192, "num_predict": min(self.max_output, 2048)}, "keep_alive": "2m"}
        if tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        data = self.http.request(self.base + "/api/chat", body=body, timeout=240)
        message = data.get("message", {})
        self.messages.append(copy.deepcopy(message))
        calls = []
        for c in message.get("tool_calls", []):
            function = c["function"]
            args = function.get("arguments", {})
            calls.append({"id": c.get("id", str(uuid.uuid4())), "name": function["name"],
                          "arguments": json.loads(args) if isinstance(args, str) else args})
        return {"text": message.get("content", ""), "calls": calls,
                "input_tokens": data.get("prompt_eval_count", 0), "output_tokens": data.get("eval_count", 0),
                "truncated": data.get("done_reason") == "length"}

    def tool_results(self, results):
        if self.provider == "gemini":
            parts = []
            for call, output in results:
                response = {"name": call["name"], "response": {"result": output}}
                if call.get("native_id"):
                    response["id"] = call["native_id"]
                parts.append({"functionResponse": response})
            self.messages.append({"role": "user", "parts": parts})
        elif self.provider == "anthropic":
            self.messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": call["id"], "content": json.dumps(out, ensure_ascii=False),
                 "is_error": isinstance(out, dict) and "error" in out} for call, out in results]})
        elif self.provider == "openai":
            self.messages.extend({"type": "function_call_output", "call_id": call["id"],
                                  "output": json.dumps(out, ensure_ascii=False)} for call, out in results)
        else:
            self.messages.extend({"role": "tool", "tool_name": call["name"],
                                  "content": json.dumps(out, ensure_ascii=False)} for call, out in results)
