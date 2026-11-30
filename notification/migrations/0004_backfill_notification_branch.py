import re

from django.db import migrations


ORDER_NUMBER_RE = re.compile(r"(ORD_\d+)", re.IGNORECASE)


def _extract_order_number(notification) -> str | None:
    data = notification.data or {}
    if isinstance(data, dict):
        order_number = data.get("order_number")
        if order_number:
            return str(order_number).strip()

        nested = data.get("data")
        if isinstance(nested, dict) and nested.get("order_number"):
            return str(nested["order_number"]).strip()

        order = data.get("order")
        if isinstance(order, dict) and order.get("order_number"):
            return str(order["order_number"]).strip()

    for text in (notification.title, notification.message):
        if not text:
            continue
        match = ORDER_NUMBER_RE.search(str(text))
        if match:
            return match.group(1).upper()

    return None


def backfill_notification_branch(apps, schema_editor):
    Notification = apps.get_model("notification", "Notification")
    Order = apps.get_model("order", "Order")

    order_branch_map = {
        order_number: branch_id
        for order_number, branch_id in Order.objects.exclude(branch_id__isnull=True)
        .values_list("order_number", "branch_id")
    }

    to_update = []
    for notification in Notification.objects.filter(branch_id__isnull=True).iterator(
        chunk_size=500
    ):
        order_number = _extract_order_number(notification)
        if not order_number:
            continue

        branch_id = order_branch_map.get(order_number) or order_branch_map.get(
            order_number.upper()
        )
        if not branch_id:
            continue

        notification.branch_id = branch_id
        to_update.append(notification)

        if len(to_update) >= 500:
            Notification.objects.bulk_update(to_update, ["branch_id"])
            to_update = []

    if to_update:
        Notification.objects.bulk_update(to_update, ["branch_id"])


def noop_reverse(apps, schema_editor):
    """Keep backfilled branch values on reverse; schema rollback clears the field."""
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("notification", "0003_notification_branch"),
        ("order", "0022_order_only_save"),
    ]

    operations = [
        migrations.RunPython(backfill_notification_branch, noop_reverse),
    ]
