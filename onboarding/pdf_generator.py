import io
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


NAVY = colors.HexColor("#0f2537")
SLATE = colors.HexColor("#4a5a6a")
LIGHT_BG = colors.HexColor("#f4f6f8")
BORDER_GREY = colors.HexColor("#dce2e8")


def render_offer_letter_pdf(
    snapshot: dict, *, logo_path: str | None = None, logo_bytes: bytes | None = None
) -> bytes:
    """
    Generate a clean, professional offer letter PDF strictly from an immutable snapshot dict
    so later organization or candidate edits never rewrite historical issued offers.
    """
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Offer Letter - {snapshot.get('reference_number', '')}",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "OfferTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=17,
        textColor=NAVY,
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "OfferSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        textColor=SLATE,
        spaceAfter=8,
    )
    heading_style = ParagraphStyle(
        "SectionHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=11,
        textColor=NAVY,
        spaceBefore=10,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "OfferBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#1e293b"),
        spaceAfter=6,
    )

    story = []

    logo_source = None
    if logo_bytes:
        logo_source = io.BytesIO(logo_bytes)
    elif logo_path and Path(logo_path).is_file():
        logo_source = logo_path
    if logo_source is not None:
        try:
            img = Image(logo_source, width=28 * mm, height=14 * mm, kind="proportional")
            img.hAlign = "LEFT"
            story.append(img)
            story.append(Spacer(1, 4))
        except Exception:
            pass

    company_name = snapshot.get("company_name", "Organization")
    company_contact = snapshot.get("company_contact", "")
    story.append(Paragraph(company_name, title_style))
    if company_contact:
        story.append(Paragraph(company_contact, subtitle_style))

    story.append(HRFlowable(width="100%", thickness=1.5, color=NAVY, spaceAfter=10))

    story.append(Paragraph("OFFER OF EMPLOYMENT", heading_style))
    story.append(
        Paragraph(
            f"Offer Reference: <b>{snapshot.get('reference_number', '')}</b> &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"Issue Date: <b>{snapshot.get('issued_date', '')}</b>",
            subtitle_style,
        )
    )
    story.append(Spacer(1, 4))
    story.append(
        Paragraph(
            f"Dear <b>{snapshot.get('candidate_name', 'Candidate')}</b>,",
            body_style,
        )
    )
    story.append(
        Paragraph(
            f"We are pleased to extend an offer for the position of <b>{snapshot.get('job_title', '')}</b> "
            f"in the <b>{snapshot.get('department', '')}</b> department at <b>{company_name}</b>.",
            body_style,
        )
    )

    details_rows = [
        ["Position", snapshot.get("job_title", "")],
        ["Department", snapshot.get("department", "")],
        ["Employment Type", snapshot.get("employment_type_display", "")],
        ["Work Location", snapshot.get("work_location", "")],
        ["Compensation", snapshot.get("compensation_display", "")],
        ["Joining Date", snapshot.get("joining_date", "")],
        ["Offer Expiry Date", snapshot.get("expiry_date", "")],
    ]
    if snapshot.get("reporting_manager"):
        details_rows.append(["Reporting Manager", snapshot["reporting_manager"]])

    table = Table(details_rows, colWidths=[52 * mm, 118 * mm])
    table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (1, 0), (1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 9.5),
                ("TEXTCOLOR", (0, 0), (0, -1), NAVY),
                ("BACKGROUND", (0, 0), (0, -1), LIGHT_BG),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(Spacer(1, 6))
    story.append(table)

    story.append(Paragraph("Terms &amp; Conditions", heading_style))
    terms_html = "<br/>".join(
        line.strip()
        for line in (snapshot.get("terms_and_conditions", "") or "").splitlines()
        if line.strip()
    )
    story.append(Paragraph(terms_html or "Standard employment terms apply.", body_style))

    story.append(Spacer(1, 14))
    story.append(
        Paragraph(
            f"Authorized Signatory: <b>{snapshot.get('authorized_hr_name', 'Senior HR')}</b><br/>"
            f"Organization: {company_name}<br/>"
            "Acceptance: Authenticated candidate acceptance recorded via HireLens AI Portal.",
            subtitle_style,
        )
    )

    doc.build(story)
    return buf.getvalue()
