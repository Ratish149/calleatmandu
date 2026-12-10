import logging
from typing import Optional

from django.http import HttpResponse
from django.utils.timezone import now
from django_filters import rest_framework as django_filters
from rest_framework import generics, status
from rest_framework.filters import SearchFilter
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from common.branch_scope import _parse_branch_raw, resolve_request_branch_id
from common.permissions import IsStaffOrOperationalRole
from order.models import Order

from .filters import NPSConfigFilterSet, NPSTransactionFilterSet
from .models import NPSTransaction
from .selectors import (
    get_nps_config,
    get_nps_configs_queryset,
    get_nps_transactions_queryset,
)
from .serializers import (
    NPSConfigSerializer,
    NPSInitiatePaymentSerializer,
    NPSServiceChargeQuerySerializer,
    NPSTransactionSerializer,
)
from .services import (
    build_gateway_form_payload,
    fetch_payment_instruments,
    fetch_service_charge,
    generate_merchant_txn_id,
    get_process_id,
    verify_transaction_status,
)

logger = logging.getLogger(__name__)


def _update_order_on_success(order, merchant_txn_id):
    if not order and merchant_txn_id:
        order = Order.objects.filter(transaction_id=merchant_txn_id).first()

    if not order:
        print(
            f"[NPS Order Update] No order linked to transaction {merchant_txn_id}. Skipping order update."
        )
        return
    update_fields = []
    if hasattr(order, "is_paid"):
        order.is_paid = True
        update_fields.append("is_paid")
    if hasattr(order, "payment_type"):
        order.payment_type = "NPS"
        update_fields.append("payment_type")
    if hasattr(order, "order_status"):
        order.order_status = "CONFIRMED"
        update_fields.append("order_status")
    elif hasattr(order, "status"):
        order.status = "CONFIRMED"
        update_fields.append("status")
    if hasattr(order, "transaction_id"):
        order.transaction_id = merchant_txn_id
        update_fields.append("transaction_id")
    if update_fields:
        order.save(update_fields=update_fields)
        print(
            f"[NPS Order Update] Updated Order #{order.id} ({order.order_number}) with fields {update_fields}."
        )


def _resolve_public_branch_id(
    request, order=None, data: Optional[dict] = None
) -> Optional[int]:
    """
    Resolve branch_id for public/staff NPS endpoints:
    1. Linked order's branch_id
    2. Explicit branch / branch_id in request body
    3. Explicit branch / branch_id query param or X-Branch-ID header
    4. Authenticated user's resolved branch scope
    """
    if order is not None and getattr(order, "branch_id", None):
        return order.branch_id

    if isinstance(data, dict):
        for key in ("branch", "branch_id"):
            parsed = _parse_branch_raw(data.get(key))
            if parsed is not None:
                return parsed

    if request is not None:
        headers = getattr(request, "headers", None)
        if headers is not None:
            parsed = _parse_branch_raw(headers.get("X-Branch-ID"))
            if parsed is not None:
                return parsed

        query_params = getattr(request, "query_params", None)
        if query_params is not None:
            for key in ("branch", "branch_id"):
                parsed = _parse_branch_raw(query_params.get(key))
                if parsed is not None:
                    return parsed

    return resolve_request_branch_id(request)


def _resolve_order_by_identifier(order_identifier) -> Optional[Order]:
    if not order_identifier:
        return None
    order_str = str(order_identifier).strip()
    if not order_str:
        return None
    order_obj = Order.objects.filter(order_number=order_str).first()
    if not order_obj and order_str.isdigit():
        order_obj = Order.objects.filter(id=int(order_str)).first()
    return order_obj


class CustomPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = "page_size"
    max_page_size = 100


class NPSConfigListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = NPSConfigSerializer
    permission_classes = [IsStaffOrOperationalRole]
    filter_backends = [django_filters.DjangoFilterBackend, SearchFilter]
    filterset_class = NPSConfigFilterSet
    search_fields = ["merchant_name", "merchant_id", "branch__name"]

    def get_queryset(self):
        branch_id = resolve_request_branch_id(self.request)
        return get_nps_configs_queryset(self.request.user, branch_id=branch_id)


class NPSConfigRetrieveUpdateDestroyAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = NPSConfigSerializer
    permission_classes = [IsStaffOrOperationalRole]

    def get_queryset(self):
        branch_id = resolve_request_branch_id(self.request)
        return get_nps_configs_queryset(self.request.user, branch_id=branch_id)


class NPSStatusAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, *args, **kwargs):
        branch_id = _resolve_public_branch_id(request)
        config = get_nps_config(branch_id=branch_id, raise_exception=False)
        is_enabled = bool(config and config.is_enabled)
        return Response(
            {
                "is_enabled": is_enabled,
            },
            status=status.HTTP_200_OK,
        )


class NPSInstrumentsAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, *args, **kwargs):
        branch_id = _resolve_public_branch_id(request)
        config = get_nps_config(branch_id=branch_id)
        try:
            res_data = fetch_payment_instruments(config)
            return Response(res_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"detail": f"Failed to fetch payment instruments: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class NPSServiceChargeAPIView(APIView):
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        serializer = NPSServiceChargeQuerySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        branch_id = _resolve_public_branch_id(request, data=serializer.validated_data)
        config = get_nps_config(branch_id=branch_id)

        amount = serializer.validated_data["amount"]
        instrument_code = serializer.validated_data["instrument_code"]

        try:
            res_data = fetch_service_charge(config, str(amount), instrument_code)
            return Response(res_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"detail": f"Failed to fetch service charge: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class NPSInitiatePaymentAPIView(APIView):
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        print("Initiate Payment Request Payload:", request.data, flush=True)

        serializer = NPSInitiatePaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        order_identifier = serializer.validated_data.get(
            "order_number"
        ) or serializer.validated_data.get("order_id")
        amount = serializer.validated_data["amount"]
        remarks = serializer.validated_data.get("remarks", "")
        instrument_code = serializer.validated_data.get("instrument_code", "")
        response_url = serializer.validated_data.get("response_url", "")

        print("order_identifier:", order_identifier, flush=True)
        print("amount:", amount, flush=True)
        print("remarks:", remarks, flush=True)
        print("instrument_code:", instrument_code, flush=True)
        print("response_url:", response_url, flush=True)

        order = None
        if order_identifier:
            order = _resolve_order_by_identifier(order_identifier)
            if not order:
                return Response(
                    {"detail": f"Order '{order_identifier}' not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

        branch_id = _resolve_public_branch_id(
            request, order=order, data=serializer.validated_data
        )
        config = get_nps_config(branch_id=branch_id)

        merchant_txn_id = generate_merchant_txn_id()

        if order:
            order.transaction_id = merchant_txn_id
            order.payment_type = "NPS"
            order.save(update_fields=["transaction_id", "payment_type"])

        # Step 1: Call GetProcessId from NPS
        try:
            success, process_res = get_process_id(config, str(amount), merchant_txn_id)
        except Exception as e:
            return Response(
                {"detail": f"Unable to reach NPS Gateway: {str(e)}"},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not success or "data" not in process_res or not process_res["data"]:
            return Response(
                {
                    "detail": "Failed to generate ProcessId from NPS Gateway",
                    "nps_response": process_res,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        process_id = process_res["data"].get("ProcessId")

        # Step 2: Create NPSTransaction record
        NPSTransaction.objects.create(
            order=order,
            merchant_txn_id=merchant_txn_id,
            process_id=process_id,
            amount=amount,
            status="Pending",
            transaction_remarks=remarks,
            raw_response=process_res,
        )

        target_gateway_url = process_res.get("target_gateway_url", "")

        # Step 3: Build Gateway Redirection Form
        form_payload = build_gateway_form_payload(
            config=config,
            merchant_txn_id=merchant_txn_id,
            amount=str(amount),
            process_id=process_id,
            remarks=remarks,
            instrument_code=instrument_code,
            response_url=response_url,
            override_gateway_url=target_gateway_url,
        )

        return Response(
            {
                "merchant_txn_id": merchant_txn_id,
                "process_id": process_id,
                "gateway_form": form_payload,
            },
            status=status.HTTP_200_OK,
        )


class NPSWebhookListenerAPIView(APIView):
    permission_classes = [AllowAny]

    def _handle_webhook(self, request, *args, **kwargs):
        method = request.method
        query_params = dict(request.query_params)
        body_data = getattr(request, "data", {})

        print(
            f"\n[NPS Webhook Listener] [{method}] Incoming webhook request:\n"
            f"  QueryParams: {query_params}\n"
            f"  BodyData: {body_data}",
            flush=True,
        )
        logger.info(
            f"[NPS Webhook Listener] [{method}] Incoming request: query_params={query_params}, body_data={body_data}"
        )

        merchant_txn_id = request.query_params.get(
            "MerchantTxnId"
        ) or request.query_params.get("merchant_txn_id")
        if not merchant_txn_id and isinstance(body_data, dict):
            merchant_txn_id = body_data.get("MerchantTxnId") or body_data.get(
                "merchant_txn_id"
            )

        gateway_txn_id = (
            request.query_params.get("GatewayTxnId")
            or request.query_params.get("gateway_txn_id")
            or request.query_params.get("GatewayReferenceNo")
        )
        if not gateway_txn_id and isinstance(body_data, dict):
            gateway_txn_id = (
                body_data.get("GatewayTxnId")
                or body_data.get("gateway_txn_id")
                or body_data.get("GatewayReferenceNo")
            )

        if not merchant_txn_id:
            print(
                f"[NPS Webhook Listener] Error: merchant_txn_id not provided. QueryParams: {query_params}, BodyData: {body_data}",
                flush=True,
            )
            logger.warning("[NPS Webhook Listener] Missing merchant_txn_id")
            return HttpResponse("invalid request", status=400)

        txn = (
            NPSTransaction.objects
            .filter(merchant_txn_id=merchant_txn_id)
            .select_related("order")
            .first()
        )
        if not txn:
            print(
                f"[NPS Webhook Listener] Error: Transaction not found for merchant_txn_id: '{merchant_txn_id}'",
                flush=True,
            )
            logger.warning(
                f"[NPS Webhook Listener] Transaction not found for merchant_txn_id: '{merchant_txn_id}'"
            )
            return HttpResponse("transaction not found", status=404)

        print(
            f"[NPS Webhook Listener] Found transaction #{txn.id} for merchant_txn_id: '{merchant_txn_id}', current_status='{txn.status}'",
            flush=True,
        )

        if txn.webhook_received_at is not None and txn.status.lower() == "success":
            print(
                f"[NPS Webhook Listener] Webhook already received & processed successfully for merchant_txn_id: '{merchant_txn_id}'.",
                flush=True,
            )
            logger.info(
                f"[NPS Webhook Listener] Already processed transaction '{merchant_txn_id}'"
            )
            return HttpResponse("already received", status=200)

        order_id = request.query_params.get("order_id") or request.query_params.get(
            "order"
        )
        if not order_id and isinstance(body_data, dict):
            order_id = body_data.get("order_id") or body_data.get("order")

        order_obj = txn.order
        if not order_obj:
            order_obj = Order.objects.filter(transaction_id=merchant_txn_id).first()
            if not order_obj and order_id:
                order_obj = _resolve_order_by_identifier(order_id)
            if order_obj:
                txn.order = order_obj
                txn.save(update_fields=["order"])
                print(
                    f"[NPS Webhook Listener] Associated order #{order_obj.id} with transaction '{merchant_txn_id}'.",
                    flush=True,
                )

        config = get_nps_config(
            branch_id=_resolve_public_branch_id(
                request,
                order=order_obj,
                data=body_data if isinstance(body_data, dict) else None,
            )
        )

        # Server-to-server check status verification
        print(
            f"[NPS Webhook Listener] Calling verify_transaction_status API for merchant_txn_id: '{merchant_txn_id}'...",
            flush=True,
        )
        success, status_res = verify_transaction_status(config, merchant_txn_id)
        txn.webhook_received_at = now()
        txn.raw_response = status_res

        print(
            f"[NPS Webhook Listener] API Response from verify_transaction_status:\n"
            f"  Success: {success}\n"
            f"  StatusRes: {status_res}",
            flush=True,
        )
        logger.info(
            f"[NPS Webhook Listener] API Response for '{merchant_txn_id}': success={success}, status_res={status_res}"
        )

        if success and status_res.get("data"):
            data = status_res["data"]
            txn_status = data.get("Status", "Fail")
            txn.status = txn_status
            txn.institution = data.get("Institution", "")
            txn.instrument = data.get("Instrument", "")
            txn.cbs_message = data.get("CbsMessage", "")

            # According to NPS Gateway 2025 spec, the CheckTransactionStatus API returns 'GatewayReferenceNo' in data
            g_id = (
                data.get("GatewayReferenceNo")
                or data.get("GatewayTxnId")
                or data.get("GatewayTxnID")
            )
            if g_id:
                txn.gateway_txn_id = g_id
            elif gateway_txn_id:
                txn.gateway_txn_id = gateway_txn_id

            try:
                txn.service_charge = float(data.get("ServiceCharge", 0.0))
            except (ValueError, TypeError):
                pass

            if str(txn_status).strip().lower() in ["success", "0"]:
                txn.status = "Success"
                print(
                    f"[NPS Webhook Listener] Transaction '{merchant_txn_id}' status verified as SUCCESS. Updating order...",
                    flush=True,
                )
                _update_order_on_success(txn.order, merchant_txn_id)
            else:
                print(
                    f"[NPS Webhook Listener] Transaction '{merchant_txn_id}' status verified as '{txn_status}'.",
                    flush=True,
                )
        else:
            if gateway_txn_id:
                txn.gateway_txn_id = gateway_txn_id
            txn.status = "Fail"
            print(
                f"[NPS Webhook Listener] Transaction '{merchant_txn_id}' verification failed or returned no data. Setting status to Fail.",
                flush=True,
            )

        txn.save()
        print(
            f"[NPS Webhook Listener] Webhook processing completed for '{merchant_txn_id}'. Saved status='{txn.status}'. Returning 200 OK.\n",
            flush=True,
        )
        return HttpResponse("received", status=200)

    def get(self, request, *args, **kwargs):
        return self._handle_webhook(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        return self._handle_webhook(request, *args, **kwargs)


class NPSVerifyTransactionAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, *args, **kwargs):
        merchant_txn_id = request.query_params.get(
            "merchant_txn_id"
        ) or request.query_params.get("MerchantTxnId")
        if not merchant_txn_id:
            return Response(
                {"detail": "merchant_txn_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        txn = (
            NPSTransaction.objects
            .filter(merchant_txn_id=merchant_txn_id)
            .select_related("order")
            .first()
        )
        if not txn:
            return Response(
                {"detail": f"Transaction {merchant_txn_id} not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        order_id = request.query_params.get("order_id") or request.query_params.get(
            "order"
        )
        order_obj = txn.order
        if not order_obj:
            order_obj = Order.objects.filter(transaction_id=merchant_txn_id).first()
            if not order_obj and order_id:
                order_obj = _resolve_order_by_identifier(order_id)
            if order_obj:
                txn.order = order_obj
                txn.save(update_fields=["order"])

        config = get_nps_config(
            branch_id=_resolve_public_branch_id(request, order=order_obj)
        )

        query_gateway_txn_id = (
            request.query_params.get("gateway_txn_id")
            or request.query_params.get("GatewayTxnId")
            or request.query_params.get("GatewayReferenceNo")
        )

        # Refresh transaction status from NPS
        print(
            f"\n[NPS Verify API] Verifying status for MerchantTxnId: {merchant_txn_id}"
        )
        success, status_res = verify_transaction_status(config, merchant_txn_id)
        if success and status_res.get("data"):
            data = status_res["data"]
            txn_status = data.get("Status", "Fail")
            print(f"[NPS Verify API] Gateway returned Status: '{txn_status}'")
            txn.status = txn_status
            txn.institution = data.get("Institution", "")
            txn.instrument = data.get("Instrument", "")
            txn.cbs_message = data.get("CbsMessage", "")
            txn.raw_response = status_res

            # Extract GatewayReferenceNo / GatewayTxnId according to NPS 2025 spec
            g_id = (
                data.get("GatewayReferenceNo")
                or data.get("GatewayTxnId")
                or data.get("GatewayTxnID")
            )
            if g_id:
                txn.gateway_txn_id = g_id
            elif query_gateway_txn_id:
                txn.gateway_txn_id = query_gateway_txn_id

            try:
                txn.service_charge = float(data.get("ServiceCharge", 0.0))
            except (ValueError, TypeError):
                pass

            if str(txn_status).strip().lower() in ["success", "0"]:
                txn.status = "Success"
                print(
                    "[NPS Verify API] Transaction succeeded! Updating order status..."
                )
                _update_order_on_success(txn.order, merchant_txn_id)
            else:
                print(
                    f"[NPS Verify API] Transaction did NOT succeed. Status remains: '{txn.status}'"
                )

            txn.save()
        elif query_gateway_txn_id and not txn.gateway_txn_id:
            txn.gateway_txn_id = query_gateway_txn_id
            txn.save()

        serializer = NPSTransactionSerializer(txn)
        return Response(serializer.data, status=status.HTTP_200_OK)


class NPSTransactionListAPIView(generics.ListAPIView):
    serializer_class = NPSTransactionSerializer
    permission_classes = [IsStaffOrOperationalRole]
    filter_backends = [django_filters.DjangoFilterBackend]
    filterset_class = NPSTransactionFilterSet
    pagination_class = CustomPagination

    def get_queryset(self):
        branch_id = resolve_request_branch_id(self.request)
        return get_nps_transactions_queryset(self.request.user, branch_id=branch_id)


class NPSTransactionRetrieveAPIView(generics.RetrieveAPIView):
    serializer_class = NPSTransactionSerializer
    permission_classes = [IsStaffOrOperationalRole]

    def get_queryset(self):
        branch_id = resolve_request_branch_id(self.request)
        return get_nps_transactions_queryset(self.request.user, branch_id=branch_id)
