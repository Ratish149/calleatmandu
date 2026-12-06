from django.contrib.auth.models import AbstractUser
from django.db import models
from django.template.defaultfilters import slugify

from common.models import BaseModel

# Create your models here.


class User(AbstractUser):
    ROLE_CHOICES = (
        ("superadmin", "Super Admin"),
        ("admin", "Admin"),
        ("reception", "Reception"),
        ("rider", "Rider"),
        ("kitchen", "Kitchen"),
        ("customer", "Customer"),
        ("staff", "Staff"),
        ("accountant", "Accountant"),
        ("customer_service", "Customer Service"),
    )
    role = models.CharField(max_length=50, choices=ROLE_CHOICES, default="customer")
    phone_number = models.CharField(max_length=20, blank=True, null=True)
    # Primary / default branch (kept for backwards compatibility).
    branch = models.ForeignKey(
        "Branch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="users",
    )
    # All branches this user may access (multi-branch switcher).
    branches = models.ManyToManyField(
        "Branch",
        blank=True,
        related_name="assigned_users",
        help_text="Branches this user can access. Primary `branch` is kept in sync as the default.",
    )

    class Meta:
        db_table = "account_user"
        verbose_name = "user"
        verbose_name_plural = "users"

    def get_accessible_branch_ids(self) -> list[int]:
        """Union of M2M branches and primary branch FK."""
        ids = set(self.branches.values_list("id", flat=True))
        if self.branch_id:
            ids.add(self.branch_id)
        return sorted(ids)

    def can_switch_branches(self) -> bool:
        """Superadmin, or staff with access to more than one branch."""
        if getattr(self, "is_superuser", False):
            return True
        if self.role == "superadmin":
            return True
        return len(self.get_accessible_branch_ids()) > 1


class Branch(BaseModel):
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True, blank=True, null=True)
    address = models.CharField(max_length=255)
    latitude = models.FloatField()
    longitude = models.FloatField()
    maximum_delivery_distance_km = models.DecimalField(
        max_digits=6, decimal_places=2, default=10
    )

    phone = models.CharField(
        max_length=15,
    )
    image = models.FileField(upload_to="branch_images/", blank=True, null=True)
    opening_time = models.TimeField(null=True, blank=True)
    closing_time = models.TimeField(null=True, blank=True)
    inventory_branch = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_linked_branches",
        help_text=(
            "Optional. When set, this branch shares product stock with the "
            "selected branch (e.g. Juneli Bites → Sankhamul). Orders at this "
            "branch deduct/restore stock on the inventory branch."
        ),
    )

    class Meta:
        db_table = "account_branch"

    def __str__(self):
        return self.name

    def get_inventory_branch_id(self) -> int:
        """
        Resolve the branch that owns product stock for this branch.
        Follows inventory_branch links (max 5 hops) to avoid cycles.
        """
        current_id = self.pk
        seen = set()
        for _ in range(5):
            if current_id is None or current_id in seen:
                break
            seen.add(current_id)
            linked_id = (
                type(self)
                .objects.filter(pk=current_id)
                .values_list("inventory_branch_id", flat=True)
                .first()
            )
            if not linked_id:
                return current_id
            current_id = linked_id
        return current_id or self.pk

    def save(self, *args, **kwargs):
        # Prevent pointing inventory_branch at self
        if self.inventory_branch_id and self.pk and self.inventory_branch_id == self.pk:
            self.inventory_branch_id = None
        self.slug = slugify(self.name)
        super().save(*args, **kwargs)
