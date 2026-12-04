# Generated manually for optional per-branch product prices

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("product", "0014_productbranchstock_kitchen_branch"),
        ("user_account", "0012_alter_user_role_superadmin"),
    ]

    operations = [
        migrations.CreateModel(
            name="ProductBranchPrice",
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
                ("price", models.FloatField()),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="product_prices",
                        to="user_account.branch",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="branch_prices",
                        to="product.product",
                    ),
                ),
            ],
            options={
                "ordering": ["product__name"],
                "indexes": [
                    models.Index(
                        fields=["branch", "product"],
                        name="product_pro_branch__price_idx",
                    ),
                ],
                "unique_together": {("product", "branch")},
            },
        ),
    ]
