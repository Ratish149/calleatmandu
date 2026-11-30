from typing import Optional

from django.db.models import QuerySet

from notification.models import Notification


class NotificationSelector:
    """
    Selector layer handling optimized read queries for notifications.
    """

    @staticmethod
    def get_all_notifications(branch_id: Optional[int] = None) -> QuerySet[Notification]:
        """
        Returns notifications for the given branch, optimized with .only().
        """
        qs = Notification.objects.only(
            "id",
            "title",
            "message",
            "notification_type",
            "branch_id",
            "data",
            "is_read",
            "read_at",
            "created_at",
            "updated_at",
        )
        if branch_id:
            qs = qs.filter(branch_id=branch_id)
        return qs

    @staticmethod
    def get_unread_count(branch_id: Optional[int] = None) -> int:
        """
        Returns total count of unread notifications for the given branch.
        """
        qs = Notification.objects.filter(is_read=False)
        if branch_id:
            qs = qs.filter(branch_id=branch_id)
        return qs.count()

    @staticmethod
    def get_notification_by_id(
        notification_id: int,
        branch_id: Optional[int] = None,
    ) -> Optional[Notification]:
        """
        Fetches a single notification by ID, optionally scoped to a branch.
        """
        qs = Notification.objects.filter(id=notification_id)
        if branch_id:
            qs = qs.filter(branch_id=branch_id)
        return qs.first()
