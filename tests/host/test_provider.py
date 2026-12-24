"""Offline tests. No Windows credential operations, sockets or model startup."""

import ctypes as c
from concurrent.futures import CancelledError
from io import BytesIO
import json
from threading import Event
import unittest
from unittest.mock import Mock, patch

from host import provider
from host.models import HostError


BASE = "https://example.invalid:8443/workspace/a/v1"
KEY = "offline-test-token"
TEXT = "The queue is empty."


def response(data, status=200):
    stream = BytesIO(json.dumps(data, ensure_ascii=False).encode())
    stream.status = status
    return stream


def completion(text):
    return response({"choices": [{"message": {"content": text}}]})


class TestProvider(unittest.TestCase):
    def setUp(self):
        self.profiles = {}
        store = Mock(read=self.profiles.get, write=self.profiles.__setitem__, delete=self.profiles.__delitem__)
        self.enterContext(patch.object(provider, "store", store))
        self.https = self.enterContext(patch.object(provider, "HTTPSConnection"))
        self.client = self.https.return_value

    def save(self, existing="", address=BASE, model="model-a", key=KEY):
        result = provider.configure(dict(type="apiSave", provider=existing, baseUrl=address,
                                         model=model, apiKey=key))
        self.assertEqual(result["type"], "apiSaved")
        self.assertEqual(set(result["profile"]), {"id", "baseUrl", "model"})
        self.assertNotIn(key or KEY, str(result))
        return result["profile"]

    def translate(self, profile):
        return provider.translate(profile["id"], TEXT, "en", "zh-Hans", "cpu", "queue=队列\nsecret=私密词")

    def test_save_edit_revision_and_delete(self):
        first = self.save(address=BASE + "/chat/completions/")
        self.assertEqual(first["baseUrl"], BASE)
        name, = self.profiles
        self.assertTrue(name.startswith("ScreenLingo/"))
        second = self.save(first["id"], BASE + "/", "model-b", key="")
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.profiles, {name: dict(second, apiKey=KEY)})
        with self.assertRaises(HostError):
            self.translate(first)
        with self.assertRaises(HostError):
            provider.configure(dict(type="apiDelete", provider=first["id"]))
        self.assertEqual(provider.configure(dict(type="apiDelete", provider=second["id"])), {"type": "apiDeleted"})
        self.assertFalse(self.profiles)
        with self.assertRaises(HostError):
            self.translate(second)
        self.https.assert_not_called()

    def test_key_is_bound_to_the_whole_base_url(self):
        with self.assertRaisesRegex(HostError, "API Key"):
            self.save(key="")
        first = self.save()
        for address in ("https://other.invalid", BASE.replace("/a/", "/b/")):
            with self.subTest(address=address), self.assertRaisesRegex(HostError, "重新填写"):
                provider.configure(dict(type="apiTest", provider=first["id"], baseUrl=address,
                                        model="model-b", apiKey=""))
        updated = self.save(first["id"], "https://OTHER.invalid:443/", key="new-key")
        self.assertEqual(updated["baseUrl"], "https://other.invalid")
        self.assertEqual(list(self.profiles.values()), [dict(updated, apiKey="new-key")])
        self.https.assert_not_called()

    def test_invalid_addresses_cannot_be_saved(self):
        for url in ("http://example.invalid", "https://user:pass@example.invalid", BASE + "?token=test",
                    BASE + "#anchor", BASE + "/%2e%2e/b", r"https://example.invalid\other"):
            with self.subTest(url=url), self.assertRaisesRegex(HostError, "HTTPS"):
                self.save(address=url)
        self.assertFalse(self.profiles)

    def test_only_matched_terms_and_caption_go_to_the_configured_endpoint(self):
        self.client.getresponse.return_value = completion(" 队列为空。 \n")
        self.assertEqual(self.translate(self.save()), "队列为空。")
        self.https.assert_called_once_with("example.invalid:8443", timeout=20)
        self.client.request.assert_called_once()
        method, path, payload, headers = self.client.request.call_args.args
        self.assertEqual((method, path), ("POST", "/workspace/a/v1/chat/completions"))
        self.assertEqual(headers, {"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
        body = json.loads(payload)
        system, user = body["messages"]
        self.assertEqual(body, dict(model="model-a", messages=[system, user], stream=False))
        self.assertEqual(user, dict(role="user", content=TEXT))
        self.assertEqual(system["role"], "system")
        self.assertIn("queue=队列", system["content"])
        for private in (TEXT, "私密词", "pipeline=", KEY):
            self.assertNotIn(private, system["content"])

    def test_fixed_trial_uses_saved_key_without_saving_changes(self):
        saved = self.save()
        self.client.getresponse.return_value = completion("计算机已准备好。")
        result = provider.configure(dict(type="apiTest", provider=saved["id"], baseUrl=BASE,
                                         model="trial", apiKey=""))
        self.assertGreaterEqual(result.pop("elapsedMs"), 0)
        self.assertEqual(result, dict(type="apiTested", translation="计算机已准备好。"))
        payload, headers = self.client.request.call_args.args[2:]
        self.assertEqual(headers["Authorization"], "Bearer " + KEY)
        self.assertEqual(json.loads(payload)["messages"][1]["content"], "The computer is ready.")
        self.assertEqual(json.loads(payload)["model"], "trial")
        self.assertEqual(list(self.profiles.values()), [dict(saved, apiKey=KEY)])

    def test_failures_stop_after_one_post_without_exposing_response(self):
        saved = self.save()
        private = KEY + TEXT
        partial = response({"choices": [{"message": {"content": private}, "finish_reason": "length"}]})
        for answer, message in [(response(private, 307), "跳转"), (response(private, 401), "401"),
                                (response(private, 429), "429"), (response({"error": private}), "格式"),
                                (completion("  "), "译文"), (completion([private]), "译文"),
                                (partial, "译文"), (OSError(private), "网络")]:
            with self.subTest(message=message):
                self.https.reset_mock()
                self.client.getresponse.side_effect = [answer]
                with self.assertRaisesRegex(HostError, message) as error:
                    self.translate(saved)
                self.assertNotIn(KEY, str(error.exception))
                self.assertNotIn(TEXT, str(error.exception))
                self.https.assert_called_once()
                self.client.request.assert_called_once()
                self.client.close.assert_called_once()

    def test_late_connection_never_posts(self):
        release, closed = Event(), Event()
        self.client.connect.side_effect = lambda: release.wait(2)
        self.client.close.side_effect = closed.set
        with patch.object(provider, "TIMEOUT", .1), self.assertRaisesRegex(HostError, "超时"):
            self.translate(self.save())
        release.set()
        self.assertTrue(closed.wait(1))
        self.client.request.assert_not_called()

    def test_seek_during_connect_cancels_billable_post(self):
        stopped, closed = Event(), Event()
        self.client.connect.side_effect = stopped.set
        self.client.close.side_effect = closed.set
        with self.assertRaises(CancelledError):
            provider.translate(self.save()["id"], TEXT, "en", "zh-Hans", "general", "", done=stopped)
        self.assertTrue(closed.wait(1))
        self.client.request.assert_not_called()

    def test_total_deadline_interrupts_waiting_for_reply(self):
        release, closed = Event(), Event()

        def delayed_response():
            release.wait(2)
            return completion("迟到的译文")

        self.client.getresponse.side_effect = delayed_response
        self.client.sock.shutdown.side_effect = lambda how: release.set()
        self.client.close.side_effect = closed.set
        with patch.object(provider, "TIMEOUT", .1), self.assertRaisesRegex(HostError, "超时"):
            self.translate(self.save())
        self.assertTrue(closed.wait(1))
        self.client.request.assert_called_once()
        self.client.sock.shutdown.assert_called_once()


class TestCredentialBinding(unittest.TestCase):
    def test_generic_blob_roundtrip_with_in_memory_winapi(self):
        with patch.object(c, "WinDLL"):
            store = provider._WindowsStore()
        profile = dict(id="revision", model="测试模型", baseUrl=BASE, apiKey=KEY)
        name = "ScreenLingo/Translation/test"
        store.write(name, profile)
        entry = c.cast(store.api.CredWriteW.call_args.args[0], c.POINTER(provider._Credential))
        cred = entry.contents
        self.assertEqual((cred.TargetName, cred.Type, cred.Persist), (name, 1, 2))

        def read(target, kind, flags, out):
            self.assertEqual((target, kind, flags), (name, 1, 0))
            c.cast(out, c.POINTER(type(entry)))[0] = entry
            return True

        store.api.CredReadW.side_effect = read
        self.assertEqual(store.read(name), profile)
        store.api.CredFree.assert_called_once()
        store.delete(name)
        store.api.CredDeleteW.assert_called_once_with(name, 1, 0)


if __name__ == "__main__":
    unittest.main()
