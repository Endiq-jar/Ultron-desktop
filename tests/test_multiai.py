"""Multi-AI intelligence tests (Part 1, 2, 12, 15).

Real HTTP against a local fake OpenAI-compatible server exercises the
actual provider clients, streaming, tool calls, failover, health/quota
telemetry, routing, validation and parallel execution - no external
network, no hardcoded API responses.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# share one UData across ALL test modules (import order safe)
_TMP = os.environ.get("ULTRON_UDATA") or tempfile.mkdtemp(prefix="ultron-ai-")
os.environ["ULTRON_UDATA"] = _TMP
os.environ["ULTRON_MOCK"] = "1"


class _FakeState:
    """Controls what the fake provider endpoints return."""
    def __init__(self):
        self.mode = "ok"           # ok | error500 | rate429 | empty | invalid
        self.use_tools = False
        self.requests = []         # every body received
        self.models = [{"id": "fake-model-1", "owned_by": "test"},
                       {"id": "fake-model-2", "owned_by": "test"}]
        self.fail_models = set()       # these model ids return 404
        self.fail_auth = set()         # provider tags whose key is rejected
        self.fail_credit = set()       # provider tags with no credits
        self.fail_eol = set()          # model ids that are retired (410)
        self.fail_terms = set()        # model ids gated (400 terms)
        self.thinking = False          # emit delta.reasoning chunks
        self.chunked = True


STATE = _FakeState()


class _FakeHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.endswith("/models"):
            body = json.dumps({"data": STATE.models}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        try:
            STATE.requests.append(json.loads(raw.decode("utf-8")))
        except Exception:
            STATE.requests.append({"_raw": raw[:200]})

        tag = (self.path.strip("/").split("/") or [""])[0]
        if STATE.fail_auth and tag in STATE.fail_auth:
            body = json.dumps(
                {"error": {"message": "Invalid API key provided"}}).encode()
            status = 401
        elif STATE.mode == "ok" and \
                STATE.requests[-1].get("model") in STATE.fail_models:
            body = json.dumps({"error": {
                "message": f"model not found: "
                           f"{STATE.requests[-1].get('model')}"}}).encode()
            status = 404
        elif STATE.fail_credit and tag in STATE.fail_credit:
            body = json.dumps({"error": {
                "message": "Insufficient credits. This account never "
                           "purchased credits."}}).encode()
            status = 402
        elif (STATE.requests[-1].get("model") in STATE.fail_eol):
            body = json.dumps({"error": {
                "message": "The model has reached its end of life and "
                           "is no longer available."}}).encode()
            status = 410
        elif (STATE.fail_terms and
              STATE.requests[-1].get("model") in STATE.fail_terms):
            body = json.dumps({"error": {
                "message": "This model requires terms acceptance at "
                           "https://example.com/terms"}}).encode()
            status = 400
        elif STATE.mode == "error500":
            body = json.dumps({"error": {"message": "internal boom"}}).encode()
            status = 500
        elif STATE.mode == "rate429":
            body = json.dumps({"error": {"message": "rate limit exceeded"}}).encode()
            status = 429
        elif STATE.mode == "empty":
            body = json.dumps({"choices": []}).encode()
            status = 200
        elif STATE.mode == "invalid":
            body = b"<html>gateway junk</html>"
            status = 200
        else:
            req = STATE.requests[-1]
            if STATE.chunked and req.get("stream"):
                body = self._sse_bytes(req)
            else:
                body = json.dumps(self._payload()).encode()
            status = 200

        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if STATE.mode == "rate429":
            self.send_header("Retry-After", "2")
        self.send_header("X-RateLimit-Remaining", "42")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _payload(self):
        if STATE.use_tools:
            return {
                "model": "fake-model-1",
                "choices": [{"finish_reason": "tool_calls",
                             "message": {"content": None, "tool_calls": [{
                                 "id": "call_1", "type": "function",
                                 "thought_signature": "sig-abc",
                                 "function": {"name": "list_dir",
                                              "arguments": '{"path": "."}',
                                              "thought": "fn-sig"}}]}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7,
                          "total_tokens": 18},
            }
        return {
            "model": "fake-model-1",
            "choices": [{"finish_reason": "stop",
                         "message": {"content": "PONG from fake server"}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 4,
                      "total_tokens": 9},
        }

    @staticmethod
    def _sse_bytes(req) -> bytes:
        if STATE.use_tools:
            chunks = [
                {"choices": [{"delta": {
                    "thought_signature": "msg-sig-1",
                    "tool_calls": [{
                    "index": 0, "id": "call_9",
                    "thought_signature": "sig-abc",
                    "function": {"name": "list_dir",
                                 "arguments": '{"pa',
                                 "thought": "fn-sig"}}]}}]},
                {"choices": [{"delta": {"tool_calls": [{
                    "index": 0,
                    "function": {"arguments": 'th": "."}'}}]}}]},
                {"choices": [{"finish_reason": "tool_calls", "delta": {}}],
                 "usage": {"prompt_tokens": 3, "completion_tokens": 2,
                           "total_tokens": 5}},
            ]
        else:
            chunks = [
                {"choices": [{"delta": {"content": "Hello "}}]},
                {"choices": [{"delta": {"content": "world"}}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 6, "completion_tokens": 2,
                           "total_tokens": 8}},
            ]
            if STATE.thinking:
                chunks.insert(0, {"choices": [{"delta": {
                    "reasoning": "let me think this through..."}}]})
        out = b"".join(f"data: {json.dumps(c)}\n\n".encode() for c in chunks)
        out += b"data: [DONE]\n\n"
        return out


class FakeAPIServer(unittest.TestCase):
    server = None
    port = 0

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeHandler)
        cls.port = cls.server.server_address[1]
        t = threading.Thread(target=cls.server.serve_forever, daemon=True)
        t.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        # isolate telemetry state per test (file-backed monitors)
        from pathlib import Path
        for name in ("provider_health.json", "quota_tracker.json"):
            p = Path(_TMP) / "cache" / name
            if p.exists():
                p.unlink()
        # reset fake failure injection for every test
        STATE.fail_models = set()
        STATE.fail_auth = set()
        STATE.fail_credit = set()
        STATE.fail_eol = set()
        STATE.fail_terms = set()
        STATE.thinking = False
        # canonical fake catalog: registry.refresh() REPLACES the live
        # list, so a narrowed STATE.models from an earlier class would
        # shrink the sweep pool to one model
        STATE.models = [{"id": "fake-model-1", "owned_by": "test"},
                        {"id": "fake-model-2", "owned_by": "test"}]

    # ----------------------------------------------------------- helpers
    def _base(self, tag: str) -> str:
        return f"http://127.0.0.1:{self.port}/{tag}"

    def _cfg(self, providers, dead=(), routing=None):
        cfg = {"provider": list(providers)[0],
               "providers": {}, "routing": routing or {}, "agent": {},
               "pc": {}, "security": {}}
        for name in providers:
            cfg["providers"][name] = {
                "label": name,
                "base_url": ("http://127.0.0.1:1/dead" if name in dead
                             else self._base(name)),
                "api_key": f"test-key-{name}", "model": "fake-model-1"}
        return cfg

    def _manager(self, providers=("alpha",), dead=(), routing=None):
        from ultroncli.ai.manager import AIProviderManager
        from ultroncli.ai import providers5
        from ultroncli.ai.base import OpenAICompatProvider

        class Alpha(OpenAICompatProvider):
            name = "alpha"
            label = "Fake Alpha"
            default_model = "fake-model-1"

        class Beta(OpenAICompatProvider):
            name = "beta"
            label = "Fake Beta"
            default_model = "fake-model-1"

        providers5.PROVIDER_CLASSES["alpha"] = Alpha
        providers5.PROVIDER_CLASSES["beta"] = Beta
        return AIProviderManager(self._cfg(providers, dead=dead,
                                           routing=routing))


# ==========================================================================
class TestProviderClients(FakeAPIServer):
    """Each provider class performs real HTTP against the fake server."""

    def setUp(self):
        super().setUp()
        STATE.mode = "ok"
        STATE.use_tools = False
        STATE.chunked = True
        STATE.requests.clear()
        STATE.models = [{"id": "fake-model-1", "owned_by": "test"}]

    def test_chat_nonstream(self):
        mgr = self._manager(("alpha",))
        r = mgr.complete_one([{"role": "user", "content": "ping"}], "alpha")
        self.assertEqual(r.text, "PONG from fake server")
        self.assertEqual(r.usage.total_tokens, 9)
        self.assertGreaterEqual(r.latency_ms, 0)
        # telemetry recorded
        st = mgr.health.state("alpha")
        self.assertEqual(st.total_ok, 1)
        self.assertEqual(st.tokens_prompt, 5)

    def test_chat_tool_calls(self):
        STATE.use_tools = True
        mgr = self._manager(("alpha",))
        r = mgr.complete_one([{"role": "user", "content": "list"}], "alpha",
                             tools=[{"type": "function", "function": {
                                 "name": "list_dir",
                                 "parameters": {"type": "object"}}}])
        self.assertEqual(len(r.tool_calls), 1)
        self.assertEqual(r.tool_calls[0]["function"]["name"], "list_dir")
        args = json.loads(r.tool_calls[0]["function"]["arguments"])
        self.assertEqual(args["path"], ".")

    def test_stream_sse(self):
        mgr = self._manager(("alpha",))
        events = list(mgr.stream_one([{"role": "user", "content": "hi"}],
                                     "alpha"))
        types = [e["type"] for e in events]
        self.assertIn("delta", types)
        end = [e for e in events if e["type"] == "end"][0]
        self.assertEqual("".join(e.get("text", "") for e in events
                                 if e["type"] == "delta"),
                         "Hello world")
        self.assertEqual(end["usage"]["total_tokens"], 8)
        self.assertEqual(end["provider"], "alpha")

    def test_stream_tool_call_assembly(self):
        STATE.use_tools = True
        mgr = self._manager(("alpha",))
        events = list(mgr.stream_one([{"role": "user", "content": "x"}],
                                     "alpha",
                                     tools=[{"type": "function",
                                             "function": {"name": "list_dir"}}]))
        end = [e for e in events if e["type"] == "end"][0]
        self.assertEqual(end["tool_calls"][0]["function"]["name"], "list_dir")
        args = json.loads(end["tool_calls"][0]["function"]["arguments"])
        self.assertEqual(args["path"], ".")

    def test_list_models_real_endpoint(self):
        STATE.models = [{"id": "m-a"}, {"id": "m-b"}]
        mgr = self._manager(("alpha",))
        models = mgr.get("alpha").list_models()
        self.assertEqual([m["id"] for m in models], ["m-a", "m-b"])
        # registry caches live models
        mgr.registry.refresh("alpha", models)
        self.assertIn("m-a", mgr.registry.known_models("alpha"))

    def test_error_surfaces_real_message(self):
        STATE.mode = "error500"
        mgr = self._manager(("alpha",))
        events = list(mgr.stream_one([{"role": "user", "content": "x"}],
                                     "alpha"))
        err = [e for e in events if e["type"] == "error"][0]
        self.assertIn("500", err["message"])
        self.assertIn("internal boom", err["message"])
        self.assertTrue(err["retryable"])

    def test_rate_limit_records_health(self):
        STATE.mode = "rate429"
        mgr = self._manager(("alpha",))
        events = list(mgr.stream_one([{"role": "user", "content": "x"}],
                                     "alpha"))
        self.assertEqual([e for e in events if e["type"] == "error"][0]
                         ["status"], 429)
        st = mgr.health.state("alpha")
        self.assertEqual(st.consecutive_errors, 1)
        self.assertEqual(st.quota_remaining, 0)
        self.assertFalse(st.healthy)   # 429 -> quota exhausted window

    def test_four_provider_classes_exist(self):
        from ultroncli.ai.providers5 import PROVIDER_CLASSES
        for name in ("gemini", "groq", "openrouter", "nvidia", "mock"):
            self.assertIn(name, PROVIDER_CLASSES)
        # the Arena provider was removed from the product
        self.assertNotIn("arena", PROVIDER_CLASSES)
        # capability declarations
        g = PROVIDER_CLASSES["gemini"]
        self.assertIn("vision", g.capabilities)
        self.assertIn("transcribe", PROVIDER_CLASSES["groq"].capabilities)
        self.assertIn("free_models", PROVIDER_CLASSES["openrouter"].capabilities)
        self.assertTrue(PROVIDER_CLASSES["openrouter"]
                        .default_model.endswith(":free"))
        self.assertIn("integrate.api.nvidia.com",
                      PROVIDER_CLASSES["nvidia"].default_base_url)
        # arena is gone from every registry too
        from ultroncli.ai import PROVIDER_NAMES
        from ultroncli.ai.router import DEFAULT_FALLBACK_ORDER
        from ultroncli.config import DEFAULTS, ENV_KEY_MAP
        self.assertNotIn("arena", PROVIDER_NAMES)
        self.assertNotIn("arena", DEFAULTS["providers"])
        self.assertNotIn("arena", DEFAULTS["routing"]["fallback_order"])
        self.assertNotIn("arena", DEFAULT_FALLBACK_ORDER)
        self.assertNotIn("ARENA_API_KEY", ENV_KEY_MAP)
        # logos: no arena entry in the UI either
        import re as _re
        from pathlib import Path as _P
        js = (_P(__file__).parent.parent
              / "ultroncli" / "server" / "static" / "app.js").read_text(
                  encoding="utf-8")
        m = _re.search(r"const PROVIDER_LOGOS = \{(.*?)\};", js, _re.S)
        self.assertNotIn("arena", m.group(1))

    def test_deep_thinking_always_on(self):
        # every provider requests its documented deep-reasoning field on
        # EVERY payload - there is no config switch to turn this off
        from ultroncli.ai.providers5 import (GeminiProvider, GroqProvider,
                                             NvidiaNimProvider,
                                             OpenRouterProvider)
        msgs = [{"role": "user", "content": "hi"}]

        g = GeminiProvider()
        p = g._payload(msgs, None, "gemini-3.8-flash", 100, 0.4, True)
        self.assertEqual(p.get("reasoning_effort"), "high")

        q = GroqProvider()
        p = q._payload(msgs, None, "openai/gpt-oss-120b", 100, 0.4, True)
        self.assertEqual(p.get("reasoning_effort"), "high")
        p = q._payload(msgs, None, "qwen/qwen3.8-27b", 100, 0.4, True)
        self.assertEqual(p.get("reasoning_effort"), "high")
        p = q._payload(msgs, None, "qwen/qwen3.6-27b", 100, 0.4, True)
        self.assertEqual(p.get("reasoning_effort"), "default")
        # models that would 400 on the parameter never receive it
        p = q._payload(msgs, None, "llama-3.1-8b-instant", 100, 0.4, True)
        self.assertNotIn("reasoning_effort", p)
        p = q._payload(msgs, None, "whisper-large-v3", 100, 0.4, True)
        self.assertNotIn("reasoning_effort", p)

        o = OpenRouterProvider()
        p = o._payload(msgs, None, "z-ai/glm-5.3:free", 100, 0.4, True)
        self.assertEqual(p.get("reasoning"), {"effort": "high"})

        n = NvidiaNimProvider()
        p = n._payload(msgs, None, "nvidia/nemotron-3-ultra-550b-a55b",
                       100, 0.4, True)
        self.assertEqual(p.get("reasoning_effort"), "high")
        p = n._payload(msgs, None, "some/other-model", 100, 0.4, True)
        self.assertNotIn("reasoning_effort", p)

        # ...and no toggle exists in config to disable any of it
        from ultroncli.config import DEFAULTS
        agent_defaults = DEFAULTS.get("agent", {})
        for key in ("deep_thinking", "thinking", "reasoning_effort",
                    "reasoning"):
            self.assertNotIn(key, agent_defaults)
        # generous output budget: reasoning tokens share the cap
        self.assertGreaterEqual(agent_defaults.get("max_tokens", 0), 8192)

    def test_google_thought_signature_sentinel(self):
        # replaying an UNSIGNED tool call on Gemini must carry Google's
        # documented sentinel, or the next round dies with HTTP 400
        from ultroncli.ai.base import _GOOGLE_SENTINEL, _google_signed
        unsigned = {"role": "assistant", "content": None,
                    "tool_calls": [{"id": "c1", "type": "function",
                                    "function": {"name": "web_search",
                                                 "arguments": "{}"}}]}
        out = _google_signed(unsigned)
        ec = out["tool_calls"][0]["extra_content"]["google"]
        self.assertEqual(ec["thought_signature"], _GOOGLE_SENTINEL)
        # original history dict is not mutated
        self.assertNotIn("extra_content", unsigned["tool_calls"][0])
        # a real signature is preserved verbatim (never overridden)
        signed = {"role": "assistant", "content": None,
                  "tool_calls": [{"id": "c1", "type": "function",
                                  "thought_signature": "REAL-SIG",
                                  "function": {"name": "x",
                                               "arguments": "{}"}}]}
        out2 = _google_signed(signed)
        self.assertEqual(
            out2["tool_calls"][0]["extra_content"]["google"]
            ["thought_signature"], "REAL-SIG")
        # non-tool messages pass through untouched
        user = {"role": "user", "content": "hi"}
        self.assertIs(_google_signed(user), user)

    def test_only_gemini_rewrites_messages(self):
        # the sentinel injection is gemini-only - other providers must
        # never see the extra_content field
        from ultroncli.ai.providers5 import GeminiProvider, GroqProvider
        msgs = [{"role": "assistant", "content": None,
                 "tool_calls": [{"id": "c1", "type": "function",
                                 "function": {"name": "x",
                                              "arguments": "{}"}}]}]
        g = GeminiProvider()
        p = g._payload(msgs, None, "gemini-3.8-flash", 100, 0.4, True)
        self.assertIn("extra_content",
                      p["messages"][0]["tool_calls"][0])
        q = GroqProvider()
        p2 = q._payload(msgs, None, "openai/gpt-oss-120b", 100, 0.4, True)
        self.assertNotIn("extra_content",
                         p2["messages"][0]["tool_calls"][0])


# ==========================================================================
class TestFailover(FakeAPIServer):
    def setUp(self):
        super().setUp()
        STATE.mode = "ok"
        STATE.use_tools = False
        STATE.chunked = True
        STATE.requests.clear()

    def test_failover_switches_provider_on_500(self):
        # alpha is dead -> routed stream must fail over to beta
        mgr = self._manager(("alpha", "beta"), dead=("alpha",))
        events = list(mgr.stream([{"role": "user", "content": "hello"}],
                                 provider=""))
        types = [e["type"] for e in events]
        self.assertIn("route", types)
        self.assertIn("failover", types)
        self.assertIn("end", types)
        fo = [e for e in events if e["type"] == "failover"][0]
        self.assertEqual(fo["to"], "beta")
        end = [e for e in events if e["type"] == "end"][0]
        self.assertEqual(end["provider"], "beta")
        # original message reached the winner
        self.assertEqual(STATE.requests[-1]["messages"][-1]["content"],
                         "hello")
        # alpha marked errored
        self.assertGreaterEqual(mgr.health.state("alpha").total_errors, 1)
        self.assertEqual(mgr.health.state("beta").total_ok, 1)

    def test_failover_all_dead_gives_error(self):
        mgr = self._manager(("alpha", "beta"), dead=("alpha", "beta"))
        events = list(mgr.stream([{"role": "user", "content": "x"}],
                                 provider=""))
        err = [e for e in events if e["type"] == "error"][-1]
        self.assertIn("All providers failed", err["message"])
        self.assertIn("2 attempt", err["message"])

    def test_manual_provider_no_silent_switch(self):
        mgr = self._manager(("alpha", "beta"), dead=("alpha",))
        events = list(mgr.stream([{"role": "user", "content": "x"}],
                                 provider="alpha"))
        types = [e["type"] for e in events]
        self.assertNotIn("failover", types)
        self.assertIn("error", types)   # honest error, no silent switch

    def test_model_failover_within_provider(self):
        # fake-model-1 is unavailable (404) -> same provider's next
        # model must serve the request; no provider switch
        mgr = self._manager(("alpha",))
        mgr.registry.refresh("alpha", [{"id": "fake-model-1"},
                                       {"id": "fake-model-2"}])
        STATE.mode = "ok"
        STATE.fail_models = {"fake-model-1"}
        events = list(mgr.stream([{"role": "user", "content": "hi"}],
                                 provider=""))
        types = [e["type"] for e in events]
        self.assertIn("end", types)
        self.assertNotIn("failover", types)      # stayed on alpha
        # the model switch is visible to the user
        mf = [e for e in events if e["type"] == "model_failover"]
        self.assertTrue(mf, types)
        self.assertEqual(mf[0]["provider"], "alpha")
        self.assertEqual(mf[0]["from_model"], "fake-model-1")
        self.assertEqual(mf[0]["to_model"], "fake-model-2")
        end = [e for e in events if e["type"] == "end"][0]
        self.assertEqual(end["provider"], "alpha")
        tried_models = [r.get("model") for r in STATE.requests]
        # model-1 failed -> the SAME provider's model-2 served the request
        self.assertEqual(tried_models, ["fake-model-1", "fake-model-2"])

    def test_auth_error_skips_provider_models(self):
        # provider-wide 401: only ONE model of alpha is tried, then
        # the cascade moves to beta (which succeeds)
        mgr = self._manager(("alpha", "beta"))
        mgr.registry.refresh("alpha", [{"id": "fake-model-1"},
                                       {"id": "fake-model-2"}])
        STATE.fail_auth = {"alpha"}
        events = list(mgr.stream([{"role": "user", "content": "hi"}],
                                 provider=""))
        end = [e for e in events if e["type"] == "end"]
        self.assertTrue(end, [e for e in events if e["type"] == "error"])
        self.assertEqual(end[0]["provider"], "beta")
        # alpha posted ONCE (not once per model) + beta once
        self.assertEqual(len(STATE.requests), 2)

    def test_credit402_skips_provider(self):
        # no credits = account-level -> one attempt, then next provider
        mgr = self._manager(("alpha", "beta"))
        mgr.registry.refresh("alpha", [{"id": "fake-model-1"},
                                       {"id": "fake-model-2"}])
        STATE.fail_credit = {"alpha"}
        events = list(mgr.stream([{"role": "user", "content": "hi"}],
                                 provider=""))
        end = [e for e in events if e["type"] == "end"]
        self.assertTrue(end, [e for e in events if e["type"] == "error"])
        self.assertEqual(end[0]["provider"], "beta")
        self.assertEqual(len(STATE.requests), 2)   # alpha once + beta once

    def test_every_provider_starts_with_its_configured_model(self):
        # non-lead providers must try THEIR configured model first,
        # not some catalog guess
        mgr = self._manager(("alpha", "beta"), dead=("alpha",))
        mgr.cfg["providers"]["beta"]["model"] = "my-beta-model"
        STATE.mode = "ok"
        events = list(mgr.stream([{"role": "user", "content": "hi"}],
                                 provider=""))
        self.assertTrue([e for e in events if e["type"] == "end"],
                        [e for e in events if e["type"] == "error"])
        # alpha (lead) is dead -> beta served with beta's own model
        self.assertEqual(STATE.requests[-1]["model"], "my-beta-model")

    def test_provider_sends_user_agent(self):
        # Cloudflare 1010 blocks urllib's default Python UA
        from ultroncli.ai.base import OpenAICompatProvider

        class P(OpenAICompatProvider):
            name = "p"
            label = "P"
            default_model = "m"

        h = P(api_key="k", base_url="http://x").headers()
        self.assertIn("User-Agent", h)
        self.assertIn("UltronCLI", h["User-Agent"])

    def test_model_sweep_ranks_models(self):
        mgr = self._manager(("alpha",))
        mgr.registry.refresh("alpha", [{"id": "fake-model-1"},
                                       {"id": "fake-model-2"},
                                       {"id": "fake-model-3"}])
        STATE.mode = "ok"
        STATE.models = [{"id": "fake-model-1", "owned_by": "test"},
                        {"id": "fake-model-2", "owned_by": "test"},
                        {"id": "fake-model-3", "owned_by": "test"}]
        d = mgr.test_models("alpha", limit=2)
        self.assertTrue(d["ok"], d)
        self.assertGreaterEqual(d["tested"], 2)
        self.assertEqual(len(d["ranked"]), d["tested"])
        # the configured model is always part of the sweep
        self.assertIn("fake-model-1", d["ranked"])
        sc = mgr.registry.scores("alpha")
        self.assertIn("fake-model-1", sc)
        self.assertTrue(sc["fake-model-1"]["ok"])
        # tested models are preferred by the selector over an untested
        # one (fake-model-99 is added after the sweep, never tested)
        mgr.registry.refresh("alpha", [{"id": "fake-model-1"},
                                       {"id": "fake-model-2"},
                                       {"id": "fake-model-3"},
                                       {"id": "fake-model-99"}])
        ranked = mgr.registry.rank_models("alpha", "tools")
        self.assertEqual(ranked[-1], "fake-model-99")
        self.assertIn(ranked[0], ("fake-model-1", "fake-model-2",
                                  "fake-model-3"))

    def test_refresh_all_models_pulls_full_catalogs(self):
        mgr = self._manager(("alpha", "beta"))
        # the fake /models list includes a non-chat model: it must be
        # filtered out of the conversation pool
        STATE.models = [{"id": "fake-model-1"}, {"id": "fake-model-2"},
                        {"id": "text-embedding-3-small"}]
        out = mgr.refresh_all_models()
        self.assertEqual(out.get("alpha"), 2)
        self.assertEqual(out.get("beta"), 2)
        known = mgr.registry.known_models("alpha")
        self.assertIn("fake-model-1", known)
        self.assertIn("fake-model-2", known)
        self.assertNotIn("text-embedding-3-small", known)
        STATE.models = [{"id": "fake-model-1", "owned_by": "test"},
                        {"id": "fake-model-2", "owned_by": "test"}]

    def test_model_sweep_progresses_through_pool(self):
        mgr = self._manager(("alpha",))
        mgr.registry.refresh("alpha", [{"id": "fake-model-1"},
                                       {"id": "fake-model-2"}])
        STATE.mode = "ok"
        d1 = mgr.test_models("alpha", limit=1)
        self.assertEqual(d1["tested"], 1)
        self.assertEqual(d1["results"][0]["model"], "fake-model-1")
        # second click must move to an UNTESTED model, not retest the
        # first one
        d2 = mgr.test_models("alpha", limit=1)
        self.assertEqual(d2["tested"], 1)
        self.assertEqual(d2["results"][0]["model"], "fake-model-2")

    def test_refresh_single_provider_models(self):
        mgr = self._manager(("alpha",))
        n = mgr.refresh_provider_models("alpha")
        self.assertEqual(n, 2)          # fake /models serves both
        self.assertIn("fake-model-2", mgr.registry.known_models("alpha"))

    def test_stale_saved_fallback_order_is_migrated(self):
        # configs written by older builds keep their old cascade forever
        # (saved values override defaults) - load_config must upgrade
        # the known stale chains to gemini -> groq -> openrouter ->
        # nvidia, strip the removed Arena provider, and lift the old
        # 3-provider cap so the full chain is actually walkable
        import json as _json
        from pathlib import Path
        from ultroncli import config as cfgmod
        cpath = Path(_TMP) / "config.json"
        expect = ["gemini", "groq", "openrouter", "nvidia"]
        for stale in (["openrouter", "gemini"],
                      ["gemini", "nvidia", "groq", "openrouter", "arena"]):
            try:
                cpath.write_text(_json.dumps(
                    {"routing": {"fallback_order": stale,
                                 "max_failover_attempts": 3}}))
                cfgmod.invalidate_cache()
                cfg = cfgmod.load_config()
                self.assertEqual(cfg["routing"]["fallback_order"], expect)
                self.assertEqual(cfg["routing"]["max_failover_attempts"], 4)
            finally:
                if cpath.exists():
                    cpath.unlink()
                cfgmod.invalidate_cache()
        # a custom chain without arena is left alone (user choice is
        # respected); arena itself is stripped from any saved chain
        for custom, cleaned in ((["openrouter", "nvidia"],
                                 ["openrouter", "nvidia"]),
                                (["arena", "gemini"], ["gemini"])):
            try:
                cpath.write_text(_json.dumps(
                    {"routing": {"fallback_order": custom,
                                 "max_failover_attempts": 2}}))
                cfgmod.invalidate_cache()
                cfg = cfgmod.load_config()
                self.assertEqual(cfg["routing"]["fallback_order"], cleaned)
                self.assertEqual(cfg["routing"]["max_failover_attempts"], 2)
            finally:
                if cpath.exists():
                    cpath.unlink()
                cfgmod.invalidate_cache()
        # saved arena provider block / task preference are dropped too
        try:
            cpath.write_text(_json.dumps(
                {"providers": {"arena": {"label": "Arena AI",
                                         "api_key": "sk-old"}},
                 "routing": {"fallback_order": ["arena", "gemini"],
                             "preferences": {"coding": "arena",
                                             "planning": "gemini"}}}))
            cfgmod.invalidate_cache()
            cfg = cfgmod.load_config()
            self.assertNotIn("arena", cfg.get("providers", {}))
            self.assertEqual(cfg["routing"]["fallback_order"], ["gemini"])
            self.assertEqual(cfg["routing"]["preferences"]["coding"],
                             "nvidia")     # built-in default for coding
            self.assertEqual(cfg["routing"]["preferences"]["planning"],
                             "gemini")     # untouched
        finally:
            if cpath.exists():
                cpath.unlink()
            cfgmod.invalidate_cache()
        # stale default output budget lifts to the deep-thinking budget;
        # an explicit non-default value is the user's choice and stays
        for saved_max, expect_max in ((4096, 8192), (2048, 2048)):
            try:
                cpath.write_text(_json.dumps(
                    {"agent": {"max_tokens": saved_max}}))
                cfgmod.invalidate_cache()
                cfg = cfgmod.load_config()
                self.assertEqual(cfg["agent"]["max_tokens"], expect_max)
            finally:
                if cpath.exists():
                    cpath.unlink()
                cfgmod.invalidate_cache()

    def test_tool_call_extras_preserved(self):
        # Gemini requires thought_signature on replayed tool calls;
        # dropping it (old behavior) fails every multi-turn tool chat
        # with HTTP 400
        STATE.use_tools = True
        try:
            mgr = self._manager(("alpha",))
            tools = [{"type": "function", "function": {"name": "list_dir"}}]
            # chat (non-stream) path
            r = mgr.complete_one([{"role": "user", "content": "list"}],
                                 "alpha", tools=tools)
            self.assertEqual(r.tool_calls[0].get("thought_signature"),
                             "sig-abc")
            self.assertEqual(r.tool_calls[0]["function"].get("thought"),
                             "fn-sig")
            # streaming path
            events = list(mgr.stream_one([{"role": "user", "content": "x"}],
                                         "alpha", tools=tools))
            end = [e for e in events if e["type"] == "end"][0]
            self.assertEqual(end["tool_calls"][0].get("thought_signature"),
                             "sig-abc")
            self.assertEqual(end["tool_calls"][0]["function"].get("thought"),
                             "fn-sig")
        finally:
            STATE.use_tools = False

    def test_non_chat_models_filtered_from_live_list(self):
        mgr = self._manager(("alpha",))
        saved = list(STATE.models)
        try:
            STATE.models = saved + [
                {"id": "models/gemini-3.8-live"},
                {"id": "models/gemini-2.5-flash-image"},
                {"id": "bigcode/starcoder2-15b"},
                {"id": "fastino/gliner2-pii"},
                {"id": "models/antigravity-preview-05-2026"},
            ]
            mgr.refresh_provider_models("alpha")
            known = mgr.registry.known_models("alpha")
            for bad in ("models/gemini-3.8-live",
                        "models/gemini-2.5-flash-image",
                        "bigcode/starcoder2-15b",
                        "fastino/gliner2-pii",
                        "models/antigravity-preview-05-2026"):
                self.assertNotIn(bad, known)
            self.assertIn("fake-model-1", known)
        finally:
            STATE.models = saved

    def test_retired_models_are_remembered(self):
        mgr = self._manager(("alpha",))
        mgr.registry.refresh("alpha", [{"id": "fake-model-1"},
                                       {"id": "fake-model-2"}])
        # reset any score an earlier test left behind so the 410 path
        # genuinely fires here (a dead model would be skipped instead)
        mgr.registry.record_score("alpha", "fake-model-1", True, 0)
        STATE.mode = "ok"
        STATE.fail_eol = {"fake-model-1"}
        events = list(mgr.stream([{"role": "user", "content": "hi"}],
                                 provider=""))
        self.assertTrue([e for e in events if e["type"] == "end"],
                        [e for e in events if e["type"] == "error"])
        sc = mgr.registry.scores("alpha")
        self.assertIn("fake-model-1", sc)
        self.assertFalse(sc["fake-model-1"]["ok"])
        self.assertEqual(sc["fake-model-1"]["error"], "retired")
        # the dead model is now ranked LAST (tested-fail bucket)
        ranked = mgr.registry.rank_models("alpha", "tools")
        self.assertEqual(ranked[-1], "fake-model-1")

    def test_permanent_model_error_retires_and_is_skipped(self):
        # "requires terms acceptance" (gated model) must mark the model
        # dead AND the next walk must not retry it - the fix for the
        # failure storm where every attempt repeated the same dead chain
        mgr = self._manager(("alpha",))
        mgr.registry.refresh("alpha", [{"id": "fake-model-1"},
                                       {"id": "fake-model-2"}])
        # reset any score an earlier test left behind so this test
        # genuinely exercises the permanent-failure path
        mgr.registry.record_score("alpha", "fake-model-1", True, 0)
        STATE.mode = "ok"
        STATE.fail_terms = {"fake-model-1"}
        events = list(mgr.stream([{"role": "user", "content": "hi"}],
                                 provider=""))
        self.assertTrue([e for e in events if e["type"] == "end"],
                        [e for e in events if e["type"] == "error"])
        sc = mgr.registry.scores("alpha")
        self.assertIn("fake-model-1", sc)
        self.assertEqual(sc["fake-model-1"]["error"], "retired")
        self.assertIn("fake-model-1", mgr.registry.dead_models("alpha"))
        # second conversation: the gated model is skipped entirely
        STATE.requests.clear()
        events2 = list(mgr.stream([{"role": "user", "content": "hi again"}],
                                  provider=""))
        self.assertTrue([e for e in events2 if e["type"] == "end"],
                        [e for e in events2 if e["type"] == "error"])
        tried = [r.get("model") for r in STATE.requests]
        self.assertNotIn("fake-model-1", tried, tried)
        self.assertIn("fake-model-2", tried, tried)

    def test_models_prefix_normalized_on_refresh(self):
        # Google's /models returns "models/gemini-..." ids - they must
        # be normalized so they match the static catalog and score keys
        mgr = self._manager(("alpha",))
        mgr.registry.refresh("alpha", [{"id": "models/gemini-x"},
                                       {"id": "models/gemini-x"},
                                       {"id": "bare-model"}])
        known = mgr.registry.known_models("alpha")
        self.assertIn("gemini-x", known)
        self.assertNotIn("models/gemini-x", known)
        self.assertEqual(known.count("gemini-x"), 1)
        self.assertIn("bare-model", known)

    def test_reasoning_stream_events(self):
        # delta.reasoning chunks surface as {"type":"reasoning"} events
        # so the UI can render the always-on deep-thinking process
        STATE.thinking = True
        try:
            mgr = self._manager(("alpha",))
            events = list(mgr.stream_one([{"role": "user", "content": "x"}],
                                         "alpha"))
            types = [e["type"] for e in events]
            self.assertIn("reasoning", types)
            r = [e for e in events if e["type"] == "reasoning"][0]
            self.assertIn("think", r["text"])
            # the answer still streams normally alongside it
            self.assertIn("delta", types)
            self.assertIn("end", types)
        finally:
            STATE.thinking = False

    def test_message_level_thought_signature_on_end_event(self):
        # some gateways attach the signature at message level instead
        # of per tool call - it must reach the end event (and history)
        STATE.use_tools = True
        try:
            mgr = self._manager(("alpha",))
            tools = [{"type": "function", "function": {"name": "list_dir"}}]
            events = list(mgr.stream_one([{"role": "user", "content": "x"}],
                                         "alpha", tools=tools))
            end = [e for e in events if e["type"] == "end"][0]
            self.assertEqual(end.get("thought_signature"), "msg-sig-1")
            # per-call signature still wins where present
            self.assertEqual(end["tool_calls"][0].get("thought_signature"),
                             "sig-abc")
        finally:
            STATE.use_tools = False

    def test_complete_failover_json_validation(self):
        STATE.mode = "invalid"   # alpha returns HTML -> invalid output
        mgr = self._manager(("alpha", "beta"), dead=("beta",))
        with self.assertRaises(Exception):
            mgr.complete([{"role": "user", "content": "x"}],
                         provider="", json_mode=True)
        self.assertGreaterEqual(mgr.health.state("alpha").total_errors, 1)


# ==========================================================================
class TestRouter(FakeAPIServer):
    def setUp(self):
        super().setUp()
        STATE.mode = "ok"
        STATE.requests.clear()

    def test_complexity_analyzer(self):
        from ultroncli.ai.router import TaskComplexityAnalyzer
        a = TaskComplexityAnalyzer()
        r = a.analyze("hello")
        self.assertEqual(r["complexity"], 1)
        self.assertIn("conversation", r["types"])
        r = a.analyze("architect a distributed system with deep reasoning")
        self.assertGreaterEqual(r["complexity"], 3)
        r = a.analyze("debug this traceback:\n```python\n"
                      "Traceback (most recent call last):")
        self.assertIn("debugging", r["types"])
        r = a.analyze("open VS Code, create a project, run it, then verify "
                      "and check the output and install dependencies and "
                      "after that run tests and report")
        self.assertGreaterEqual(r["complexity"], 4)
        self.assertIn("agent", r["types"])

    def test_default_preference_table(self):
        from ultroncli.ai.router import DEFAULT_PREFERENCES
        expected = {"conversation": "groq", "reasoning": "gemini",
                    "planning": "gemini", "coding": "nvidia",
                    "repo_analysis": "nvidia", "debugging": "gemini",
                    "code_explanation": "groq", "vision": "gemini",
                    "transcription": "groq", "experiment": "nvidia",
                    "alternative": "openrouter", "tool_selection": "gemini",
                    "agent": "gemini"}
        for k, v in expected.items():
            self.assertEqual(DEFAULT_PREFERENCES[k], v, k)

    def test_cascade_order(self):
        # gemini -> groq -> openrouter -> nvidia (unconfigured
        # skipped), default provider (gemini) leads
        cfg = self._cfg(("gemini", "nvidia", "groq", "openrouter"))
        from ultroncli.ai.manager import AIProviderManager
        mgr = AIProviderManager(cfg)
        d = mgr.route("hello there", purpose="conversation")
        self.assertEqual(d.provider, "gemini")
        self.assertEqual(d.candidates,
                         ["gemini", "groq", "openrouter", "nvidia"])
        # task type no longer changes the provider order in cascade mode
        d = mgr.route("refactor this repository", purpose="repo_analysis")
        self.assertEqual(d.candidates,
                         ["gemini", "groq", "openrouter", "nvidia"])

    def test_cascade_skips_unconfigured(self):
        cfg = self._cfg(("groq", "openrouter"))   # provider = groq (lead)
        from ultroncli.ai.manager import AIProviderManager
        mgr = AIProviderManager(cfg)
        d = mgr.route("hello", purpose="conversation")
        self.assertEqual(d.candidates, ["groq", "openrouter"])

    def test_task_strategy_uses_preference_table(self):
        cfg = self._cfg(("gemini", "groq", "nvidia", "openrouter"),
                        routing={"strategy": "task"})
        from ultroncli.ai.manager import AIProviderManager
        mgr = AIProviderManager(cfg)
        d = mgr.route("hello there", purpose="conversation")
        self.assertEqual(d.provider, "groq")
        d = mgr.route("deep multi-step planning problem", purpose="planning")
        self.assertEqual(d.provider, "gemini")
        d = mgr.route("refactor this repository", purpose="repo_analysis")
        self.assertEqual(d.provider, "nvidia")
        d = mgr.route("try nemotron for this experiment", purpose="experiment")
        self.assertEqual(d.provider, "nvidia")

    def test_manual_override(self):
        cfg = self._cfg(("gemini", "groq"))
        from ultroncli.ai.manager import AIProviderManager
        mgr = AIProviderManager(cfg)
        d = mgr.route("anything", manual_provider="groq")
        self.assertTrue(d.manual)
        self.assertEqual(d.provider, "groq")
        with self.assertRaises(RuntimeError):
            mgr.route("x", manual_provider="not-configured")

    def test_unhealthy_provider_sinks_in_candidates(self):
        cfg = self._cfg(("groq", "gemini"))
        from ultroncli.ai.manager import AIProviderManager
        mgr = AIProviderManager(cfg)
        mgr.health.mark_unhealthy("groq", seconds=120)
        d = mgr.route("hello", purpose="conversation")
        self.assertEqual(d.provider, "gemini")     # groq preferred but sick
        self.assertIn("groq", d.candidates)        # still a fallback candidate
        self.assertIn("temporarily unhealthy", d.reason)

    def test_no_provider_configured_error(self):
        from ultroncli.ai.manager import AIProviderManager
        cfg = {"provider": "gemini", "providers": {
            "gemini": {"api_key": "", "base_url": "", "model": ""}},
            "routing": {}, "pc": {}, "security": {}, "agent": {}}
        mgr = AIProviderManager(cfg)
        with self.assertRaises(RuntimeError) as ctx:
            mgr.route("hello")
        self.assertIn("No AI provider configured", str(ctx.exception))

    def test_budget_blocks_when_exhausted(self):
        from ultroncli.ai.health import QuotaTracker
        q = QuotaTracker()
        q.add("gemini", 999999999)
        self.assertFalse(q.can_spend(1000))
        self.assertEqual(q.remaining(1000), 0)


# ==========================================================================
class TestValidator(FakeAPIServer):
    def test_error_markers(self):
        from ultroncli.ai.validator import ResponseValidator
        v = ResponseValidator()
        self.assertFalse(v.validate_text("Internal server error")[0])
        self.assertFalse(v.validate_text("<html>oops</html>")[0])
        self.assertFalse(v.validate_text("")[0])
        self.assertTrue(v.validate_text("A useful, real answer.")[0])

    def test_json_parse(self):
        from ultroncli.ai.validator import ResponseValidator
        v = ResponseValidator()
        ok, _, data = v.parse_json('```json\n{"a": 1}\n```')
        self.assertTrue(ok)
        self.assertEqual(data, {"a": 1})
        ok, _, _ = v.parse_json("not json at all")
        self.assertFalse(ok)

    def test_tool_call_validation(self):
        from ultroncli.ai.validator import ResponseValidator
        v = ResponseValidator()
        good = [{"id": "1", "type": "function",
                 "function": {"name": "list_dir", "arguments": '{"path":"."}'}}]
        self.assertTrue(v.validate_tool_calls(good, {"list_dir"})[0])
        bad = [{"id": "1", "type": "function",
                "function": {"name": "nope", "arguments": "{}"}}]
        self.assertFalse(v.validate_tool_calls(bad, {"list_dir"})[0])
        broken = [{"id": "1", "type": "function",
                   "function": {"name": "list_dir", "arguments": "{oops"}}]
        self.assertFalse(v.validate_tool_calls(broken, {"list_dir"})[0])

    def test_answer_comparator(self):
        from ultroncli.ai.validator import AnswerComparator
        c = AnswerComparator()
        verdict = c.compare([
            {"provider": "a", "text": "short"},
            {"provider": "b", "text": "A much longer, detailed answer with "
                                      "steps:\n1. do this\n2. do that\n"
                                      "```code```"},
            {"provider": "c", "error": "timeout"},
        ])
        self.assertEqual(verdict["best"]["provider"], "b")
        self.assertEqual(verdict["ranking"][2]["provider"], "c")


# ==========================================================================
class TestHealthQuotaUsage(FakeAPIServer):
    def test_health_persistence(self):
        from ultroncli.ai.health import ProviderHealthMonitor
        h1 = ProviderHealthMonitor()
        h1.record_ok("gemini", 120, {"prompt_tokens": 10,
                                     "completion_tokens": 5})
        h1.record_error("gemini", "boom", 500)
        h2 = ProviderHealthMonitor()   # reload from disk
        st = h2.state("gemini")
        self.assertEqual(st.total_ok, 1)
        self.assertEqual(st.total_errors, 1)
        self.assertEqual(st.avg_latency_ms, 120)
        self.assertEqual(st.tokens_prompt, 10)

    def test_three_errors_mark_unhealthy(self):
        from ultroncli.ai.health import ProviderHealthMonitor
        h = ProviderHealthMonitor()
        for _ in range(3):
            h.record_error("groq", "fail", 500)
        self.assertFalse(h.is_available("groq"))
        h.record_ok("groq", 50)
        self.assertTrue(h.is_available("groq"))

    def test_usage_log_written(self):
        from ultroncli.ai.health import TokenUsageTracker
        t = TokenUsageTracker()
        t.record("gemini", "m", {"total_tokens": 42}, 100)
        tail = t.tail(5)
        self.assertTrue(any(e.get("usage", {}).get("total_tokens") == 42
                            for e in tail))


# ==========================================================================
class TestParallel(FakeAPIServer):
    def setUp(self):
        super().setUp()
        STATE.mode = "ok"
        STATE.requests.clear()

    def test_parallel_compare_two_providers(self):
        mgr = self._manager(("alpha", "beta"))
        result = mgr.parallel_compare(
            [{"role": "user", "content": "explain routing"}],
            providers=["alpha", "beta"], synthesize=False)
        self.assertTrue(result["ok"])
        self.assertEqual(result["valid_count"], 2)
        self.assertEqual(len(result["answers"]), 2)
        self.assertIn("best", result)

    def test_parallel_blocked_by_budget(self):
        from ultroncli.ai.health import QuotaTracker
        q = QuotaTracker()
        q.add("alpha", 10 ** 12)      # blow the daily budget
        mgr = self._manager(("alpha", "beta"),
                            routing={"daily_token_budget": 1000})
        result = mgr.parallel_compare(
            [{"role": "user", "content": "x"}], providers=["alpha", "beta"])
        self.assertFalse(result["ok"])
        self.assertIn("budget", result["error"].lower())

    def test_parallel_skips_unhealthy(self):
        mgr = self._manager(("alpha", "beta"))
        mgr.health.mark_unhealthy("beta", seconds=600)
        result = mgr.parallel_compare(
            [{"role": "user", "content": "x"}], providers=["alpha", "beta"])
        self.assertEqual(result["used_providers"], ["alpha"])


# ==========================================================================
class TestManagerStatus(FakeAPIServer):
    def test_status_payload_for_ui(self):
        cfg = self._cfg(("alpha", "beta"))
        cfg["routing"] = {"enabled": True, "daily_token_budget": 1000}
        from ultroncli.ai.manager import AIProviderManager
        mgr = AIProviderManager(cfg)
        st = mgr.status()
        self.assertEqual(len(st["providers"]), 2)
        for p in st["providers"]:
            self.assertIn("health", p)
            self.assertIn("capabilities", p)
            self.assertFalse(p["key_hint"].startswith("test-key"))
        self.assertIn("routing", st)
        self.assertIn("quota", st)
        self.assertIn("recent_errors", st)

    def test_test_provider_reports_latency(self):
        mgr = self._manager(("alpha",))
        r = mgr.test_provider("alpha")
        self.assertTrue(r["ok"], r)
        self.assertIn("latency_ms", r)
        r2 = mgr.test_provider("gemini")   # not configured
        self.assertFalse(r2["ok"])
        self.assertIn("No API key", r2["message"])


class TestSecurity(unittest.TestCase):
    def setUp(self):
        os.environ["ULTRON_UDATA"] = _TMP

    def test_redaction(self):
        from ultroncli.security import redact
        self.assertIn("[REDACTED]", redact("Bearer sk-abcdef1234567890abcd"))
        self.assertIn("[REDACTED]", redact("key nvapi-1234567890abcdefghij"))
        self.assertIn("[REDACTED]", redact("gsk_secretsecretsecret"))
        self.assertNotIn("[REDACTED]", redact("ordinary text"))

    def test_encrypt_roundtrip_or_honest_fallback(self):
        from ultroncli.security import (HAVE_CRYPTO, decrypt_value,
                                        encrypt_value)
        secret = "super-secret-key-123456"
        out = encrypt_value(secret)
        if HAVE_CRYPTO:
            self.assertTrue(out.startswith("enc:v1:"))
            self.assertNotIn(secret, out)
            self.assertEqual(decrypt_value(out), secret)
        else:
            # honest: no fake encryption - value unchanged
            self.assertEqual(out, secret)

    def test_config_encryption_on_disk_when_available(self):
        from ultroncli.config import load_config, save_config
        from ultroncli.security import HAVE_CRYPTO, config_file_path
        cfg = load_config()
        cfg.setdefault("providers", {}).setdefault("groq", {})
        cfg["providers"]["groq"]["api_key"] = "gsk_disktestkey1234567"
        save_config(cfg)
        raw = config_file_path().read_text(encoding="utf-8")
        if HAVE_CRYPTO:
            self.assertNotIn("gsk_disktestkey1234567", raw)
            self.assertIn("enc:v1:", raw)
        else:
            self.assertIn("gsk_disktestkey1234567", raw)
        # runtime load still yields plaintext
        self.assertEqual(load_config()["providers"]["groq"]["api_key"],
                         "gsk_disktestkey1234567")
        cfg["providers"]["groq"]["api_key"] = ""
        save_config(cfg)


class TestMultimodalPassthrough(FakeAPIServer):
    def test_image_content_reaches_api(self):
        STATE.mode = "ok"
        STATE.chunked = False
        STATE.requests.clear()
        mgr = self._manager(("alpha",))
        img = ("data:image/png;base64,"
               "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlE"
               "QVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
        mgr.complete_one([{"role": "user", "content": [
            {"type": "text", "text": "what is in this image?"},
            {"type": "image_url", "image_url": {"url": img}},
        ]}], "alpha", capability="vision")
        sent = STATE.requests[-1]["messages"][0]["content"]
        self.assertIsInstance(sent, list)
        self.assertEqual(sent[0]["type"], "text")
        self.assertEqual(sent[1]["type"], "image_url")
        self.assertIn("base64", sent[1]["image_url"]["url"])


if __name__ == "__main__":
    unittest.main()
