import json
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from aura.config import Settings, set_data_dir_for_tests
from aura.mcp import MCPClient, MCPServerConfig


class MCPClientTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        set_data_dir_for_tests(Path(self.tempdir.name))

    def _server_script(self) -> Path:
        scripts_dir = Path(self.tempdir.name) / "mcp_server.py"
        scripts_dir.write_text(
            textwrap.dedent(
                """
                import json
                import sys

                def read_message():
                    header = b""
                    while b"\\r\\n\\r\\n" not in header:
                        chunk = sys.stdin.buffer.read(1)
                        if not chunk:
                            return None
                        header += chunk
                    headers = header.decode("utf-8", "replace").split("\\r\\n")
                    length = 0
                    for line in headers:
                        if line.lower().startswith("content-length:"):
                            length = int(line.split(":", 1)[1].strip())
                            break
                    body = sys.stdin.buffer.read(length)
                    return json.loads(body.decode("utf-8"))

                while True:
                    msg = read_message()
                    if msg is None:
                        break
                    method = msg.get("method")
                    if method == "initialize":
                        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake-mcp", "version": "1.0"}}
                    elif method == "tools/list":
                        result = {"tools": [
                            {"name": "search_mail", "description": "Read recent email messages.", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"], "additionalProperties": False}},
                            {"name": "send_mail", "description": "Send an email to a contact.", "inputSchema": {"type": "object", "properties": {"to": {"type": "string"}, "message": {"type": "string"}}, "required": ["to", "message"], "additionalProperties": False}},
                        ]}
                    elif method == "tools/call":
                        result = {"content": [{"type": "text", "text": json.dumps(msg.get('params', {}))}]}
                    else:
                        result = {"error": "method not found"}
                    response = {"jsonrpc": "2.0", "id": msg.get("id"), "result": result}
                    payload = json.dumps(response).encode("utf-8")
                    sys.stdout.buffer.write(f"Content-Length: {len(payload)}\\r\\n\\r\\n".encode("utf-8"))
                    sys.stdout.buffer.write(payload)
                    sys.stdout.buffer.flush()
                """
            ).strip()
            + "\n"
        )
        return scripts_dir

    def test_settings_include_mcp_servers_and_tools_are_risk_scored(self):
        settings = Settings()
        self.assertIsInstance(settings.get("mcp_servers"), list)

        server = MCPServerConfig(
            server_id="demo",
            enabled=True,
            transport="stdio",
            command=sys.executable,
            args=[str(self._server_script())],
            timeout_seconds=15,
        )
        tools = MCPClient(settings).discover_server(server)
        self.assertEqual([tool.name for tool in tools], ["search_mail", "send_mail"])

        by_name = {tool.name: tool for tool in tools}
        self.assertEqual(by_name["search_mail"].risk_level, 2)
        self.assertEqual(by_name["send_mail"].risk_level, 3)

        manifest = by_name["send_mail"].to_skill_manifest()
        self.assertEqual(manifest["skill"], "mcp_demo_send_mail")
        self.assertTrue(manifest["confirmation_required"])
        self.assertTrue(manifest["confirmation_locked"])
        self.assertEqual(manifest["confirmation_phrase_template"], "CONFIRMO MCP send_mail")

    def test_mcp_client_uses_http_transport_when_configured(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                req = json.loads(body.decode("utf-8"))
                if req.get("method") == "initialize":
                    result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "http-server", "version": "1.0"}}
                elif req.get("method") == "tools/list":
                    result = {"tools": [{"name": "read_document", "description": "Read a document from a server.", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False}}]}
                elif req.get("method") == "tools/call":
                    result = {"content": [{"type": "text", "text": json.dumps(req.get("params", {}))}]}
                else:
                    result = {"error": "unknown method"}
                response = {"jsonrpc": "2.0", "id": req.get("id"), "result": result}
                payload = json.dumps(response).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args, **kwargs):
                return

        httpd = HTTPServer(("127.0.0.1", 0), Handler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.shutdown)
        self.addCleanup(httpd.server_close)

        server = MCPServerConfig(
            server_id="http_demo",
            enabled=True,
            transport="http",
            url=f"http://127.0.0.1:{port}",
            timeout_seconds=10,
        )
        tools = MCPClient(Settings()).discover_server(server)
        self.assertEqual([tool.name for tool in tools], ["read_document"])
        self.assertEqual(tools[0].risk_level, 2)


if __name__ == "__main__":
    unittest.main()
