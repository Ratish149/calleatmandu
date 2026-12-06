from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from unfold.admin import ModelAdmin
from unfold.forms import (
    AdminPasswordChangeForm,
    UserChangeForm,
)
from unfold.forms import (
    UserCreationForm as UnfoldUserCreationForm,
)

from .models import Branch, User


class CustomUserCreationForm(UnfoldUserCreationForm):
    class Meta(UnfoldUserCreationForm.Meta):
        model = User
        fields = ("username", "email", "role", "branch", "branches")


@admin.register(User)
class CustomUserAdmin(BaseUserAdmin, ModelAdmin):
    form = UserChangeForm
    add_form = CustomUserCreationForm
    change_password_form = AdminPasswordChangeForm

    filter_horizontal = ("branches", "groups", "user_permissions")
    fieldsets = BaseUserAdmin.fieldsets + (
        ("Role & Branch Info", {"fields": ("role", "branch", "branches")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "username",
                    "email",
                    "role",
                    "branch",
                    "branches",
                    "usable_password",
                    "password1",
                    "password2",
                ),
            },
        ),
    )
    list_display = ("username", "email", "role", "branch", "is_staff", "is_active")
    list_filter = ("role", "branch", "branches", "is_staff", "is_active")


@admin.register(Branch)
class BranchAdmin(ModelAdmin):
    list_display = (
        "name",
        "address",
        "phone",
        "id",
        "inventory_branch",
        "opening_time",
        "closing_time",
        "created_at",
    )
    list_filter = ("inventory_branch",)
    search_fields = ("name", "address", "phone")
    raw_id_fields = ("inventory_branch",)
