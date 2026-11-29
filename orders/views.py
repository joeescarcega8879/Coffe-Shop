import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import redirect, render, get_object_or_404
from django.utils import timezone
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.auth import dashboard_required
from core.ratelimit import rate_limit
from menu.models import MenuItem

from .cart import Cart
from .forms import CheckoutForm, StoreSettingsForm
from .emails import send_order_emails
from .models import Order, OrderItem, StoreSettings

def _is_ajax(request):
    return request.headers.get('x-requested-with') == 'fetch'


def _payload(cart, **extra):
    """JSON snapshot of the cart used by the drawer and the cart page."""
    rows = list(cart)
    return {
        'count': sum(r['quantity'] for r in rows),
        'total': f"{sum((r['subtotal'] for r in rows), Decimal('0.00')):.2f}",
        'items': [
            {
                'pk': r['item'].pk,
                'name': r['item'].name,
                'price': f"{r['item'].price:.2f}",
                'image': r['item'].image.url if r['item'].image else '',
                'quantity': r['quantity'],
                'subtotal': f"{r['subtotal']:.2f}",
                'update_url': reverse('orders:cart_update', args=[r['item'].pk]),
                'remove_url': reverse('orders:cart_remove', args=[r['item'].pk]),
            }
            for r in rows
        ],
        **extra,
    }


def _warn_if_pruned(request, cart):
    removed = cart.prune()
    if removed:
        messages.warning(request, 'Some items are no longer available and were removed from your order.')
    return removed


def cart_summary(request):
    return JsonResponse(_payload(Cart(request)))


def cart_detail(request):
    cart = Cart(request)
    _warn_if_pruned(request, cart)
    return render(request, 'orders/cart.html', {'rows': list(cart), 'total': cart.total()})

@require_POST
def cart_add(request, pk):
    item = get_object_or_404(MenuItem, pk=pk, is_available=True)
    try:
        qty = int(request.POST.get('quantity', 1))

    except ValueError:
        qty = 1
    cart = Cart(request)
    cart.add(item, quantity=max(qty, 1))
    if _is_ajax(request):
        return JsonResponse(_payload(cart, added=item.name))
    messages.success(request, f'{item.name} added to your order.')
    return redirect('orders:cart')

@require_POST
def cart_update(request, pk):
    try:
        qty = int(request.POST.get('quantity', 1))
    except ValueError:
        qty = 1
    cart = Cart(request)
    if qty <= 0:
        cart.remove(pk)
    else:
        item = get_object_or_404(MenuItem, pk=pk, is_available=True)
        cart.add(item, quantity=qty, override=True)
    if _is_ajax(request):
        return JsonResponse(_payload(cart))
    return redirect('orders:cart')


@require_POST
def cart_remove(request, pk):
    cart = Cart(request)
    cart.remove(pk)
    if _is_ajax(request):
        return JsonResponse(_payload(cart))
    return redirect('orders:cart')


def _parse_uuid(value):
    try:
        return uuid.UUID(value)
    except (TypeError, ValueError, AttributeError):
        return None


def _finish_checkout(request, cart, order):
    cart.clear()
    request.session['last_order_id'] = order.pk
    return redirect('orders:success')


@rate_limit('checkout', limit=10, window=3600)
def checkout(request):
    cart = Cart(request)
    key = _parse_uuid(request.POST.get('checkout_key')) if request.method == 'POST' else None
    # A form that was already submitted (double click, resend) must not order twice.
    if key:
        existing = Order.objects.filter(checkout_key=key).first()
        if existing:
            return _finish_checkout(request, cart, existing)

    removed = _warn_if_pruned(request, cart)
    rows = list(cart)
    if not rows:
        messages.error(request, 'Your cart is empty.')
        return redirect('menu:menu_list')

    store = StoreSettings.load()
    if request.method == 'POST' and not store.is_open_now():
        messages.error(request, store.closed_message)
        return redirect('orders:cart')
    if request.method == 'POST' and removed:
        return redirect('orders:cart')  # let the customer review the new total first

    if request.method == 'POST':
        form = CheckoutForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    order = form.save(commit=False)
                    order.checkout_key = key
                    order.total = cart.total()
                    order.save()
                    OrderItem.objects.bulk_create([
                        OrderItem(
                            order=order,
                            menu_item=row['item'],
                            name=row['item'].name,
                            price=row['item'].price,
                            quantity=row['quantity'],
                        )
                        for row in rows
                    ])
            except IntegrityError:
                # A simultaneous submit of the same form saved it first.
                existing = Order.objects.filter(checkout_key=key).first() if key else None
                if not existing:
                    raise
                return _finish_checkout(request, cart, existing)
            send_order_emails(order, request)
            return _finish_checkout(request, cart, order)
    else:
        form = CheckoutForm()

    return render(request, 'orders/checkout.html', {
        'form': form, 'rows': rows, 'total': cart.total(), 'checkout_key': key or uuid.uuid4(),
    })


def order_success(request):
    order_id = request.session.get('last_order_id')
    if not order_id:
        return redirect('menu:home')
    order = get_object_or_404(Order, pk=order_id)
    return render(request, 'orders/success.html', {'order': order})



# ---------- Customer: order tracking ----------

def order_track(request, token):
    order = get_object_or_404(Order.objects.prefetch_related('items'), token=token)
    return render(request, 'orders/track.html', {
        'order': order,
        'steps': [(s, Order.Status(s).label) for s in Order.FLOW],
    })


def order_track_status(request, token):
    """Polled by the tracking page every few seconds."""
    order = get_object_or_404(Order, token=token)
    return JsonResponse({
        'status': order.status,
        'label': order.get_status_display(),
        'step': order.step,
        'done': order.status in ('completed', 'cancelled'),
    })


# ---------- Owner: dashboard (staff only) ----------

@dashboard_required
def dashboard(request):
    today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    latest = Order.objects.order_by('-pk').first()
    # Today's orders, plus older ones that still need attention.
    unfinished = [Order.Status.PENDING, Order.Status.PREPARING, Order.Status.READY]
    orders = list(Order.objects.filter(Q(created_at__gte=today) | Q(status__in=unfinished))
                  .prefetch_related('items'))
    for o in orders:
        o.is_old = o.created_at < today
    today_orders = [o for o in orders if not o.is_old and o.status != Order.Status.CANCELLED]
    columns = [
        (s, Order.Status(s).label, [o for o in orders if o.status == s])
        for s in ('pending', 'preparing', 'ready', 'completed', 'cancelled')
    ]
    return render(request, 'orders/dashboard.html', {
        'columns': columns,
        'store': StoreSettings.load(),
        'today_total': sum((o.total for o in today_orders), Decimal('0.00')),
        'today_count': len(today_orders),
        'old_count': sum(1 for o in orders if o.is_old),
        'statuses': Order.Status.choices,
        'latest_id': latest.pk if latest else 0,
    })


@dashboard_required
@require_POST
def dashboard_set_status(request, pk):
    order = get_object_or_404(Order, pk=pk)
    status = request.POST.get('status')
    if status in Order.Status.values:
        order.status = status
        order.save(update_fields=['status'])
    return redirect('orders:dashboard')


@dashboard_required
@require_POST
def dashboard_toggle_store(request):
    store = StoreSettings.load()
    store.accepting_orders = not store.accepting_orders
    store.save(update_fields=['accepting_orders'])
    return redirect('orders:dashboard')


@dashboard_required
def dashboard_settings(request):
    store = StoreSettings.load()
    form = StoreSettingsForm(request.POST or None, instance=store)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Settings saved.')
        return redirect('orders:dashboard_settings')
    return render(request, 'dashboard/settings.html', {
        'form': form, 'store': store, 'is_open': store.is_open_now(),
        'time_zone': settings.TIME_ZONE,
    })


@dashboard_required
def dashboard_feed(request):
    """Polled by the dashboard to detect new orders without a page reload."""
    latest = Order.objects.order_by('-pk').first()
    return JsonResponse({
        'latest_id': latest.pk if latest else 0,
        'pending': Order.objects.filter(status=Order.Status.PENDING).count(),
    })
