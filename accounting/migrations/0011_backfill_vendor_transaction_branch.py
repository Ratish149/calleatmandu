from django.db import migrations
from django.db.models import OuterRef, Subquery


def backfill_vendor_transaction_branch(apps, schema_editor):
    """
    Align VendorTransaction.branch with Vendor.branch when missing or mismatched.
    Fixes undercounted vendor-summary totals that filtered on transaction.branch.
    """
    Vendor = apps.get_model("accounting", "Vendor")
    VendorTransaction = apps.get_model("accounting", "VendorTransaction")

    vendor_branch = Vendor.objects.filter(pk=OuterRef("vendor_id")).values("branch_id")[
        :1
    ]

    (
        VendorTransaction.objects.filter(vendor__branch_id__isnull=False)
        .exclude(branch_id=Subquery(vendor_branch))
        .update(branch_id=Subquery(vendor_branch))
    )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("accounting", "0010_remove_creditowner_accounting__is_acti_c3aabb_idx_and_more"),
    ]

    operations = [
        migrations.RunPython(backfill_vendor_transaction_branch, noop_reverse),
    ]
