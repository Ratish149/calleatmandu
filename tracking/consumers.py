from __future__ import annotations

import json
from typing import Optional
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from rest_framework_simplejwt.tokens import AccessToken

from tracking.selectors.tracking_selector import (
    get_active_riders_locations_qs,
    get_customer_order_tracking,
)
from tracking.serializers import (
    AdminRiderTrackingSerializer,
    CustomerOrderTrackingSerializer,
)
from tracking.services.tracking_service import (
    toggle_rider_online_status,
    update_rider_location,
)

User = get_user_model()


@database_sync_to_async
def get_user_from_token(token_string: str):
    """
    Validates SimpleJWT access token string and returns the associated User instance.
    """
    try:
        access_token = AccessToken(token_string)
        user_id = access_token.get("user_id")
        return (
            User.objects.select_related("branch")
            .prefetch_related("branches")
            .get(id=user_id)
        )
    except Exception as e:
        print(f"❌ [WS AUTH ERROR] Invalid token: {e}")
        return AnonymousUser()


def _parse_branch_query(query_params) -> Optional[int]:
    raw = (
        (query_params.get("branch_id") or [None])[0]
        or (query_params.get("branch") or [None])[0]
    )
    if raw in (None, "", "all", "All", "ALL"):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _resolve_admin_tracking_branch(user, query_params) -> Optional[int]:
    """
    Superadmin: optional query branch (omit / all => company-wide).
    Multi-branch staff: query branch if allowed, else primary/default.
    Everyone else: locked to primary branch.
    """
    from common.branch_scope import (
        can_override_branch,
        can_select_branch,
        get_accessible_branch_ids,
    )

    query_branch = _parse_branch_query(query_params)

    if can_override_branch(user):
        return query_branch

    accessible = get_accessible_branch_ids(user)
    if can_select_branch(user) and len(accessible) > 1:
        if query_branch is not None and query_branch in accessible:
            return query_branch
        primary = getattr(user, "branch_id", None)
        if primary in accessible:
            return primary
        return accessible[0] if accessible else None

    if accessible:
        return accessible[0]
    return getattr(user, "branch_id", None)


class RiderLocationConsumer(AsyncJsonWebsocketConsumer):
    """
    WebSocket consumer for delivery riders to stream live GPS coordinates
    and update online/offline availability in real time.
    URL: ws://<domain>/ws/tracking/rider/?token=<jwt_access_token>
    """

    async def connect(self):
        query_string = self.scope.get("query_string", b"").decode("utf-8")
        query_params = parse_qs(query_string)
        token_list = query_params.get("token", [])

        print(
            f"\n🔌 [WS RIDER CONNECT] Incoming connection attempt. Query string: {query_string}"
        )

        user = AnonymousUser()
        if token_list:
            user = await get_user_from_token(token_list[0])

        if not user or user.is_anonymous:
            user = self.scope.get("user", AnonymousUser())

        role = getattr(user, "role", "N/A")
        print(
            f"👤 [WS RIDER AUTH CHECK] User: '{getattr(user, 'username', 'Anonymous')}' (ID: {getattr(user, 'id', 'N/A')}), Role: '{role}'"
        )

        if not user or user.is_anonymous or role != "rider":
            print(
                f"⛔ [WS RIDER REJECTED] Access Denied! User '{getattr(user, 'username', 'Anonymous')}' (ID: {getattr(user, 'id', 'N/A')}) has role '{role}'. Only users with role='rider' can connect to this endpoint."
            )
            await self.close(code=4401)
            return

        self.user = user
        self.rider_group = f"rider_{self.user.id}"

        await self.channel_layer.group_add(self.rider_group, self.channel_name)
        await self.accept()

        print(
            f"✅ [WS RIDER ACCEPTED] Rider: {self.user.username} (ID: {self.user.id}, Role: {self.user.role})"
        )

        response = {
            "event": "connected",
            "message": f"Welcome rider {self.user.username}. Live tracking channel active.",
        }
        print(f"📤 [WS RIDER SENT RESPONSE] -> {json.dumps(response)}")
        await self.send_json(response)

    async def disconnect(self, close_code):
        print(
            f"🔌 [WS RIDER DISCONNECT] Rider: {getattr(self, 'user', 'Unknown')} (Code: {close_code})"
        )
        if (
            hasattr(self, "user")
            and self.user
            and not self.user.is_anonymous
            and getattr(self.user, "role", None) == "rider"
        ):
            try:
                await database_sync_to_async(toggle_rider_online_status)(
                    rider=self.user,
                    is_online=False,
                )
                print(
                    f"🔴 [WS RIDER OFFLINE] Rider #{self.user.id} ({self.user.username}) marked offline on socket disconnect."
                )
            except Exception as e:
                print(f"❌ [WS RIDER DISCONNECT ERROR] Failed to set offline: {e}")

        if hasattr(self, "rider_group"):
            await self.channel_layer.group_discard(self.rider_group, self.channel_name)

    async def receive_json(self, content, **kwargs):
        print(
            f"\n📥 [WS RIDER REQUEST RECEIVED] From Rider #{getattr(self.user, 'id', 'N/A')}:\n{json.dumps(content, indent=2)}"
        )

        # Support both 'action' and 'type' keys in JSON payload
        action = content.get("action") or content.get("type")

        if action in [
            "update_location",
            "location_update",
            "location",
            "update_position",
        ]:
            try:
                lat = float(content.get("latitude"))
                lng = float(content.get("longitude"))
            except (ValueError, TypeError) as e:
                err_resp = {
                    "event": "error",
                    "message": "Invalid latitude or longitude format.",
                }
                print(
                    f"❌ [WS RIDER ERROR] {e} -> Sending:\n{json.dumps(err_resp, indent=2)}"
                )
                await self.send_json(err_resp)
                return

            # Perform DB update (makes rider online) & broadcast to Admin & Customer groups via service
            location, _ = await database_sync_to_async(update_rider_location)(
                rider=self.user,
                latitude=lat,
                longitude=lng,
            )

            ack_resp = {
                "event": "location_ack",
                "status": "success",
                "latitude": location.latitude,
                "longitude": location.longitude,
                "is_online": location.is_online,
                "last_updated_at": location.last_updated_at.isoformat(),
            }
            print(f"📤 [WS RIDER RESPONSE ACK] ->\n{json.dumps(ack_resp, indent=2)}")
            await self.send_json(ack_resp)

        elif action in [
            "toggle_online",
            "rider_online",
            "rider_offline",
            "status_update",
        ]:
            if action == "rider_online":
                is_online = True
            elif action == "rider_offline":
                is_online = False
            else:
                is_online = bool(content.get("is_online", True))

            location = await database_sync_to_async(toggle_rider_online_status)(
                rider=self.user,
                is_online=is_online,
            )

            ack_resp = {
                "event": "status_ack",
                "status": "success",
                "is_online": location.is_online,
                "last_updated_at": location.last_updated_at.isoformat(),
            }
            print(f"📤 [WS RIDER RESPONSE ACK] ->\n{json.dumps(ack_resp, indent=2)}")
            await self.send_json(ack_resp)

        elif action in ["disconnect", "close", "logout", "rider_disconnect"]:
            location = await database_sync_to_async(toggle_rider_online_status)(
                rider=self.user,
                is_online=False,
            )
            ack_resp = {
                "event": "disconnected",
                "status": "success",
                "message": "Rider disconnected and set offline.",
                "is_online": location.is_online,
                "last_updated_at": location.last_updated_at.isoformat(),
            }
            print(f"📤 [WS RIDER DISCONNECT ACK] ->\n{json.dumps(ack_resp, indent=2)}")
            await self.send_json(ack_resp)
            await self.close(code=1000)

        else:
            err_resp = {
                "event": "error",
                "message": (
                    f"Unknown action/type '{action}'. Supported values: "
                    "'update_location', 'toggle_online', 'rider_online', 'rider_offline', 'disconnect'."
                ),
            }
            print(
                f"❌ [WS RIDER UNKNOWN ACTION] {action} -> Sending:\n{json.dumps(err_resp, indent=2)}"
            )
            await self.send_json(err_resp)

    async def force_disconnect(self, event):
        """
        Channel layer event handler to forcefully close rider's WebSocket connection.
        """
        payload = {
            "event": "disconnected",
            "status": "success",
            "message": "Disconnected by server.",
        }
        print(
            f"🔌 [WS RIDER FORCE DISCONNECT] Rider #{getattr(self.user, 'id', 'N/A')}"
        )
        await self.send_json(payload)
        await self.close(code=4000)


class AdminTrackingConsumer(AsyncJsonWebsocketConsumer):
    """
    WebSocket consumer for staff to view real-time rider locations.

    URL: ws://<domain>/ws/tracking/admin/?token=<jwt>&branch_id=<id|all>

    - superadmin with no / all branch: all riders
    - superadmin (or multi-branch) with branch_id: that branch's riders
    - single-branch staff: locked to their branch
    """

    ALLOWED_ROLES = frozenset(
        {
            "superadmin",
            "admin",
            "reception",
            "staff",
            "accountant",
            "customer_service",
        }
    )

    async def connect(self):
        query_string = self.scope.get("query_string", b"").decode("utf-8")
        query_params = parse_qs(query_string)
        token_list = query_params.get("token", [])

        print(
            f"\n🔌 [WS ADMIN CONNECT] Incoming connection attempt. Query string: {query_string}"
        )

        user = AnonymousUser()
        if token_list:
            user = await get_user_from_token(token_list[0])

        if not user or user.is_anonymous:
            user = self.scope.get("user", AnonymousUser())

        role = getattr(user, "role", "N/A")
        is_superuser = bool(getattr(user, "is_superuser", False))
        print(
            f"👤 [WS ADMIN AUTH CHECK] User: '{getattr(user, 'username', 'Anonymous')}' (ID: {getattr(user, 'id', 'N/A')}), Role: '{role}'"
        )

        if (
            not user
            or user.is_anonymous
            or (role not in self.ALLOWED_ROLES and not is_superuser)
        ):
            print(f"⛔ [WS ADMIN REJECTED] Unauthorized user: {user} (Role: {role})")
            await self.close(code=4401)
            return

        self.user = user
        self.branch_id = await database_sync_to_async(_resolve_admin_tracking_branch)(
            user, query_params
        )

        self.group_name = "admin_rider_tracking"

        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

        scope_label = self.branch_id if self.branch_id is not None else "ALL"
        print(
            f"✅ [WS ADMIN ACCEPTED] Admin: {self.user.username} (ID: {self.user.id}, Role: {role}, Branch: {scope_label})"
        )

        # Send initial snapshot of riders for this branch scope
        initial_riders_data = await self._get_initial_riders_data()
        initial_resp = {
            "event": "initial_rider_locations",
            "data": initial_riders_data,
        }
        print(
            f"📤 [WS ADMIN INITIAL SNAPSHOT SENT] Count: {len(initial_riders_data)} riders for branch {scope_label}:\n{json.dumps(initial_resp, indent=2)}"
        )
        await self.send_json(initial_resp)

    async def disconnect(self, close_code):
        print(
            f"🔌 [WS ADMIN DISCONNECT] Admin: {getattr(self, 'user', 'Unknown')} (Code: {close_code})"
        )
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    @database_sync_to_async
    def _get_initial_riders_data(self):
        branch_id = getattr(self, "branch_id", None)
        queryset = get_active_riders_locations_qs(branch_id=branch_id)
        serializer = AdminRiderTrackingSerializer(queryset, many=True)
        data = serializer.data
        rider_list = [f"{r.get('username')} (ID:{r.get('rider_id')})" for r in data]
        print(
            f"🔍 [WS ADMIN SNAPSHOT QUERY] Found {len(data)} rider(s) for branch {branch_id}: {rider_list}"
        )
        return data

    def _rider_in_scope(self, data: dict) -> bool:
        """``branch_id is None`` means company-wide — accept every rider update."""
        if self.branch_id is None:
            return True
        rider_branch_id = data.get("branch_id")
        if rider_branch_id is None:
            return False
        return str(rider_branch_id) == str(self.branch_id)

    async def rider_location_updated(self, event):
        """
        Handler for real-time rider location updates broadcast from service.
        Forwards updates for riders in the current branch scope (or all).
        """
        data = event.get("data", {})
        if not self._rider_in_scope(data):
            return

        payload = {
            "event": "rider_location_updated",
            "data": data,
        }
        print(f"📡 [WS ADMIN BROADCAST SENT] ->\n{json.dumps(payload, indent=2)}")
        await self.send_json(payload)

    async def rider_status_changed(self, event):
        """
        Handler for real-time rider online/offline status changes.
        Forwards status changes for riders in the current branch scope (or all).
        """
        data = event.get("data", {})
        if not self._rider_in_scope(data):
            return

        payload = {
            "event": "rider_status_changed",
            "data": data,
        }
        print(
            f"📡 [WS ADMIN STATUS BROADCAST SENT] ->\n{json.dumps(payload, indent=2)}"
        )
        await self.send_json(payload)


class CustomerOrderTrackingConsumer(AsyncJsonWebsocketConsumer):
    """
    WebSocket consumer for Customers to track live location updates
    of the rider assigned to their order.
    URL: ws://<domain>/ws/tracking/order/<order_number>/
    """

    async def connect(self):
        self.order_number = self.scope["url_route"]["kwargs"].get("order_number")
        print(
            f"\n🔌 [WS CUSTOMER CONNECT] Order Tracking Attempt for #{self.order_number}"
        )

        if not self.order_number:
            print("⛔ [WS CUSTOMER REJECTED] Missing order_number in URL path.")
            await self.close(code=4400)
            return

        self.group_name = f"order_tracking_{self.order_number}"

        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

        print(f"✅ [WS CUSTOMER ACCEPTED] Order: #{self.order_number}")

        # Send initial tracking snapshot
        snapshot = await self._get_order_tracking_snapshot()
        snapshot_resp = {
            "event": "order_tracking_snapshot",
            "data": snapshot,
        }
        print(
            f"📤 [WS CUSTOMER INITIAL SNAPSHOT SENT] Order #{self.order_number}:\n{json.dumps(snapshot_resp, indent=2)}"
        )
        await self.send_json(snapshot_resp)

    async def disconnect(self, close_code):
        print(
            f"🔌 [WS CUSTOMER DISCONNECT] Order: #{getattr(self, 'order_number', 'Unknown')} (Code: {close_code})"
        )
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    @database_sync_to_async
    def _get_order_tracking_snapshot(self):
        order = get_customer_order_tracking(self.order_number)
        if not order:
            return {"error": "Order not found."}
        serializer = CustomerOrderTrackingSerializer(order)
        return serializer.data

    async def receive_json(self, content, **kwargs):
        print(
            f"\n📥 [WS CUSTOMER REQUEST RECEIVED] Order #{self.order_number}:\n{json.dumps(content, indent=2)}"
        )
        snapshot = await self._get_order_tracking_snapshot()
        response = {
            "event": "order_tracking_snapshot",
            "data": snapshot,
        }
        print(
            f"📤 [WS CUSTOMER SNAPSHOT SENT] Order #{self.order_number}:\n{json.dumps(response, indent=2)}"
        )
        await self.send_json(response)

    async def rider_location_updated(self, event):
        """
        Handler for live location updates of the assigned rider.
        Sends real-time rider GPS coordinates and order status to customer.
        """
        event_data = event.get("data", {})
        payload = {
            "event": "rider_location_updated",
            "data": event_data,
        }
        print(
            f"📡 [WS CUSTOMER BROADCAST SENT] Order #{self.order_number}:\n{json.dumps(payload, indent=2)}"
        )
        await self.send_json(payload)
