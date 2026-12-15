from io import BytesIO
from services.deposit_window import deadline
from zoneinfo import ZoneInfo

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas


def instructions(row, data, method):
    buffer = BytesIO()
    c = Canvas(buffer, pagesize=A4)
    c.setTitle("NamVibe | Deposit instructions")
    c.setAuthor("NamVibe")

    def line(x, y, text, size=11, color="#201640", bold=False):
        face = "Helvetica-Bold" if bold else "Helvetica"
        width = c.stringWidth(text, face, size)
        c.setFont(face, size * min(1, (550-x)/max(1,width)))
        c.setFillColor(color)
        c.drawString(x,y,text)

    c.setFillColor("#2b185a")
    c.rect(0,695,600,150,fill=1,stroke=0)
    line(44,794,"NAMVIBE    /    WALLET",12,"#e4ddff",True)
    line(44,748,"Deposit instructions",29,"#ffffff",True)
    line(44,717,"REFERENCE    " + row["ref"],13,"#ffffff",True)
    c.saveState()
    c.translate(65,250)
    c.rotate(36)
    c.setFont("Helvetica-Bold",39)
    c.setFillColor("#eee9fa")
    c.drawString(0,0,"NOT PROOF OF PAYMENT")
    c.restoreState()
    line(44,652,f"N${row['coins']*10:,}    /    {row['coins']:,} Vibe coins",22,"#6037c1",True)
    values = [("Issued in Namibia", row["created_at"].astimezone(ZoneInfo("Africa/Windhoek")).strftime("%d %b %Y  %H:%M:%S CAT")),
              ("Confirm by", deadline(row["created_at"]).astimezone(ZoneInfo("Africa/Windhoek")).strftime("%d %b %Y  %H:%M:%S CAT")),
              ("Member", "@"+row["username"]), ("Sender", data["name"]), ("Mobile",data["phone"]),
              ("Channel",method), ("Rate","N$10 per Vibe coin")]
    labels = dict(name="Beneficiary",phone="Send to",bank="Bank",branch="Branch code",account="Account number",account_type="Account type")
    values.extend((labels[k],v) for k,v in data["destination"].items())
    for i,(label,value) in enumerate(values):
        y=608-i*24
        line(44,y,label,10,"#605a75")
        line(195,y,value,12,bold=True)
    line(44,294,"DEPOSIT ONLY   /   NOT A RECEIPT, PAYSLIP OR TAX INVOICE",13,"#9a382b",True)
    rules = [
        "Check that this request is still open in your wallet before sending any money.",
        "Transfer the exact amount once outside NamVibe. Include the reference if supported.",
        "Mark it sent immediately. Finance must confirm within 5 minutes or the request cancels.",
        "If you sent money and this expires, contact support. Do not pay twice.",
        "Deposits cannot be withdrawn. Only remaining paid gift earnings can be redeemed.",
        "Balance must exceed 20 coins. Minimum 2 coins. N$20–100 gross via eWallet, above by bank.",
        "NamVibe deducts 10% for processing and maintenance. You receive N$9 per eligible coin.",
        "Keep this document private. Never share a PIN, OTP or withdrawal code."
    ]
    for i,text in enumerate(rules):
        line(44,263-22*i,text,11)
    line(44,49,"www.namvibe.com/wallet     •     Check current status in your vault",10,"#6037c1",True)
    c.showPage()
    c.save()
    return buffer.getvalue()
