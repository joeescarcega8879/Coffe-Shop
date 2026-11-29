"""Regression tests for the cart, checkout and email findings of the audit."""
import uuid
from io import BytesIO
from unittest import mock

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from menu import images
from menu.models import MenuItem

from .models import Order, StoreSettings
from .tests import AJAX, BaseTest

CUSTOMER = {'customer_name': 'Ana', 'phone': '555', 'order_type': 'pickup'}


class HiddenProductCartTests(BaseTest):
    def setUp(self):
        self.add(self.espresso, 2)
        self.add(self.cake, 1)

    def hide(self, item):
        MenuItem.objects.filter(pk=item.pk).update(is_available=False)

    def test_badge_does_not_count_hidden_products(self):
        self.hide(self.cake)
        self.assertEqual(self.client.get(reverse('menu:home')).context['cart_count'], 2)

    def test_cart_page_removes_them_and_says_so(self):
        self.hide(self.cake)
        r = self.client.get(reverse('orders:cart'))
        self.assertContains(r, 'no longer available')
        self.assertEqual(self.client.session['cart'], {str(self.espresso.pk): 2})

    def test_checkout_does_not_order_a_changed_cart_without_review(self):
        self.hide(self.cake)
        r = self.client.post(reverse('orders:checkout'), CUSTOMER)
        self.assertRedirects(r, reverse('orders:cart'))
        self.assertEqual(Order.objects.count(), 0)

    def test_hidden_product_cannot_be_updated_but_can_be_removed(self):
        self.hide(self.cake)
        url = reverse('orders:cart_update', args=[self.cake.pk])
        self.assertEqual(self.client.post(url, {'quantity': 5}, **AJAX).status_code, 404)
        self.assertEqual(self.client.post(url, {'quantity': 0}, **AJAX).status_code, 200)
        self.assertNotIn(str(self.cake.pk), self.client.session['cart'])


class DuplicateOrderTests(BaseTest):
    def test_checkout_form_carries_a_key(self):
        self.add(self.espresso)
        r = self.client.get(reverse('orders:checkout'))
        self.assertContains(r, f'name="checkout_key" value="{r.context["checkout_key"]}"')

    def test_same_form_sent_twice_creates_one_order(self):
        self.add(self.espresso)
        data = {**CUSTOMER, 'checkout_key': str(uuid.uuid4())}
        for _ in range(2):
            r = self.client.post(reverse('orders:checkout'), data)
            self.assertRedirects(r, reverse('orders:success'))
        self.assertEqual(Order.objects.count(), 1)

    def test_simultaneous_submit_is_resolved_by_the_unique_key(self):
        self.add(self.espresso)
        key = uuid.uuid4()
        first = Order.objects.create(customer_name='Ana', phone='555', checkout_key=key)
        real_filter = Order.objects.filter
        calls = []

        def filter_that_misses_once(*args, **kwargs):
            calls.append(1)
            # the other request has not committed yet when this one first looks
            return Order.objects.none() if len(calls) == 1 else real_filter(*args, **kwargs)

        with mock.patch.object(Order.objects, 'filter', side_effect=filter_that_misses_once):
            r = self.client.post(reverse('orders:checkout'), {**CUSTOMER, 'checkout_key': str(key)})
        self.assertRedirects(r, reverse('orders:success'), fetch_redirect_response=False)
        self.assertEqual(list(Order.objects.all()), [first])
        self.assertEqual(self.client.session['last_order_id'], first.pk)

    def test_missing_or_broken_key_still_orders(self):
        for key in ('', 'not-a-uuid'):
            self.add(self.espresso)
            r = self.client.post(reverse('orders:checkout'), {**CUSTOMER, 'checkout_key': key})
            self.assertRedirects(r, reverse('orders:success'))
        self.assertEqual(Order.objects.count(), 2)


class ConfirmationEmailTests(BaseTest):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        store = StoreSettings.load()
        store.notify_email = 'owner@example.com'
        store.save()

    def order(self, **extra):
        self.add(self.espresso)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('orders:checkout'), {**CUSTOMER, **extra})

    def test_one_inbox_gets_a_limited_number_of_confirmations(self):
        for address in ['victim@example.com', 'VICTIM@example.com'] * 3:
            self.order(email=address)
        to = [m.to[0].lower() for m in mail.outbox]
        self.assertEqual(to.count('victim@example.com'), 3)
        self.assertEqual(to.count('owner@example.com'), 6)  # the owner still hears about every order

    def test_confirmation_has_no_customer_typed_text(self):
        self.order(email='a@example.com', customer_name='Visit http://spam.test', notes='buy now')
        confirmation = next(m for m in mail.outbox if m.to == ['a@example.com'])
        self.assertNotIn('spam.test', confirmation.body)
        self.assertNotIn('buy now', confirmation.body)

    def test_smtp_cannot_hang_a_request_forever(self):
        self.assertEqual(settings.EMAIL_TIMEOUT, 10)


class ProductValidationTests(BaseTest):
    def test_price_must_be_positive_in_the_admin_too(self):
        self.espresso.price = -1
        with self.assertRaises(ValidationError):
            self.espresso.full_clean()

    def test_images_with_too_many_pixels_are_rejected_before_decoding(self):
        buf = BytesIO()
        Image.new('RGB', (100, 100)).save(buf, 'PNG')
        upload = SimpleUploadedFile('big.png', buf.getvalue(), content_type='image/png')
        with mock.patch.object(images, 'MAX_PIXELS', 9_999), self.assertRaises(ValueError):
            images.optimize_image(upload)
