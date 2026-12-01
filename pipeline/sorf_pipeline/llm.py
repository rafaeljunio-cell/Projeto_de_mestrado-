"""Cliente mínimo de LLM com saída estruturada (JSON validado por Pydantic).

Provedores:
  * anthropic  -> API da Anthropic (Claude), saída forçada via tool use.
  * openai     -> qualquer API compatível com OpenAI (OpenRouter, Ollama, vLLM...).
  * fake       -> respostas fixas, usado nos testes (sem rede).

Toda resposta fica em cache no disco (hash de modelo + prompt), então rodar o
pipeline de novo sobre os mesmos artigos não gasta nada.
"""

from __future__ import annotations

import copy
import re
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Callable, Type, TypeVar

import requests
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


def inline_refs(schema: dict) -> dict:
    """Troca $ref/$defs por definições inline (alguns provedores não aceitam $ref)."""
    schema = copy.deepcopy(schema)
    defs = schema.pop("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].split("/")[-1]
                return walk(copy.deepcopy(defs[name]))
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


class LLM:
    provider = "base"

    def __init__(self, model: str, cache_dir: Path | None = None, temperature: float = 0.0,
                 max_tokens: int = 16000):
        self.model = model
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.usage = {"calls": 0, "cached": 0, "input_tokens": 0, "output_tokens": 0}

    # ---- API pública -------------------------------------------------------
    def structured(self, task: str, system: str, user: str, model_cls: Type[T],
                   schema: dict | None = None) -> T:
        """`schema` substitui o esquema do modelo Pydantic (ex.: para restringir a
        resposta a uma lista fixa de opções com `enum`)."""
        schema = schema or inline_refs(model_cls.model_json_schema())
        key = hashlib.sha256(
            json.dumps([self.provider, self.model, task, system, user, schema],
                       sort_keys=True).encode()
        ).hexdigest()[:32]
        cached = self._cache_get(key)
        if cached is not None:
            self.usage["cached"] += 1
            return model_cls.model_validate(cached)

        last_err = None
        prompt = user
        for _ in range(2):  # uma nova tentativa se o JSON vier inválido
            data = self._call(task, system, prompt, schema)
            try:
                obj = model_cls.model_validate(data)
                self._cache_put(key, obj.model_dump(mode="json"))
                return obj
            except ValidationError as exc:
                last_err = exc
                prompt = (user + "\n\nSua resposta anterior não passou na validação do esquema:\n"
                          f"{exc}\nResponda de novo seguindo exatamente o esquema.")
        raise RuntimeError(f"Resposta inválida do modelo para '{task}': {last_err}")

    # ---- a implementar -----------------------------------------------------
    def _call(self, task: str, system: str, user: str, schema: dict) -> dict:
        raise NotImplementedError

    # ---- cache -------------------------------------------------------------
    def _cache_get(self, key: str):
        if not self.cache_dir:
            return None
        p = self.cache_dir / f"{key}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def _cache_put(self, key: str, data: dict):
        if not self.cache_dir:
            return
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / f"{key}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _post_with_retry(url: str, headers: dict, payload: dict, timeout: int = 300) -> dict:
    """Tenta de novo quando a API limita (429), está ocupada (5xx) ou não responde
    a tempo (comum no nível gratuito do Gemini). Cada espera aparece no log."""
    delay = 5
    for attempt in range(6):
        last = attempt == 5
        try:
            r = requests.post(url, headers=headers, json=payload, timeout=timeout)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
            if last:
                raise RuntimeError(f"API sem resposta após várias tentativas: {exc}")
            print(f"  API não respondeu ({type(exc).__name__}); nova tentativa em {delay}s", flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 120)
            continue
        if r.status_code in (429, 500, 502, 503, 529) and not last:
            wait = int(float(r.headers.get("retry-after", delay)))
            print(f"  API respondeu {r.status_code} (limite/ocupada); nova tentativa em {wait}s", flush=True)
            time.sleep(wait)
            delay = min(delay * 2, 120)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"Erro {r.status_code} da API: {r.text[:500]}")
        return r.json()
    raise RuntimeError("API indisponível após várias tentativas")


class AnthropicLLM(LLM):
    provider = "anthropic"

    def __init__(self, *a, api_key: str | None = None, **kw):
        super().__init__(*a, **kw)
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise RuntimeError("Defina ANTHROPIC_API_KEY (no GitHub: Settings > Secrets > Actions).")

    def _call(self, task, system, user, schema):
        tool = {"name": "salvar_resultado", "description": f"Registra o resultado de: {task}",
                "input_schema": schema}
        payload = {
            "model": self.model, "max_tokens": self.max_tokens, "temperature": self.temperature,
            "system": system, "tools": [tool],
            "tool_choice": {"type": "tool", "name": "salvar_resultado"},
            "messages": [{"role": "user", "content": user}],
        }
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        data = _post_with_retry("https://api.anthropic.com/v1/messages", headers, payload)
        self.usage["calls"] += 1
        u = data.get("usage", {})
        self.usage["input_tokens"] += u.get("input_tokens", 0)
        self.usage["output_tokens"] += u.get("output_tokens", 0)
        for block in data.get("content", []):
            if block.get("type") == "tool_use":
                return block["input"]
        raise RuntimeError(f"Modelo não devolveu JSON estruturado: {data}")


class OpenAICompatLLM(LLM):
    provider = "openai"

    def __init__(self, *a, base_url: str | None = None, api_key: str | None = None, **kw):
        super().__init__(*a, **kw)
        self.base_url = (base_url or os.environ.get("LLM_BASE_URL")
                         or "https://openrouter.ai/api/v1").rstrip("/")
        self.api_key = api_key or os.environ.get("LLM_API_KEY") or os.environ.get("OPENROUTER_API_KEY")

    def _call(self, task, system, user, schema):
        sys = (system + "\n\nResponda SOMENTE com um objeto JSON válido que siga este JSON Schema:\n"
               + json.dumps(schema, ensure_ascii=False))
        payload = {
            "model": self.model, "temperature": self.temperature, "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": sys}, {"role": "user", "content": user}],
        }
        headers = {"content-type": "application/json"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        data = _post_with_retry(f"{self.base_url}/chat/completions", headers, payload)
        self.usage["calls"] += 1
        u = data.get("usage", {}) or {}
        self.usage["input_tokens"] += u.get("prompt_tokens", 0)
        self.usage["output_tokens"] += u.get("completion_tokens", 0)
        text = data["choices"][0]["message"]["content"].strip()
        if text.startswith("```"):
            text = text.strip("`").split("\n", 1)[1]
        return json.loads(text)


class GeminiLLM(LLM):
    """API do Google Gemini (tem nível gratuito, com limite de pedidos por minuto/dia).
    Pede resposta em JSON e valida com Pydantic; se vier fora do esquema, tenta de novo."""

    provider = "gemini"

    def __init__(self, *a, api_key: str | None = None, **kw):
        super().__init__(*a, **kw)
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not self.api_key:
            raise RuntimeError("Defina GEMINI_API_KEY (no GitHub: Settings > Secrets > Actions).")

    def _call(self, task, system, user, schema):
        sys = (system + "\n\nResponda SOMENTE com um objeto JSON válido que siga este JSON Schema "
               "(sem texto antes ou depois):\n" + json.dumps(schema, ensure_ascii=False))
        payload = {
            "systemInstruction": {"parts": [{"text": sys}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": self.temperature, "maxOutputTokens": self.max_tokens,
                                 "responseMimeType": "application/json"},
        }
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self.api_key, "content-type": "application/json"}
        data = _post_with_retry(url, headers, payload)
        self.usage["calls"] += 1
        u = data.get("usageMetadata", {}) or {}
        self.usage["input_tokens"] += u.get("promptTokenCount", 0)
        self.usage["output_tokens"] += u.get("candidatesTokenCount", 0)
        try:
            parts = data["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError):
            raise RuntimeError(f"Gemini não devolveu resposta: {str(data)[:500]}")
        text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        if text.startswith("```"):
            text = text.strip("`").split("\n", 1)[1]
        return json.loads(text)


class OllamaLLM(LLM):
    """Modelo rodando no próprio computador pelo Ollama (gratuito, sem internet).

    Usa a API nativa do Ollama com saída estruturada (o JSON Schema vai em
    `format`, e o Ollama obriga o modelo a segui-lo) e um contexto grande
    (`num_ctx`): o padrão do Ollama é pequeno e cortaria o artigo sem avisar.
    """

    provider = "ollama"

    def __init__(self, *a, base_url: str | None = None, num_ctx: int = 32768, **kw):
        kw.setdefault("max_tokens", 8192)
        super().__init__(*a, **kw)
        self.base_url = (base_url or os.environ.get("OLLAMA_HOST") or "http://localhost:11434").rstrip("/")
        if not self.base_url.startswith("http"):
            self.base_url = "http://" + self.base_url
        self.num_ctx = num_ctx

    def check_ready(self) -> None:
        """Erro claro se o Ollama não estiver aberto ou o modelo não estiver baixado."""
        try:
            r = requests.get(f"{self.base_url}/api/tags", timeout=10)
        except requests.exceptions.RequestException:
            raise RuntimeError(f"O Ollama não está respondendo em {self.base_url}. "
                               "Abra o aplicativo Ollama e rode de novo.")
        names = {m.get("name", "") for m in r.json().get("models", [])}
        if self.model not in names and f"{self.model}:latest" not in names:
            raise RuntimeError(f"O modelo '{self.model}' não está baixado. No terminal, rode: "
                               f"ollama pull {self.model}")

    def _call(self, task, system, user, schema):
        sys = system + "\n\nResponda SOMENTE com JSON que siga o esquema pedido."
        payload = {
            "model": self.model, "stream": False, "format": schema,
            "messages": [{"role": "system", "content": sys}, {"role": "user", "content": user}],
            "options": {"temperature": self.temperature, "num_ctx": self.num_ctx,
                        "num_predict": self.max_tokens},
        }
        print(f"  {task}: enviando ao modelo local (pode levar alguns minutos)...", flush=True)
        t0 = time.time()
        r = requests.post(f"{self.base_url}/api/chat", json=payload, timeout=3600)
        if r.status_code >= 400:
            raise RuntimeError(f"Erro {r.status_code} do Ollama: {r.text[:500]}")
        data = r.json()
        self.usage["calls"] += 1
        self.usage["input_tokens"] += data.get("prompt_eval_count", 0) or 0
        self.usage["output_tokens"] += data.get("eval_count", 0) or 0
        n_in = data.get("prompt_eval_count", 0) or 0
        if n_in >= self.num_ctx - 16:
            print(f"  ATENÇÃO: o texto encheu o contexto ({n_in} tokens); parte pode ter sido cortada. "
                  "Aumente 'contexto' no config.yaml se houver memória.", flush=True)
        print(f"  pronto em {time.time() - t0:.0f}s", flush=True)
        text = data["message"]["content"].strip()
        if text.startswith("```"):
            text = text.strip("`").split("\n", 1)[1]
        return json.loads(text)


class GeminiCliLLM(LLM):
    """Gemini CLI em modo não interativo (`gemini -p ... --output-format json`).

    Atenção: desde 18/06/2026 o Google não atende mais contas gratuitas no Gemini
    CLI; ele só funciona com chave de API paga ou licença Gemini Code Assist.
    O texto vai por stdin e a instrução por `-p`; a resposta é o campo
    `response` do JSON, que precisa conter o objeto pedido.
    """

    provider = "gemini-cli"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        import shutil
        self.exe = shutil.which("gemini")
        if not self.exe:
            raise RuntimeError("Gemini CLI não encontrado (comando 'gemini'). Instale com "
                               "'npm install -g @google/gemini-cli' ou escolha outro conferente.")

    def _call(self, task, system, user, schema):
        import subprocess
        instr = (system + "\n\nLeia a entrada (stdin). Não use ferramentas nem arquivos. Responda SOMENTE "
                 "com um objeto JSON que siga este JSON Schema:\n" + json.dumps(schema, ensure_ascii=False))
        cmd = [self.exe, "-p", instr, "--output-format", "json"]
        if self.model and self.model != "padrao":
            cmd += ["-m", self.model]
        out = subprocess.run(cmd, input=user, capture_output=True, text=True, encoding="utf-8", timeout=900)
        self.usage["calls"] += 1
        try:
            data = json.loads(out.stdout)
        except json.JSONDecodeError:
            raise RuntimeError(f"Gemini CLI saiu com código {out.returncode}: {(out.stderr or out.stdout)[:400]}")
        if data.get("error"):
            raise RuntimeError(f"Gemini CLI: {data['error']}")
        text = str(data.get("response", "")).strip()
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise RuntimeError(f"Gemini CLI não devolveu JSON: {text[:300]}")
        return json.loads(m.group(0))


class FakeLLM(LLM):
    """Para testes: `responses` mapeia o nome da tarefa (ou prefixo) -> dict ou função."""

    provider = "fake"

    def __init__(self, responses: dict[str, dict | Callable[[str], dict]], **kw):
        super().__init__(model="fake", **kw)
        self.responses = responses
        self.calls: list[str] = []

    def _call(self, task, system, user, schema):
        self.calls.append(task)
        for k, v in self.responses.items():
            if task == k or task.startswith(k):
                return v(user) if callable(v) else v
        raise KeyError(f"FakeLLM sem resposta para '{task}'")


DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "gemini": "gemini-3.8-flash",
    "openai": "openai/gpt-4.1-mini",
    "ollama": "llama3.1:8b",
    "gemini-cli": "padrao",
}


def pick_provider(provider: str | None = None) -> str:
    """'auto' (padrão): usa a chave que estiver cadastrada.
    Anthropic tem prioridade; sem ela, Gemini; sem as duas, API compatível com OpenAI."""
    provider = (provider or "auto").lower()
    if provider != "auto":
        return provider
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    if os.environ.get("LLM_API_KEY") or os.environ.get("OPENROUTER_API_KEY"):
        return "openai"
    return "ollama"  # sem chave nenhuma: modelo local, gratuito


def make_llm(provider: str | None, model: str | None, cache_dir: Path | None, **kw) -> LLM:
    provider = pick_provider(provider)
    model = model or DEFAULT_MODELS.get(provider)
    if provider == "ollama":
        return OllamaLLM(model, cache_dir=cache_dir, **kw)
    if provider == "gemini-cli":
        return GeminiCliLLM(model, cache_dir=cache_dir)
    if provider == "gemini":
        return GeminiLLM(model, cache_dir=cache_dir, **kw)
    if provider == "anthropic":
        return AnthropicLLM(model, cache_dir=cache_dir, **kw)
    if provider in ("openai", "openrouter"):
        return OpenAICompatLLM(model, cache_dir=cache_dir, **kw)
    raise ValueError(f"Provedor desconhecido: {provider}")
