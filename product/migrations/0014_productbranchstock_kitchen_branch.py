# Generated manually for per-branch product stock + kitchen inventory branch scope

import django.db.models.deletion
from django.db import migrations, models

SANKHAMUL_BRANCH_NAME = "CallEatMandu Sankhamul"


def _get_sankhamul_branch(Branch):
    branch = Branch.objects.filter(name__iexact=SANKHAMUL_BRANCH_NAME).first()
    if branch:
        return branch
    # Fallback: partial name match if exact label differs slightly
    return Branch.objects.filter(name__icontains="Sankhamul").order_by("id").first()


def migrate_product_stock_forward(apps, schema_editor):
    """
    Copy old Product.stock onto ProductBranchStock for CallEatMandu Sankhamul only.
    Other branches are left without rows (API treats missing stock as 0).
    """
    Product = apps.get_model("product", "Product")
    ProductBranchStock = apps.get_model("product", "ProductBranchStock")
    Branch = apps.get_model("user_account", "Branch")

    branch = _get_sankhamul_branch(Branch)
    if not branch:
        return

    rows = []
    for product in Product.objects.all().only("id", "stock"):
        rows.append(
            ProductBranchStock(
                product_id=product.id,
                branch_id=branch.id,
                stock=int(getattr(product, "stock", 0) or 0),
            )
        )
    if rows:
        ProductBranchStock.objects.bulk_create(rows, batch_size=500)


def migrate_kitchen_branch_forward(apps, schema_editor):
    KitchenInventoryItem = apps.get_model("product", "KitchenInventoryItem")
    Branch = apps.get_model("user_account", "Branch")

    default_branch = _get_sankhamul_branch(Branch) or Branch.objects.order_by("id").first()
    if not default_branch:
        # No branches: leave null; AlterField to non-null will fail if rows exist.
        return

    KitchenInventoryItem.objects.filter(branch__isnull=True).update(
        branch_id=default_branch.id
    )


class Migration(migrations.Migration):

    dependencies = [
        ("product", "0013_alter_kitcheninventoryitem_unit"),
        ("user_account", "0010_alter_user_role"),
    ]

    operations = [
        # --- ProductBranchStock ---
        migrations.CreateModel(
            name="ProductBranchStock",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("stock", models.PositiveIntegerField(default=0)),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="product_stocks",
                        to="user_account.branch",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="branch_stocks",
                        to="product.product",
                    ),
                ),
            ],
            options={
                "ordering": ["product__name"],
            },
        ),
        migrations.AddIndex(
            model_name="productbranchstock",
            index=models.Index(
                fields=["branch", "product"],
                name="product_pro_branch__fae113_idx",
            ),
        ),
        migrations.AlterUniqueTogether(
            name="productbranchstock",
            unique_together={("product", "branch")},
        ),
        migrations.RunPython(
            migrate_product_stock_forward,
            migrations.RunPython.noop,
        ),
        migrations.RemoveField(
            model_name="product",
            name="stock",
        ),
        # --- KitchenInventoryItem.branch ---
        migrations.AddField(
            model_name="kitcheninventoryitem",
            name="branch",
            field=models.ForeignKey(
                help_text="Branch that owns this kitchen inventory item.",
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="kitchen_inventory_items",
                to="user_account.branch",
            ),
        ),
        migrations.RunPython(
            migrate_kitchen_branch_forward,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name="kitcheninventoryitem",
            name="branch",
            field=models.ForeignKey(
                help_text="Branch that owns this kitchen inventory item.",
                on_delete=django.db.models.deletion.CASCADE,
                related_name="kitchen_inventory_items",
                to="user_account.branch",
            ),
        ),
        migrations.AlterField(
            model_name="kitcheninventoryitem",
            name="name",
            field=models.CharField(db_index=True, max_length=150),
        ),
        migrations.AlterUniqueTogether(
            name="kitcheninventoryitem",
            unique_together={("branch", "name")},
        ),
        migrations.AddIndex(
            model_name="kitcheninventoryitem",
            index=models.Index(
                fields=["branch", "name"],
                name="product_kit_branch__9d84b6_idx",
            ),
        ),
    ]
