"""End-to-end CLI tests against a local Chat Completions server."""

import json
import os
from pathlib import Path
import select
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = Path(__file__).resolve().parents[1]


def event(payload):
    return b"data: " + json.dumps(payload).encode() + b"\r\n\r\n"


CITATION = {"type": "url_citation", "url_citation": {"url": "https://example.test/doc"}}
REPLY = (
    b": OPENROUTER PROCESSING\r\n\r\n"
    + event({"choices": [{"delta": {"content": "first\n\n"}}]})
    + event({"choices": [{"delta": {"content": "second", "annotations": [CITATION]}}]})
    + event({"choices": [{"delta": {"annotations": [CITATION]}, "finish_reason": "stop"}]})
    + event({"choices": [], "usage": {"total_tokens": 4}})
    + b"data: [DONE]\r\n\r\n"
)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.requests.append((
            self.path, self.headers.get("Authorization"),
            json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
        ))
        status, reply = self.server.reply
        self.send_response(status)
        self.send_header("Content-Type", "text/event-stream" if status == 200 else "application/json")
        self.end_headers()
        self.wfile.write(reply)
        if self.server.pause_after_reply is not None:
            self.wfile.flush()
            if self.server.pause_after_reply.wait(5):
                self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *_args):
        pass


class LLMTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.thread.join)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        workspace = self.enterContext(tempfile.TemporaryDirectory())
        self.server.requests = []
        self.server.reply = (200, REPLY)
        self.server.pause_after_reply = None
        self.base = f"http://127.0.0.1:{self.server.server_port}/v1"
        self.env = {
            "PATH": os.environ["PATH"], "HOME": workspace,
            "AMBERCLI_NO_UPDATE_CHECK": "1", "NO_PROXY": "127.0.0.1",
        }
        # Route only the production OpenRouter URL to the test server. Use real
        # curl for the HTTP exchange and test the custom URL without this shim.
        shim_dir = Path(workspace) / "bin"
        shim_dir.mkdir()
        shim = shim_dir / "curl"
        shim.write_text(f'''#!/usr/bin/env bash
args=()
for arg; do
    case "$arg" in
        https://openrouter.ai/api/v1/chat/completions) arg={self.base}/chat/completions ;;
    esac
    args+=("$arg")
done
exec {shlex.quote(shutil.which("curl"))} "${{args[@]}}"
''')
        shim.chmod(0o700)
        self.openrouter_env = {
            "PATH": f"{shim_dir}:{self.env['PATH']}", "OPENROUTER_API_KEY": "fixture-openrouter-key",
        }
        self.local_env = {"AMBERCLI_BASE_URL": self.base + "/", "AMBERCLI_MODEL": "local-model"}

    def cli(self, command, *args, stdin="", env=None):
        script = ROOT / ("amber" if command == "amber" else f"tools/{command}")
        return subprocess.run([script, *args], input=stdin, text=True, capture_output=True,
                              env=self.env | (env or {}), timeout=10)

    def test_ask_enables_openrouter_search_by_default(self):
        result = self.cli("ask", "question", stdin="context", env=self.openrouter_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("first\n\nsecond\n"), result.stdout)
        self.assertEqual(result.stdout.count("https://example.test/doc"), 2)  # title fallback + URL
        (path, auth, body), = self.server.requests
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(auth, "Bearer fixture-openrouter-key")
        self.assertEqual(body["plugins"], [{"id": "web", "enabled": True}])
        self.assertEqual(body["model"], "openai/gpt-6.2-sol")
        self.assertIs(body["stream"], True)
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertEqual(body["messages"][1], {
            "role": "user", "content": "question\n\n--- context (stdin) ---\ncontext",
        })

    def test_no_search_disables_openrouter_plugin_and_online_suffix(self):
        result = self.cli("ask", "--no-search", "--raw", "-m", "vendor/model:online", "question",
                          env=self.openrouter_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "first\n\nsecond\n")
        (_, _, body), = self.server.requests
        self.assertEqual(body["plugins"], [{"id": "web", "enabled": False}])
        self.assertEqual(body["model"], "vendor/model")

    def test_options_are_only_read_before_the_question(self):
        capture = {"AMBERCLI_QQ_CAPTURE_CMD": "printf screen", "AMBERCLI_QQ_PROMPT_MARKER": "nova@host"}
        cases = [
            ("ask", ["--raw", "what", "does", "-m", "do", "--no-search"], {}, "what does -m do --no-search"),
            ("ask", ["--raw", "--", "-v", "means?"], {}, "-v means?"),
            ("qq", ["--raw", "why", "--no-search", "-h"], capture, "why --no-search -h"),
        ]
        for tool, args, env, question in cases:
            with self.subTest(tool=tool, args=args):
                self.server.requests = []
                result = self.cli(tool, *args, env=self.openrouter_env | env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "first\n\nsecond\n")  # --raw before the question applied
                (_, _, body), = self.server.requests
                self.assertTrue(body["messages"][1]["content"].startswith(question), body["messages"][1])
                self.assertEqual(body["plugins"], [{"id": "web", "enabled": True}])
                self.assertEqual(body["model"], "openai/gpt-6.2-sol")

    def test_custom_endpoint_gets_no_openrouter_fields_or_key(self):
        result = self.cli("ask", "question", env=self.local_env | {"OPENROUTER_API_KEY": "not-for-local"})
        self.assertEqual(result.returncode, 0, result.stderr)
        (path, auth, body), = self.server.requests
        self.assertEqual(path, "/v1/chat/completions")
        self.assertIsNone(auth)
        self.assertEqual(set(body), {"messages", "model", "stream"})
        self.assertEqual(body["model"], "local-model")

    def test_chat_controls_are_encoded_in_raw_text_citations_and_errors(self):
        citation = {"url_citation": {"title": "café\x1b\u009b", "url": "https://example.test/\x7f"}}
        self.server.reply = (200, event({
            "choices": [{"delta": {"content": "日本語\x00\x1b\ntext", "annotations": [citation]},
                         "finish_reason": "stop"}],
        }))
        result = self.cli("ask", stdin="context", env=self.local_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("日本語[control][control]\ntext", result.stdout)
        self.assertIn("café[control][control] -- https://example.test/[control]", result.stdout)
        raw = self.cli("ask", "--raw", stdin="context", env=self.local_env)
        self.assertEqual(raw.stdout, "日本語[control][control]\ntext\n")

        self.server.reply = (400, b'{"error":{"message":"request\\u001b\\u009b failed"}}')
        error = self.cli("ask", stdin="context", env=self.local_env)
        self.assertEqual(error.returncode, 1)
        self.assertIn("request[control][control] failed", error.stderr)

    def test_chat_passes_credentials_and_stdin_context_outside_child_argv(self):
        bin_dir = Path(self.env["HOME"]) / "bin"
        scratch = Path(self.env["HOME"]) / "scratch"
        scratch.mkdir()
        for name in ("curl", "jq"):
            executable = shutil.which(name)
            shim = bin_dir / name
            shim.write_text(f"""#!/usr/bin/env python3
import os, stat, sys
assert not any("fixture-private-" in arg for arg in sys.argv)
assert "AMBERCLI_API_KEY" not in os.environ
if {name!r} == "curl":
    request = sys.argv[sys.argv.index("--data-binary") + 1][1:]
    assert stat.S_IMODE(os.stat(request).st_mode) == 0o600
os.execv({executable!r}, [{executable!r}, *sys.argv[1:]])
""")
            shim.chmod(0o700)
        result = self.cli("ask", stdin="fixture-private-context", env=self.local_env | {
            "AMBERCLI_API_KEY": "fixture-private-key", "PATH": f"{bin_dir}:{self.env['PATH']}",
            "TMPDIR": str(scratch),
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        (_, header, body), = self.server.requests
        self.assertEqual(header, "Bearer fixture-private-key")
        self.assertEqual(body["messages"][1]["content"], "fixture-private-context")
        self.assertEqual(list(scratch.iterdir()), [])

    def test_chat_removes_request_file_after_term(self):
        scratch = Path(self.env["HOME"]) / "scratch"
        scratch.mkdir()
        self.server.pause_after_reply = threading.Event()
        try:
            with subprocess.Popen(
                [ROOT / "tools/ask", "--raw"], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                env=self.env | self.local_env | {"TMPDIR": str(scratch)},
            ) as process:
                try:
                    process.stdin.write(b"fixture context\n")
                    process.stdin.close()
                    ready, _, _ = select.select([process.stdout], [], [], 3)
                    self.assertTrue(ready)
                    self.assertTrue(os.read(process.stdout.fileno(), 128).startswith(b"first"))
                    self.assertEqual(len(list(scratch.iterdir())), 1)
                    os.killpg(process.pid, signal.SIGTERM)
                    self.assertEqual(process.wait(timeout=5), 143)
                    self.assertEqual(list(scratch.iterdir()), [])
                finally:
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
        finally:
            self.server.pause_after_reply.set()

    def test_qq_scrubs_an_openrouter_key_and_its_invocation(self):
        secret = "sk-or-v1-0123456789abcdef"
        project_key = "sk-proj-0123456789abcdef"
        capture = f"failure\nkey={secret}\nproject={project_key}\nnova@host $ qq\n"
        result = self.cli("qq", env=self.openrouter_env | {
            "AMBERCLI_QQ_CAPTURE_CMD": f"printf %s {shlex.quote(capture)}",
            "AMBERCLI_QQ_PROMPT_MARKER": "nova@host",
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        (_, _, body), = self.server.requests
        self.assertEqual(body["plugins"], [{"id": "web", "enabled": True}])
        prompt = body["messages"][1]["content"]
        self.assertIn("failure\nkey=sk-or-v1-...", prompt)
        self.assertNotIn(secret, prompt)
        self.assertNotIn(project_key, prompt)
        self.assertNotIn("nova@host", prompt)

    def test_http_json_error_is_reported_without_echoing_api_key(self):
        self.server.reply = (401, b'{"error":{"message":"Rejected fixture-local-key"}}')
        result = self.cli("ask", "question", env=self.local_env | {"AMBERCLI_API_KEY": "fixture-local-key"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("401", result.stderr)
        self.assertIn("Rejected", result.stderr)
        self.assertNotIn("fixture-local-key", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.server.requests[0][1], "Bearer fixture-local-key")

    def test_error_after_partial_response_is_a_failure(self):
        self.server.reply = (200, event({"choices": [{"delta": {"content": "partial"}}]})
                             + event({"error": {"message": "Upstream failed"}}))
        result = self.cli("ask", "--raw", "question", env=self.local_env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Upstream failed", result.stderr)
        self.assertIn("partial", result.stdout)

    def test_raw_output_is_available_before_the_server_finishes(self):
        self.server.reply = (200, event({"choices": [{"delta": {"content": "early"}}]}))
        release = self.server.pause_after_reply = threading.Event()
        with subprocess.Popen([ROOT / "tools/ask", "--raw", "question"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=self.env | self.local_env) as process:
            try:
                readable, _, _ = select.select([process.stdout], [], [], 3)
                self.assertTrue(readable, "output buffered until the end of the response")
                self.assertEqual(os.read(process.stdout.fileno(), 64), b"early")
                self.assertIsNone(process.poll())
            finally:
                release.set()
                stdout, stderr = process.communicate(timeout=7)
            self.assertEqual(process.returncode, 0, stderr)
            self.assertEqual(stdout, b"\n")

    def test_empty_and_truncated_streams_fail(self):
        for reply, error in [(b"data: [DONE]\n\n", "empty response"),
                             (event({"choices": [{"delta": {"content": "truncated"}}]}), "incomplete")]:
            with self.subTest(error=error):
                self.server.reply = (200, reply)
                result = self.cli("ask", "question", env=self.local_env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)

    def test_saved_config_works_without_touching_legacy_values(self):
        config = Path(self.env["HOME"]) / ".config/amber/env"
        config.parent.mkdir(parents=True)
        config.write_text("GEMINI_API_KEY='old-key'\nGITHUB_TOKEN='unrelated'\n")
        for key, value in [("baseurl", self.base), ("apikey", "fixture-key"), ("model", "fixture-model")]:
            result = self.cli("amber", "config", "set", key, value)
            self.assertEqual(result.returncode, 0, result.stderr)
        result = self.cli("ask", "question")
        self.assertEqual(result.returncode, 0, result.stderr)
        (_, auth, body), = self.server.requests
        self.assertEqual(auth, "Bearer fixture-key")
        self.assertEqual(body["model"], "fixture-model")
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        self.assertIn("GEMINI_API_KEY='old-key'", config.read_text())
        self.assertIn("GITHUB_TOKEN='unrelated'", config.read_text())

    def test_multiline_sse_event(self):
        self.server.reply = (200, b'data: {"choices":[\r\n: ping\r\n'
                             b'data: {"delta":{"content":"split"}}]}\r\n\r\n'
                             b'data: [DONE]\r\n\r\n')
        result = self.cli("ask", "--raw", "question", env=self.local_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "split\n")

    def test_saved_api_key_does_not_follow_base_url_change(self):
        result = self.cli("amber", "config", "set", "apikey", "fixture-openrouter-key")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.cli("amber", "config", "set", "baseurl", self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.cli("ask", "question", env=self.local_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(self.server.requests[0][1])
        result = self.cli("ask", "question", env={
            "AMBERCLI_BASE_URL": "", "PATH": self.openrouter_env["PATH"],
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.requests[1][1], "Bearer fixture-openrouter-key")

    def test_explicit_empty_api_key_overrides_saved_api_key(self):
        result = self.cli("amber", "config", "set", "apikey", "saved-local-key", env=self.local_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.cli("ask", "question", env=self.local_env | {"AMBERCLI_API_KEY": ""})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(self.server.requests[0][1])

    def test_openrouter_requires_key_before_call(self):
        env = {"PATH": self.openrouter_env["PATH"]}
        result = self.cli("ask", "question", env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("amber set apikey", result.stderr)
        self.assertEqual(self.server.requests, [])


if __name__ == "__main__":
    unittest.main()
