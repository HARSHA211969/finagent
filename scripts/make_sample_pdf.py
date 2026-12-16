"""Create data/sample_statement.pdf, a synthetic bank statement for demoing the PDF parser."""
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet

ROOT = Path(__file__).resolve().parent.parent
ROWS = [
    ["Date", "Narration", "Chq/Ref No", "Withdrawal Amt", "Deposit Amt", "Balance"],
    ["01/12/2026", "NEFT CR-ACME ANALYTICS PVT LTD-SALARY DEC", "UTIBN71234500981", "", "85,000.00", "1,21,402.10"],
    ["02/12/2026", "UPI/631702112233/SWIGGY/swiggy@icici", "631702112233", "386.00", "", "1,21,016.10"],
    ["03/12/2026", "UPI/631712399001/BLINKIT/blinkit@hdfcbank", "631712399001", "1,104.50", "", "1,19,911.60"],
    ["05/12/2026", "ACH D- NETFLIX ENTERTAINMENT-HDFC70219", "000000918273", "649.00", "", "1,19,262.60"],
    ["06/12/2026", "UPI/631744018822/UBER INDIA/uber@axisbank", "631744018822", "312.00", "", "1,18,950.60"],
    ["08/12/2026", "UPI/631760933412/RAVITEJA93/raviteja93@oksbi", "631760933412", "900.00", "", "1,18,050.60"],
    ["10/12/2026", "POS 4021 DECATHLON SPORTS HYD", "771234", "2,349.00", "", "1,15,701.60"],
]


def main():
    out = ROOT / "data" / "sample_statement.pdf"
    out.parent.mkdir(exist_ok=True)
    doc = SimpleDocTemplate(str(out), pagesize=A4, title="Sample statement")
    styles = getSampleStyleSheet()
    t = Table(ROWS, repeatRows=1, colWidths=[62, 200, 95, 62, 58, 62])
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 7), ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)]))
    doc.build([Paragraph("SYNTHETIC BANK - Account Statement (demo data)", styles["Title"]),
               Paragraph("A/c XXXXXXXX4521 | 01-12-2026 to 10-12-2026", styles["Normal"]), Spacer(1, 12), t])
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
