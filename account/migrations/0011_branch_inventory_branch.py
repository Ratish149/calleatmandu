from django.db import migrations, models
import django.db.models.deletion


def link_juneli_to_sankhamul(apps, schema_editor):
    """
    If both branches exist by name, link Juneli Bites → Sankhamul inventory.
    Safe no-op when names do not match production data.
    """
    Branch = apps.get_model("user_account", "Branch")
    sankhamul = (
        Branch.objects.filter(name__icontains="sankhamul").order_by("id").first()
    )
    juneli = (
        Branch.objects.filter(name__icontains="juneli").order_by("id").first()
    )
    if sankhamul and juneli and sankhamul.pk != juneli.pk:
        Branch.objects.filter(pk=juneli.pk).update(inventory_branch_id=sankhamul.pk)


def unlink_juneli(apps, schema_editor):
    Branch = apps.get_model("user_account", "Branch")
    Branch.objects.filter(name__icontains="juneli").update(inventory_branch_id=None)


class Migration(migrations.Migration):

    dependencies = [
        ("user_account", "0010_alter_user_role"),
    ]

    operations = [
        migrations.AddField(
            model_name="branch",
            name="inventory_branch",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Optional. When set, this branch shares product stock with the "
                    "selected branch (e.g. Juneli Bites → Sankhamul). Orders at this "
                    "branch deduct/restore stock on the inventory branch."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="inventory_linked_branches",
                to="user_account.branch",
            ),
        ),
        migrations.RunPython(link_juneli_to_sankhamul, unlink_juneli),
    ]
