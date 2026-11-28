"""The invoice as a PDF.

It is the same template the admin sees on screen, printed. One layout to keep right
instead of two.
"""

from weasyprint import HTML

from app.web import templates


def render(invoice, lines):
    html = templates.get_template("invoice_pdf.html").render(invoice=invoice, lines=lines)
    return HTML(string=html).write_pdf()
