from django.urls import path

from invoice.views import (
    InvoiceArchiveCheckView,
    InvoiceArchiveDestinationView,
    InvoiceArchiveRetryView,
    InvoiceDetailView,
    InvoiceFeishuUploadView,
    InvoiceFeishuSyncView,
    InvoiceFormContextView,
    InvoiceListCreateView,
    InvoicePdfView,
    InvoiceSalesDashboardView,
)
from invoice.views_quotation import InvoiceFromQuotationView
from invoice.views_permissions import (
    InvoiceAccessGrantDetailView,
    InvoiceAccessGrantView,
)


from invoice.credits import CreditPdfView, CreditView

urlpatterns = [
    path("credits", CreditView.as_view()),
    path("credits/<uuid:note_id>", CreditView.as_view()),
    path("credits/<uuid:note_id>/pdf", CreditPdfView.as_view()),
    path("invoices/<str:invoice_id>/credits", CreditView.as_view()),
    path(
        "invoices/<str:invoice_id>/credits/<uuid:note_id>/void",
        CreditView.as_view(),
    ),
    path("access-permissions", InvoiceAccessGrantView.as_view()),
    path(
        "access-permissions/<int:permission_id>",
        InvoiceAccessGrantDetailView.as_view(),
    ),
    path("invoices", InvoiceListCreateView.as_view()),
    path("invoices/from-quotation", InvoiceFromQuotationView.as_view()),
    path("invoices/form-context", InvoiceFormContextView.as_view()),
    path(
        "invoices/archive-destination", InvoiceArchiveDestinationView.as_view()
    ),
    path(
        "invoices/<str:invoice_id>/feishu/check",
        InvoiceArchiveCheckView.as_view(),
    ),
    path("invoices/<str:invoice_id>", InvoiceDetailView.as_view()),
    path(
        "invoices/<str:invoice_id>/feishu",
        InvoiceFeishuUploadView.as_view(),
    ),
    path(
        "invoices/<str:invoice_id>/feishu/retry-archive",
        InvoiceArchiveRetryView.as_view(),
    ),
    path("invoices/<str:invoice_id>/pdf", InvoicePdfView.as_view()),
    path("feishu/sync", InvoiceFeishuSyncView.as_view()),
    path("dashboard/analytics", InvoiceSalesDashboardView.as_view()),
]
