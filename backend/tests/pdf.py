"""真实 PDF 测试样本，空白页之间包含文本和一张内联图片。"""

from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject


def mixed_pdf() -> bytes:
    guide = Path(__file__).resolve().parents[2] / "documents" / "printer_guide.pdf"
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    page = writer.add_page(PdfReader(guide).pages[0])
    content = DecodedStreamObject()
    content.set_data(
        page.get_contents().get_data()
        + b"\nq BI /W 1 /H 1 /BPC 8 /CS /G ID \x7f EI Q\n"
    )
    page[NameObject("/Contents")] = content
    writer.add_blank_page(100, 100)
    pdf = BytesIO()
    writer.write(pdf)
    return pdf.getvalue()
