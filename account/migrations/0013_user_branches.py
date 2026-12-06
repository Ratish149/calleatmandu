from django.db import migrations, models


def copy_primary_branch_to_m2m(apps, schema_editor):
    User = apps.get_model("user_account", "User")
    Through = User.branches.through
    rows = []
    for user in User.objects.exclude(branch_id=None).only("id", "branch_id"):
        rows.append(Through(user_id=user.id, branch_id=user.branch_id))
    if rows:
        Through.objects.bulk_create(rows, ignore_conflicts=True)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("user_account", "0012_alter_user_role_superadmin"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="branches",
            field=models.ManyToManyField(
                blank=True,
                help_text="Branches this user can access. Primary `branch` is kept in sync as the default.",
                related_name="assigned_users",
                to="user_account.branch",
            ),
        ),
        migrations.RunPython(copy_primary_branch_to_m2m, noop_reverse),
    ]
