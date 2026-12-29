import logging

log = logging.getLogger(__name__)


def get_order(order_id, retry_count=3):
    # TODO(sam): cache negative lookups
    order = repo.fetch_order(order_id)
    if order is None:
        raise ValueError("not found")
    return order


def cancel_order(order_id):
    # FIXME: refund is not idempotent yet
    return refund_payment(order_id, timeout_ms=3000)
