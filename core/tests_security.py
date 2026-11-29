import tempfile
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from menu.forms import ContactForm
from orders.forms import CheckoutForm
from orders.models import Order


class FileCacheRateLimitTests(TestCase):
    """Production uses FileBasedCache, which locmem tests do not cover."""

    def test_window_survives_beyond_the_default_cache_timeout(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(
                RATELIMIT_ENABLED=True,
                CACHES={'default': {'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
                                    'LOCATION': tmp}}):
            url = reverse('menu:contact')
            with mock.patch('time.time', return_value=1000.0):
                for _ in range(6):
                    self.client.post(url, {})
            with mock.patch('time.time', return_value=1000.0 + 301):
                self.assertEqual(self.client.post(url, {}).status_code, 429)
            with mock.patch('time.time', return_value=1000.0 + 3601):
                self.assertNotEqual(self.client.post(url, {}).status_code, 429)


class SessionTests(TestCase):
    def test_browsing_does_not_create_sessions(self):
        for name in ('menu:home', 'menu:menu_list', 'menu:contact', 'orders:cart', 'orders:cart_summary'):
            self.client.get(reverse(name))
        self.assertEqual(Session.objects.count(), 0)


class TextLimitTests(TestCase):
    def test_long_texts_are_rejected(self):
        self.assertIn('notes', CheckoutForm({'notes': 'x' * 501}).errors)
        self.assertIn('message', ContactForm({'message': 'x' * 2001}).errors)

    def test_texts_at_the_limit_are_accepted(self):
        self.assertNotIn('notes', CheckoutForm({'notes': 'x' * 500}).errors)
        self.assertNotIn('message', ContactForm({'message': 'x' * 2000}).errors)


class DashboardLatestIdTests(TestCase):
    def test_board_knows_latest_order_even_if_not_from_today(self):
        order = Order.objects.create(customer_name='Old', phone='1')
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(days=2))
        self.client.force_login(get_user_model().objects.create_user('o', password='p', is_staff=True))
        self.assertContains(self.client.get(reverse('orders:dashboard')), f'data-latest-id="{order.pk}"')
