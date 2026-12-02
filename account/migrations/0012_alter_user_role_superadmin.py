from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("user_account", "0011_branch_inventory_branch"),
    ]

    operations = [
        migrations.AlterField(
            model_name="user",
            name="role",
            field=models.CharField(
                choices=[
                    ("superadmin", "Super Admin"),
                    ("admin", "Admin"),
                    ("reception", "Reception"),
                    ("rider", "Rider"),
                    ("kitchen", "Kitchen"),
                    ("customer", "Customer"),
                    ("staff", "Staff"),
                    ("accountant", "Accountant"),
                    ("customer_service", "Customer Service"),
                ],
                default="customer",
                max_length=50,
            ),
        ),
    ]
