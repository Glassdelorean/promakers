from __future__ import annotations

import hashlib
import json
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path


SITE = Path(__file__).resolve().parents[1]
VERSION = "2026-12-24.1"


class DocumentParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.hrefs: list[str] = []
        self.scripts: list[dict[str, str | None]] = []
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        self.tags.append((tag, values))
        if values.get("id"):
            self.ids.add(str(values["id"]))
        if values.get("href"):
            self.hrefs.append(str(values["href"]))
        if tag == "script":
            self.scripts.append(values)


def parse(name: str) -> tuple[str, DocumentParser]:
    source = (SITE / name).read_text(encoding="utf-8")
    parser = DocumentParser()
    parser.feed(source)
    return source, parser


class FrontendStaticTests(unittest.TestCase):
    def test_privacy_is_complete_static_ru_en_zh_document(self):
        source, parser = parse("privacy.html")
        self.assertEqual([], parser.scripts)
        self.assertTrue({"policy-ru", "policy-en", "policy-zh"}.issubset(parser.ids))
        for anchor in ("#policy-ru", "#policy-en", "#policy-zh", "/privacy.html"):
            if anchor != "/privacy.html":
                self.assertIn(anchor, parser.hrefs)
        for required in (
            "Команда проекта ProMakers",
            "ProMakers Project Team",
            "ProMakers 项目团队",
            "info@promakers.pro",
            "Yandex Cloud Functions",
            "Yandex SmartCaptcha",
            "YDB",
            "Lark Bitable",
            "Telegram",
            "2026-12-24.1",
            "2026-12-24",
        ):
            self.assertIn(required, source)
        self.assertGreaterEqual(source.count("3 years") + source.count("3 года") + source.count("3 年"), 3)
        self.assertNotRegex(source, r"<address\b")

    def test_policy_hash_version_and_public_release_are_synchronized(self):
        privacy = (SITE / "privacy.html").read_bytes()
        manifest = json.loads((SITE / "deploy" / "policy.json").read_text(encoding="utf-8"))
        self.assertEqual(VERSION, manifest["version"])
        self.assertEqual(hashlib.sha256(privacy).hexdigest(), manifest["sha256"])
        main = (SITE / "assets" / "js" / "main.js").read_text(encoding="utf-8")
        self.assertEqual(1, main.count(f'const POLICY_VERSION = "{VERSION}";'))
        release = json.loads((SITE / "deploy" / "test-release.json").read_text(encoding="utf-8"))
        self.assertIn("privacy.html", release["public_files"])
        self.assertNotIn("deploy/policy.json", release["public_files"])
        self.assertIn("deploy/policy.json", release["forbidden_paths"])

    def test_main_has_required_consent_captcha_and_working_policy_links(self):
        source, parser = parse("index.html")
        checkboxes = [
            attrs for tag, attrs in parser.tags
            if tag == "input" and attrs.get("id") == "f-consent"
        ]
        self.assertEqual(1, len(checkboxes))
        self.assertEqual("checkbox", checkboxes[0].get("type"))
        self.assertIn("required", checkboxes[0])
        self.assertIn("smartcaptcha-container", parser.ids)
        self.assertGreaterEqual(parser.hrefs.count("/privacy.html"), 2)
        self.assertIn('<label for="f-consent">', source)
        self.assertIn('href="/privacy.html" data-i18n="form.policyLink"', source)

    def test_404_policy_link_has_all_translations(self):
        source, parser = parse("404.html")
        self.assertIn("/privacy.html", parser.hrefs)
        for text in ("Политика обработки персональных данных", "Personal Data Processing Policy", "个人数据处理政策"):
            self.assertIn(text, source)

    def test_frontend_does_not_persist_or_expose_secrets(self):
        main = (SITE / "assets" / "js" / "main.js").read_text(encoding="utf-8")
        self.assertNotIn("localStorage", main)
        self.assertNotIn("Math.random", main)
        self.assertNotIn("ysc2_", main)
        self.assertIn('const SMARTCAPTCHA_CLIENT_KEY = "";', main)
        self.assertIn('const FORM_ENDPOINT = "https://functions.yandexcloud.net/d4el0gcapklb2jk5gsj3";', main)
        self.assertIn('bytes[6] = (bytes[6] & 0x0f) | 0x40;', main)
        self.assertIn('bytes[8] = (bytes[8] & 0x3f) | 0x80;', main)

    def test_i18n_locale_key_sets_remain_synchronized(self):
        source = (SITE / "assets" / "js" / "i18n.js").read_text(encoding="utf-8")
        blocks = {}
        for locale, next_locale in (("ru", "en"), ("en", "zh"), ("zh", None)):
            start = source.index(f"  {locale}: {{")
            end = source.index(f"\n  {next_locale}: {{", start) if next_locale else source.index("\n  }\n};", start)
            blocks[locale] = set(re.findall(r'^\s{4}"([^"]+)":', source[start:end], re.MULTILINE))
        self.assertEqual(blocks["ru"], blocks["en"])
        self.assertEqual(blocks["ru"], blocks["zh"])
        self.assertIn("form.errorPolicyUpdate", blocks["ru"])
        self.assertIn("footer.policy", blocks["ru"])


if __name__ == "__main__":
    unittest.main()
