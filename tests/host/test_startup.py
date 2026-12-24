"""Exercise model lifetime and startup scheduling without a GPU or external API."""
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import Mock, patch

from host.models import ADDRESS, HostError, Models, prompt


class TestStartup(unittest.TestCase):
    def setUp(self):
        self.models = Models()
        self.models.start = Mock()
        self.chat = self.enterContext(patch("host.models.post"))
        self.messages = []
        self.speech = []

    def recognize(self, kotoba):
        self.speech.append(kotoba)
        self.models.whisper = object()
        self.models.kotoba = kotoba

    def test_first_video_prepares_together_and_next_video_reuses_both(self):
        rendezvous = Barrier(2, timeout=4)

        def load_speech(kotoba):
            rendezvous.wait()
            self.recognize(kotoba)

        def chat(path, body):
            rendezvous.wait()
            return {"message": {"content": "已就绪。"}}

        self.models._prepare_speech = load_speech
        self.chat.side_effect = chat
        self.models.prepare(True, True, self.messages.append, kotoba=True)
        self.assertTrue(self.models.ready)
        self.assertIsNotNone(self.models.whisper)
        self.messages.clear()
        self.models.prepare(True, True, self.messages.append, kotoba=True)
        self.assertEqual(self.messages, [])
        self.assertEqual(self.speech, [True])
        self.models.start.assert_called_once()
        self.chat.assert_called_once()
        self.assertEqual(self.chat.call_args.args[0], "/api/chat")

    def test_api_dictation_then_local_translation_and_model_switch(self):
        self.models._prepare_speech = self.recognize
        self.chat.return_value = {"message": {"content": "已就绪。"}}
        self.models.prepare(True, False, self.messages.append, kotoba=True)
        self.models.start.assert_not_called()
        self.chat.assert_not_called()
        self.models.prepare(True, True, self.messages.append, kotoba=True)
        self.models.prepare(True, True, self.messages.append, kotoba=False)
        self.assertEqual(self.speech, [True, False])
        self.chat.assert_called_once()

    def test_switch_between_hy_and_gemma_releases_old_process_and_reuses_same_pair(self):
        self.models._prepare_speech = self.recognize
        server = Mock()
        server.poll.return_value = None
        self.models.server = server
        self.models.ready = True
        self.chat.side_effect = [{"prompt": "template"}, {"content": "已就绪。"},
                                 {"message": {"content": "已就绪。"}}]
        with patch("psutil.Process") as owned:
            owned.return_value.children.return_value = []
            self.models.prepare(True, True, self.messages.append, parakeet=True, hy_mt=True)
            server.terminate.assert_called_once()
            server.wait.assert_called_once()
        self.models.prepare(True, True, self.messages.append, parakeet=True, hy_mt=True)
        self.models.prepare(True, True, self.messages.append, kotoba=True)
        self.assertEqual(self.models.start.call_count, 2)
        self.assertEqual([call.args[0] for call in self.chat.call_args_list],
                         ["/apply-template", "/completion", "/api/chat"])
        self.assertFalse(self.models.hy_mt)
        self.assertFalse(self.models.parakeet)

    def test_error_in_background_translation_is_reported_before_playback(self):
        self.models._prepare_speech = self.recognize
        self.chat.side_effect = HostError("本机翻译服务返回 HTTP 500")
        with self.assertRaisesRegex(HostError, "HTTP 500"):
            self.models.prepare(True, True, self.messages.append)
        self.assertFalse(self.models.ready)
        self.chat.assert_called_once()


class TestTextRunner(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("host.models.DATA", folder))
        env = self.enterContext(patch.dict(os.environ))
        env.pop("SCREENLINGO_TRANSLATOR", None)
        self.flag = folder / "ollama-text.enabled"

    def test_local_opt_in_does_not_replace_installer_or_vulkan(self):
        regular = Models()
        self.assertEqual(regular._command(False)[0], ["ollama", "serve"])
        self.flag.touch()
        self.assertEqual(regular._command(True)[0], ["ollama", "serve"])
        args, env, _ = Models(vulkan=True)._command(False)
        self.assertEqual(args, ["ollama", "serve"])
        self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "-1")

    def test_hy_uses_local_q8_template_and_selected_terms(self):
        models = Models()
        models.hy_mt = True
        with patch("host.text_runner.shutil.which", return_value="Ollama/ollama.exe"):
            args, env, _ = models._command(False)
        self.assertIn(str(self.flag.parent / "Hy-MT3-1.8B-Q8_0.gguf"), args)
        self.assertIn("--jinja", args)
        self.assertNotIn("--chat-template", args)
        self.assertEqual(args[args.index("--host") + 1], "127.0.0.1")
        key = env["LLAMA_API_KEY"]
        self.assertTrue(key and key not in " ".join(args))
        with patch("host.models.post", side_effect=[{"prompt": "formatted"}, {"content": "小林"}]) as send:
            text = models.translate("小林です", "ja", "zh-Hans", "general", "小林=小林\n山田=山田")
        template, completion = send.call_args_list
        message = template.args[1]["messages"][0]["content"]
        self.assertIn("小林=小林", message)
        self.assertNotIn("山田", message)
        self.assertEqual((template.args[2], completion.args[2]), (key, key))
        self.assertEqual(completion.args[1]["prompt"], "formatted")
        self.assertEqual(text, "小林")

    def test_loopback_process_credential_and_model_template(self):
        self.flag.touch()
        store = self.flag.parent / "ollama-models"
        manifest = store / "manifests/registry.ollama.ai/library/translategemma/4b"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"layers": [
            {"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:test"}
        ]}), "utf8")
        self.enterContext(patch("host.text_runner.shutil.which", return_value="Ollama/ollama.exe"))
        launch = self.enterContext(patch("host.models.subprocess.Popen"))
        connect = self.enterContext(patch("host.models.http.client.HTTPConnection"))
        response = connect.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = '{"content": "ready"}'.encode()
        previous = None
        for _ in range(2):
            launch.return_value.stderr = io.BytesIO(f"listening on http://{ADDRESS}\n".encode())
            models = Models()
            models.prepare(False, True, lambda _: None)
            args = launch.call_args.args[0]
            key = launch.call_args.kwargs["env"]["LLAMA_API_KEY"]
            self.assertTrue(key and key != previous and key not in " ".join(args))
            previous = key
            self.assertEqual(args[args.index("--host") + 1], "127.0.0.1")
            self.assertIn(str(store / "blobs/sha256-test"), args)
            self.assertIn("--no-mmproj", args)
            verb, path, payload, headers = connect.return_value.request.call_args.args
            self.assertEqual((verb, path), ("POST", "/completion"))
            self.assertTrue(headers["Authorization"] == "Bearer " + key)
            content = prompt("The computer is ready.", "en", "zh-Hans", "general", "")
            self.assertEqual(json.loads(payload)["prompt"],
                             f"<start_of_turn>user\n{content}<end_of_turn>\n<start_of_turn>model\n")
