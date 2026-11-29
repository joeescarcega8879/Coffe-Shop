from decimal import Decimal
from menu.models import MenuItem

CART_SESSION_ID = 'cart'
MAX_QTY = 20

class Cart:
    """Session-based cart. Stores only {item_pk: quantity}; prices come from the DB."""

    def __init__(self, request):
        self.session = request.session
        self.cart = self.session.get(CART_SESSION_ID, {})

    def add(self, item, quantity=1, override=False):
        key = str(item.pk)
        current = 0 if override else self.cart.get(key, 0)
        self.cart[key] = max(1, min(current + quantity, MAX_QTY))
        self.save()

    def remove(self, item_pk):
        if self.cart.pop(str(item_pk), None) is not None:
            self.save()

    def clear(self):
        self.cart = {}
        self.session.pop(CART_SESSION_ID, None)
        self.session.modified = True

    def save(self):
        # The session is only written (and created) once the cart really changes.
        self.session[CART_SESSION_ID] = self.cart
        self.session.modified = True

    def _available(self):
        return MenuItem.objects.filter(pk__in=self.cart.keys(), is_available=True)

    def prune(self):
        """Drop products that were hidden or deleted. Returns how many were removed."""
        if not self.cart:
            return 0
        available = {str(pk) for pk in self._available().values_list('pk', flat=True)}
        gone = [key for key in self.cart if key not in available]
        for key in gone:
            del self.cart[key]
        if gone:
            self.save()
        return len(gone)

    def __iter__(self):
        for item in self._available():
            qty = self.cart[str(item.pk)]
            yield {
                'item': item,
                'quantity': qty,
                'subtotal': item.price * qty,
            }

    def __len__(self):
        if not self.cart:
            return 0
        return sum(self.cart[str(pk)] for pk in self._available().values_list('pk', flat=True))

    def total(self):
        return sum((row['subtotal'] for row in self), Decimal('0.00'))
