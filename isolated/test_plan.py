"""User-initiated plan requests. All HTTP responses and accounts are synthetic."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import plan

SESSION = dict(access_token="fake-token", expires_at=5000,
               scopes=["resource.invoke", "chatgpt.tokens.use.direct"])
MODELS = {"models": [{"visibility": "hide", "slug": "not-for-display"},
                     {"visibility": "list", "slug": "z-first"},
                     {"visibility": "list", "slug": "a-second"}]}


class Reply(io.BytesIO):
    def __init__(self, body, kind="text/event-stream", status=200):
        super().__init__(body)
        self.status, self.kind = status, kind

    def getheader(self, key, default):
        return self.kind + "; charset=utf-8" if key == "Content-Type" else default


def catalog(data=MODELS):
    return Reply(json.dumps(data).encode(), "application/json")


def completed(text):
    output = [{"type": "reasoning", "content": [{"type": "output_text", "text": "private"}]},
              {"type": "message", "role": "assistant", "phase": "commentary",
               "content": [{"type": "output_text", "text": "commentary"}]},
              {"type": "message", "role": "assistant", "status": "completed",
               "content": [{"type": "output_text", "text": text}]}]
    response = json.dumps(dict(status="completed", output=output)).encode()
    return (b': heartbeat\r\n\r\nevent: response.completed\r\n'
            b'data: {"type":"response.completed",\r\ndata: "response":' + response + b'}\r\n\r\n')


class Requests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(plan.time, "time", return_value=1000))
        self.connect = self.enterContext(patch.object(plan.http.client, "HTTPSConnection"))
        self.conn = self.connect.return_value

    def test_count_does_not_perform_inference(self):
        self.conn.getresponse.return_value = catalog()
        self.assertEqual(plan.count_models(SESSION), 2)
        self.conn.request.assert_called_once_with("GET", "/v1/models", headers={
            "Authorization": "Bearer fake-token", "Accept": "application/json"})

    def test_only_one_user_message_and_final_sanitized_text(self):
        draft = b'data: {"type":"response.output_text.delta","delta":"draft"}\n\n'
        self.conn.getresponse.side_effect = [catalog(), Reply(draft + completed("café\n\t\x1b\x00\u202eOK"))]
        self.assertEqual(plan.ask(SESSION, "  What? 注"), "café\nOK")
        self.assertEqual([c.args[0] for c in self.connect.call_args_list], ["api.openai.com"]*2)
        get, post = self.conn.request.call_args_list
        self.assertEqual(get.args, ("GET", "/v1/models"))
        self.assertEqual(post.args[:2], ("POST", "/v1/responses"))
        self.assertEqual(post.args[3]["Authorization"], "Bearer fake-token")
        self.assertEqual(json.loads(post.args[2]), {
            "model": "z-first", "input": [{"role": "user", "content": "  What? 注"}],
            "stream": True, "store": False,
        })
        self.assertEqual(self.conn.close.call_count, 2)

    def test_expired_invalid_or_unauthorized_session_uses_no_network(self):
        for bad in (dict(expires_at=1000), dict(scopes=[]), dict(access_token="bad\r\nheader")):
            with self.assertRaises(plan.PlanError):
                plan.ask({**SESSION, **bad}, "question")
        for bad in ("", " ", None, "x" * 12001, {"role": "tool"}):
            with self.assertRaises(plan.PlanError):
                plan.ask(SESSION, bad)
        self.connect.assert_not_called()

    def test_no_visible_models_no_post(self):
        self.conn.getresponse.return_value = catalog({"models": []})
        with self.assertRaises(plan.PlanError):
            plan.ask(SESSION, "question")
        self.conn.request.assert_called_once()

    def test_no_partial_output_or_non_sse(self):
        for body in (b'data: {"type":"response.output_text.delta","delta":"draft"}\n\n',
                     b'data: {"type":"response.failed"}\n\n' + completed("too late"),
                     b'data: {"type":"response.incomplete"}\n\n',
                     b'data: {"type":"error"}\n\n',
                     b'data: [DONE]\n\n', b'data: {}\n\n', completed("answer")[:-2],
                     completed("answer").replace(b'"completed"', b'"failed"'),
                     completed("answer").replace(b'"output_text"', b'"other"'),
                     completed("answer").replace(b'event: response.completed', b'event: error'),
                     completed("\x1b")):
            self.conn.getresponse.side_effect = [catalog(), Reply(body)]
            with self.assertRaises(plan.PlanError):
                plan.ask(SESSION, "test")
        self.conn.getresponse.side_effect = [catalog(), Reply(completed("answer"), "application/json")]
        with self.assertRaises(plan.PlanError):
            plan.ask(SESSION, "test")

    def test_size_and_time_limits(self):
        self.conn.getresponse.side_effect = [catalog(), Reply(completed("x"*12010))]
        self.assertEqual(len(plan.ask(SESSION, "test")), 12000)
        self.conn.getresponse.side_effect = [catalog(), Reply(completed("x"*100))]
        with patch.object(plan, "_MAX_LINE", 50), self.assertRaises(plan.PlanError):
            plan.ask(SESSION, "test")
        self.conn.getresponse.side_effect = [catalog(), Reply(completed("answer"))]
        with patch.object(plan.time, "monotonic", side_effect=[0, 0, 121]), self.assertRaises(plan.PlanError):
            plan.ask(SESSION, "test")
        self.conn.getresponse.side_effect = [catalog()]
        with patch.object(plan, "_MAX_WIRE", 8), self.assertRaises(plan.PlanError):
            plan.count_models(SESSION)

    def test_no_redirect_retry_or_sensitive_output(self):
        captured = io.StringIO()
        self.conn.getresponse.side_effect = [Reply(b"fake-token", status=302),
                                             catalog(), OSError("fake-token secret-question")]
        for _ in range(2):
            with redirect_stderr(captured), redirect_stdout(captured), self.assertRaises(plan.PlanError) as error:
                plan.ask(SESSION, "secret-question")
            self.assertEqual(str(error.exception), str(plan.PlanError()))
            self.assertIsNone(error.exception.__context__)
        self.assertEqual(captured.getvalue(), "")
        self.assertEqual(self.connect.call_count, 3)
        self.assertEqual(self.conn.close.call_count, 3)


if __name__ == "__main__":
    unittest.main()
