import unittest

from claude_reg.crowmail import extract_verification_link
from claude_reg.proxy_pool import ProxyFormatError, parse_many, parse_proxy


class LinkTests(unittest.TestCase):
    def test_extracts_from_html(self):
        message = {
            "html": '<a href="https://claude.ai/magic-link#abc123">Войти</a>',
            "text": "",
        }
        self.assertEqual(
            extract_verification_link(message), "https://claude.ai/magic-link#abc123"
        )

    def test_unescapes_ampersand_and_strips_punctuation(self):
        message = {"text": "Ссылка: https://claude.ai/login?x=1&amp;y=2)."}
        self.assertEqual(
            extract_verification_link(message), "https://claude.ai/login?x=1&y=2"
        )

    def test_prefers_magic_link(self):
        message = {
            "html": '<a href="https://claude.ai/login">a</a>'
                    '<a href="https://claude.ai/magic-link#z">b</a>'
        }
        self.assertTrue(extract_verification_link(message).endswith("#z"))

    def test_none_without_link(self):
        self.assertIsNone(extract_verification_link({"text": "без ссылки"}))


class ProxyTests(unittest.TestCase):
    def test_plain(self):
        proxy = parse_proxy("1.2.3.4:8080")
        self.assertEqual((proxy.host, proxy.port, proxy.scheme), ("1.2.3.4", 8080, "http"))

    def test_auth_and_scheme(self):
        proxy = parse_proxy("socks5://u:p@host.ru:1080")
        self.assertEqual(proxy.username, "u")
        self.assertEqual(proxy.password, "p")
        self.assertEqual(proxy.chrome_url, "socks5://host.ru:1080")

    def test_colon_format(self):
        proxy = parse_proxy("host.ru:8080:user:pass")
        self.assertEqual((proxy.username, proxy.password), ("user", "pass"))

    def test_bad(self):
        with self.assertRaises(ProxyFormatError):
            parse_proxy("host-без-порта")

    def test_dedupe(self):
        proxies, errors = parse_many(["a.ru:1", "a.ru:1", "bad"])
        self.assertEqual(len(proxies), 1)
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
