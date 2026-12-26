import html

from backend.app.models.quotation_followup import QuotationFollowup


def build_quotation_followup_draft(request, customer, user):
    amount = (
        f"{request.quote_currency} {request.quoted_amount:.2f}"
        if request.quoted_amount is not None
        else "the quotation"
    )
    notes = html.escape(request.quote_notes or "")
    safe_title = html.escape(request.title)

    body = (
        f"<p>Hello {html.escape(customer.full_name)},</p>"
        f"<p>We are following up on the quotation for "
        f"<strong>{safe_title}</strong>.</p>"
        f"<p>Quoted amount: <strong>{html.escape(amount)}</strong></p>"
        f"{f'<p>{notes}</p>' if notes else ''}"
        "<p>Please let us know if you have any questions or would like "
        "to proceed.</p>"
        "<p>Thank you.</p>"
    )

    return QuotationFollowup(
        business_id=request.business_id,
        service_request_id=request.id,
        recipient_email=user.email,
        subject="Following up on your quotation",
        html_body=body,
        status="draft",
    )
