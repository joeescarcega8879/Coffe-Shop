"""The Content-Security-Policy header, and templates that keep working under it."""
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse


class CSPHeaderTests(TestCase):
    def test_scripts_are_limited_to_this_site(self):
        User.objects.create_user('owner', password='pw', is_staff=True)
        self.client.login(username='owner', password='pw')
        for name in ('menu:home', 'orders:dashboard', 'orders:dashboard_settings', 'menu:dash_products'):
            with self.subTest(name):
                policy = self.client.get(reverse(name)).headers['Content-Security-Policy']
                self.assertIn("script-src 'self';", policy)
                self.assertIn("frame-ancestors 'none'", policy)


class TemplatesAllowedByCSPTests(SimpleTestCase):
    def test_no_inline_or_external_scripts(self):
        for path in (Path(settings.BASE_DIR) / 'templates').rglob('*.html'):
            html = path.read_text(encoding='utf-8')
            with self.subTest(path.name):
                for tag in re.findall(r'<script\b[^>]*>', html):
                    self.assertRegex(tag, r'src="\{% static ')
                self.assertNotRegex(html, r'<[^>]*\son[a-z]+\s*=')
                self.assertNotIn('javascript:', html)

    def test_compiled_stylesheet_is_committed(self):
        css = (Path(settings.BASE_DIR) / 'static/css/tailwind.css').read_text(encoding='utf-8')
        for selector in ('.bg-primary', '.text-on-surface-variant', '.max-w-sm'):
            self.assertIn(selector, css)
