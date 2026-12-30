# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""The local server: who may use it, and that each route reaches the Api.

What each Api method does is tested in test_interface_api.py.
"""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import uvicorn
from fastapi.testclient import TestClient

import config
from interface import api, server
from interface.api import InvalidInput, LocalServerDown, NotFound, RejectedKey, Unavailable

LOCAL = "http://127.0.0.1"
TOKEN = "launch-token"


def client(app):
    return TestClient(app, base_url=LOCAL, follow_redirects=False)


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.api = MagicMock()
        self.api.list_conversations.return_value = []
        self.client = client(server.create_app(TOKEN, web_dir=None, api=self.api))

    def test_refuses_the_api_without_the_token(self):
        self.assertEqual(self.client.get("/api/conversations").status_code, 401)

    def test_refuses_a_wrong_token(self):
        response = self.client.get("/api/conversations", headers={server.TOKEN_HEADER: "nope"})

        self.assertEqual(response.status_code, 401)

    def test_accepts_the_token_header(self):
        response = self.client.get("/api/conversations", headers={server.TOKEN_HEADER: TOKEN})

        self.assertEqual(response.status_code, 200)

    def test_accepts_the_token_cookie(self):
        self.client.cookies.set(f"{server.TOKEN_COOKIE}_80", TOKEN)

        self.assertEqual(self.client.get("/api/conversations").status_code, 200)

    def test_health_needs_no_token(self):
        # The launcher polls it while the server starts, like Streamlit's.
        self.assertEqual(self.client.get("/api/health").json(), {"ok": True})

    def test_page_with_token_sets_a_cookie_and_drops_the_token_from_the_address(self):
        response = self.client.get(f"/chat?token={TOKEN}&x=1")

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/chat?x=1")
        cookie = response.headers["set-cookie"]
        self.assertIn(f"{server.TOKEN_COOKIE}_80={TOKEN}", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)

    def test_browser_can_use_the_api_after_opening_the_token_address(self):
        self.client.get(f"/?token={TOKEN}")

        self.assertEqual(self.client.get("/api/conversations").status_code, 200)

    def test_page_with_a_wrong_token_sets_no_cookie(self):
        response = self.client.get("/?token=nope")

        self.assertEqual(response.status_code, 401)
        self.assertNotIn("set-cookie", response.headers)

    def test_two_servers_on_different_ports_keep_their_own_cookies(self):
        # Browsers send a 127.0.0.1 cookie to every port.
        names = []
        for port in (8001, 8002):
            response = self.client.get(
                f"/?token={TOKEN}", headers={"host": f"127.0.0.1:{port}"}
            )
            names.append(response.headers["set-cookie"].split("=")[0])

        self.assertEqual(names, ["localrag_token_8001", "localrag_token_8002"])

    def test_refuses_pages_from_other_addresses_even_with_the_cookie(self):
        # Another port on 127.0.0.1 is the same "site", so SameSite allows it.
        headers = {server.TOKEN_HEADER: TOKEN, "host": "127.0.0.1:8765"}
        for origin, status in (
            ("http://127.0.0.1:8765", 200),
            ("http://127.0.0.1:3000", 403),
            ("https://evil.example", 403),
            ("null", 403),
        ):
            response = self.client.get(
                "/api/conversations", headers={**headers, "origin": origin}
            )
            self.assertEqual(response.status_code, status, origin)

    def test_refuses_other_host_names(self):
        # A web page that points its own domain at 127.0.0.1 (DNS rebinding)
        # sends its domain in the Host header.
        for path in ("/api/conversations", "/api/health", "/"):
            response = self.client.get(
                path, headers={server.TOKEN_HEADER: TOKEN, "host": "evil.example:8765"}
            )
            self.assertEqual(response.status_code, 403, path)

    def test_accepts_localhost_names_with_a_port(self):
        for host in ("localhost:8765", "127.0.0.1:8765", "[::1]:8765"):
            response = self.client.get(
                "/api/conversations", headers={server.TOKEN_HEADER: TOKEN, "host": host}
            )
            self.assertEqual(response.status_code, 200, host)

    def test_without_a_token_only_the_host_check_applies(self):
        open_client = client(server.create_app(None, web_dir=None, api=self.api))

        self.assertEqual(open_client.get("/api/conversations").status_code, 200)


class RouteTests(unittest.TestCase):
    """Each route calls the matching Api method with what was sent."""

    def setUp(self):
        self.api = MagicMock()
        self.client = client(server.create_app(None, web_dir=None, api=self.api))

    def call(self, method, path, expected, *args, **kwargs):
        getattr(self.api, expected).return_value = {"called": expected}
        response = self.client.request(method, path, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"called": expected})
        return getattr(self.api, expected)

    def test_routes(self):
        cases = [
            ("GET", "/api/status", "status", (), {}),
            ("GET", "/api/settings", "get_settings", (), {}),
            ("GET", "/api/providers/ollama/models", "list_models", ("ollama",), {}),
            ("GET", "/api/conversations", "list_conversations", (), {}),
            ("POST", "/api/conversations", "create_conversation", (), {}),
            ("GET", "/api/conversations/t1", "get_conversation", ("t1",), {}),
            ("DELETE", "/api/conversations/t1", "delete_conversation", ("t1",), {}),
            ("POST", "/api/index/refresh", "refresh_index", (), {}),
            ("GET", "/api/documents", "list_documents", (), {}),
            ("DELETE", "/api/documents/notes/a b.md", "remove_document", ("notes/a b.md",), {}),
            ("POST", "/api/documents/notes/a.md/open", "open_document", ("notes/a.md",), {}),
            ("POST", "/api/documents/a.md/reveal", "reveal_document", ("a.md",), {}),
            ("POST", "/api/folder/choose", "choose_folder", (), {}),
            ("POST", "/api/sync/status", "sync", ("status",), {}),
        ]
        for method, path, name, args, kwargs in cases:
            with self.subTest(path=path, method=method):
                self.call(method, path, name).assert_called_with(*args, **kwargs)

    def test_routes_with_bodies_and_queries(self):
        self.call(
            "PUT", "/api/settings", "save_settings",
            json={"chat_provider": "ollama", "embedding": "local"},
        ).assert_called_with("ollama", "", "local", {})
        self.call(
            "PUT", "/api/credentials", "save_credentials",
            json={"credentials": {"OPENAI_API_KEY": "k"}},
        ).assert_called_with({"OPENAI_API_KEY": "k"})
        self.call(
            "PATCH", "/api/conversations/t1", "rename_conversation", json={"name": "Plans"},
        ).assert_called_with("t1", "Plans")
        self.call(
            "POST", "/api/conversations/t1/ask", "ask", json={"question": "Why?"},
        ).assert_called_with("t1", "Why?", False)
        self.call(
            "POST", "/api/conversations/t1/ask", "ask", json={"replace": True},
        ).assert_called_with("t1", "", True)
        self.call("POST", "/api/conversations/t1/stop", "stop").assert_called_with("t1")
        self.call("GET", "/api/search?q=budget&k=3", "search").assert_called_with("budget", 3)
        self.call(
            "POST", "/api/documents/notes/a.md/restore?index=false", "restore_document",
        ).assert_called_with("notes/a.md", index=False)

    def test_upload_hands_names_and_contents_to_the_api(self):
        self.call(
            "POST", "/api/documents", "add_uploads",
            files=[("files", ("a.md", b"one")), ("files", ("b.txt", b"two"))],
        ).assert_called_with([("a.md", b"one"), ("b.txt", b"two")], index=True)

    def test_api_errors_become_statuses_the_page_can_act_on(self):
        for error, status in (
            (InvalidInput("bad"), 422),
            (NotFound("gone"), 404),
            (RejectedKey("no"), 400),
            (LocalServerDown("down"), 502),
            (Unavailable("no window"), 409),
        ):
            with self.subTest(error=type(error).__name__):
                self.api.status.side_effect = error
                response = self.client.get("/api/status")
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json(), error.to_dict())

    def test_unknown_api_paths_are_not_found(self):
        self.assertEqual(self.client.get("/api/nothing").status_code, 404)


class RunTests(unittest.TestCase):
    def test_takes_the_token_out_of_the_environment_and_keeps_it_out_of_the_log(self):
        with patch.dict(
            os.environ, {"LOCALRAG_API_TOKEN": TOKEN, "LOCALRAG_LAUNCHER_PORT": "5"}
        ), patch("uvicorn.run") as run, patch.object(
            server.launcher_link, "choose_folder", return_value=None
        ) as choose:
            server.run(8765)
            self.assertNotIn("LOCALRAG_API_TOKEN", os.environ)

            running = client(run.call_args.args[0])
            self.assertEqual(running.post("/api/folder/choose").status_code, 401)
            running.post("/api/folder/choose", headers={server.TOKEN_HEADER: TOKEN})

        choose.assert_called_once_with(5, TOKEN)
        self.assertEqual(run.call_args.kwargs["host"], "127.0.0.1")
        self.assertFalse(run.call_args.kwargs["access_log"])


class PageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.web = directory.name
        with open(os.path.join(self.web, "index.html"), "w") as file:
            file.write("<p>app</p>")
        os.makedirs(os.path.join(self.web, "assets"))
        with open(os.path.join(self.web, "assets", "app.js"), "w") as file:
            file.write("console.log(1)")
        self.client = client(server.create_app(None, web_dir=self.web, api=MagicMock()))

    def test_serves_built_files(self):
        self.assertEqual(self.client.get("/assets/app.js").text, "console.log(1)")

    def test_scripts_are_sent_as_scripts(self):
        response = self.client.get("/assets/app.js")

        self.assertTrue(response.headers["content-type"].startswith("text/javascript"))

    def test_other_paths_get_the_page_so_its_own_routes_work(self):
        self.assertEqual(self.client.get("/chat/t1").text, "<p>app</p>")

    def test_does_not_serve_files_outside_the_build(self):
        response = self.client.get("/..%2F..%2Fetc%2Fpasswd")

        self.assertEqual(response.text, "<p>app</p>")

    def test_placeholder_when_the_interface_is_not_built(self):
        bare = client(server.create_app(None, web_dir=None, api=MagicMock()))

        self.assertIn("hasn't been built", bare.get("/").text)


class EndToEndTests(unittest.TestCase):
    """The real Api behind the server, with data in a temporary folder."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = directory.name
        self.documents = os.path.join(root, "Reports")
        os.makedirs(self.documents)
        data = os.path.join(root, "data")
        for patcher in (
            patch.multiple(
                config,
                PROJECT_DIR=self.documents,
                CONVERSATIONS_PATH=os.path.join(data, "conversations.json"),
                CONVERSATION_NAMES_PATH=os.path.join(data, "conversation_names.json"),
                CONVERSATION_UPDATED_PATH=os.path.join(data, "conversation_updated.json"),
                EXCLUDED_SOURCES_PATH=os.path.join(data, "excluded_sources.json"),
                SETTINGS_PATH=os.path.join(root, "settings.json"),
                USER_ENV_PATH=os.path.join(root, ".env"),
            ),
            patch.dict(os.environ, {}, clear=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = client(server.create_app(TOKEN, web_dir=None))
        self.client.headers[server.TOKEN_HEADER] = TOKEN

    def test_conversation_round_trip(self):
        created = self.client.post("/api/conversations").json()
        thread = created["id"]

        self.client.patch(f"/api/conversations/{thread}", json={"name": "Budget"})

        listed = self.client.get("/api/conversations").json()
        self.assertEqual([c["name"] for c in listed], ["Budget"])
        self.assertEqual(self.client.get("/api/conversations/missing").status_code, 404)

    def test_upload_saves_into_the_folder(self):
        with patch.object(api, "build_index"):
            response = self.client.post(
                "/api/documents?index=false", files=[("files", ("../x.md", b"hi"))]
            )

        self.assertEqual(response.json()["saved"], ["x.md"])
        self.assertEqual(os.listdir(self.documents), ["x.md"])

    def test_upload_refuses_unsupported_files(self):
        response = self.client.post("/api/documents", files=[("files", ("tool.exe", b"x"))])

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["kind"], "invalid")


class StreamTests(unittest.TestCase):
    """Answers as server-sent events, over a real connection."""

    def setUp(self):
        self.api = MagicMock()
        self.stopped = threading.Event()
        self.api.stop.side_effect = lambda *args: self.stopped.set()
        app = server.create_app(TOKEN, web_dir=None, api=self.api)
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None, access_log=False)
        )
        thread = threading.Thread(target=self.server.run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(setattr, self.server, "should_exit", True)
        self.addCleanup(self.stopped.set)
        deadline = time.monotonic() + 10
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]

    def ask(self, accept=server.EVENT_STREAM):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(
            "POST", "/api/conversations/t1/ask", json.dumps({"question": "Why?"}),
            {"Accept": accept, "Content-Type": "application/json", server.TOKEN_HEADER: TOKEN},
        )
        return connection, connection.getresponse()

    @staticmethod
    def event(response):
        name = response.readline().decode().removeprefix("event: ").strip()
        data = json.loads(response.readline().decode().removeprefix("data: "))
        response.readline()
        return name, data

    def test_events_arrive_while_the_answer_is_being_written(self):
        go_on = threading.Event()
        self.addCleanup(go_on.set)

        def ask(thread_id, question, replace, turn_id, on_passages, on_token):
            on_passages([{"source": "a.md"}])
            on_token("Because\n\n\u00e9")
            go_on.wait(10)
            return {"content": "saved"}

        self.api.ask.side_effect = ask
        _, response = self.ask()

        self.assertTrue(response.headers["content-type"].startswith(server.EVENT_STREAM))
        self.assertEqual(self.event(response), ("sources", [{"source": "a.md"}]))
        self.assertEqual(self.event(response), ("token", "Because\n\n\u00e9"))
        go_on.set()
        self.assertEqual(self.event(response), ("done", {"content": "saved"}))
        self.assertEqual(response.read(), b"")
        self.api.stop.assert_not_called()

    def test_errors_are_events_too(self):
        self.api.ask.side_effect = Unavailable("Still answering.")

        name, data = self.event(self.ask()[1])

        self.assertEqual((name, data["kind"], data["message"]), ("error", "unavailable", "Still answering."))

    def test_whole_answer_for_a_client_that_does_not_ask_for_events(self):
        self.api.ask.return_value = {"content": "saved"}

        self.assertEqual(json.loads(self.ask("application/json")[1].read()), {"content": "saved"})

    def _leave(self, keep_writing):
        turns = []

        def ask(thread_id, question, replace, turn_id, on_passages, on_token):
            turns.append(turn_id)
            on_token("One")
            while not self.stopped.wait(0.02):
                if keep_writing:
                    on_token("more")
            return {"content": "One"}

        self.api.ask.side_effect = ask
        connection, response = self.ask()
        self.assertEqual(self.event(response), ("token", "One"))
        response.close()
        connection.close()

        self.assertTrue(self.stopped.wait(5), "the answer went on after the page had gone")
        self.api.stop.assert_called_once_with("t1", turns[0])

    def test_leaving_stops_an_answer_being_written(self):
        self._leave(keep_writing=True)

    def test_leaving_stops_an_answer_while_the_model_is_silent(self):
        self._leave(keep_writing=False)


if __name__ == "__main__":
    unittest.main()
