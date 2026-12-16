"""Build evals/golden_set.json: synthetic, anonymized Indian financial alerts + ground truth.

Every item has the raw message and the exact Extraction we expect. SQL questions have answers
computed from the ground truth *after* reconciliation (refunds netted, failed txns excluded,
duplicates dropped, unreviewed items excluded), plus the golden ids that must be cited.

No real personal data: names, accounts, references and amounts are all generated.
Run:  python scripts/build_golden_set.py
"""
import json
import random
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
rng = random.Random(2026)
ITEMS, SQL = [], []
ACCT = "4521"


def digits(n):
    return "".join(rng.choice("0123456789") for _ in range(n))


def alnum(n):
    return "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789") for _ in range(n))


def money(x):
    return f"{Decimal(str(x)):,.2f}"


def when(day, month, hour=None):
    return datetime(2026, month, day, hour if hour is not None else rng.randint(8, 22), rng.randint(0, 59))


def add(source, sender, subject, at, body, expected, tags, id_=None):
    item_id = id_ or f"g{len(ITEMS) + 1:03d}"
    ITEMS.append({"id": item_id, "source": source, "sender": sender, "subject": subject,
                  "received_at": at.isoformat(), "body": body.strip(), "expected": expected, "tags": tags})
    return item_id


def txn(merchant, gross, net, direction, status, txn_type, ref, date_, category,
        original_ref=None, review=False):
    return {"is_transaction": True, "merchant": merchant, "gross_amount": f"{gross:.2f}",
            "net_amount": f"{net:.2f}", "direction": direction, "status": status, "txn_type": txn_type,
            "reference_id": ref, "original_reference_id": original_ref, "txn_date": date_.date().isoformat(),
            "category": category, "expect_review": review}


def noise(kind):
    return {"is_transaction": False, "noise_type": kind}


# ---------------------------------------------------------------- A. UPI debit SMS (4 bank formats)
def upi_sms(fmt, payee, vpa, amount, at, category, txn_type="payment"):
    rrn = digits(12)
    d = at
    bodies = {
        "hdfc": f"Sent Rs.{money(amount)}\nFrom HDFC Bank A/C *{ACCT}\nTo {payee}\nOn {d:%d/%m/%y}\n"
                f"Ref {rrn}\nNot You?\nCall 18002586161/SMS BLOCK UPI to 7308080808",
        "sbi": f"Dear UPI user A/C X{ACCT} debited by {money(amount)} on date {d:%d%b%y} trf to {payee.upper()} "
               f"Refno {rrn}. If not u? call 1800111109. -SBI",
        "icici": f"ICICI Bank Acct XX{ACCT[1:]} debited for Rs {money(amount)} on {d:%d-%b-%y}; {payee} credited. "
                 f"UPI:{rrn}. Call 18002662 for dispute. SMS BLOCK {ACCT[1:]} to 9215676766.",
        "axis": f"INR {money(amount)} debited\nA/c no. XX{ACCT}\n{d:%d-%m-%y}, {d:%H:%M:%S}\n"
                f"UPI/P2M/{rrn}/{payee.upper()}\nNot you? SMS BLOCKUPI Cust ID to 919951860002\nAxis Bank",
    }
    sender = {"hdfc": "AD-HDFCBK", "sbi": "VM-SBIUPI", "icici": "JD-ICICIT", "axis": "AX-AXISBK"}[fmt]
    return rrn, add("sms", sender, "", d + timedelta(minutes=1), bodies[fmt],
                    txn(payee, amount, amount, "debit", "success", txn_type, rrn, d, category),
                    ["upi_debit", fmt])


SWIGGY_IDS, FOOD_NOV, FRIEND = [], [], []
plan = [
    ("hdfc", "Swiggy", "swiggy@icici", 412.00, (4, 10), "Food delivery"),
    ("sbi", "Swiggy", "swiggy@icici", 289.50, (19, 10), "Food delivery"),
    ("icici", "Swiggy", "swiggy@icici", 534.00, (6, 11), "Food delivery"),
    ("axis", "Zomato", "zomato@ptybl", 618.00, (9, 11), "Food delivery"),
    ("hdfc", "Zomato", "zomato@ptybl", 355.00, (22, 11), "Food delivery"),
    ("sbi", "Blinkit", "blinkit@hdfcbank", 1240.00, (7, 10), "Groceries"),
    ("icici", "Zepto", "zeptonow@axisbank", 687.25, (14, 11), "Groceries"),
    ("axis", "Sri Sai Kirana", "srisaikirana@ybl", 860.00, (2, 11), "Groceries"),
    ("hdfc", "Uber", "uber@axisbank", 342.00, (11, 10), "Transport"),
    ("sbi", "Rapido", "rapido@ybl", 96.00, (15, 10), "Transport"),
    ("icici", "Uber", "uber@axisbank", 278.00, (25, 10), "Transport"),
    ("axis", "HPCL Petrol Pump", "hpcl@icici", 1500.00, (3, 11), "Fuel"),
    ("hdfc", "Apollo Pharmacy", "apollo@hdfcbank", 745.80, (27, 10), "Health"),
    ("sbi", "BookMyShow", "bookmyshow@icici", 520.00, (8, 11), "Entertainment"),
    ("icici", "Ravi Teja", "raviteja93@oksbi", 1200.00, (12, 10), "Transfers"),
    ("axis", "Ravi Teja", "raviteja93@oksbi", 650.00, (16, 11), "Transfers"),
]
UPI_REFS = {}
for fmt, payee, vpa, amt, (d, m), cat in plan:
    ttype = "transfer" if cat == "Transfers" else "payment"
    rrn, gid = upi_sms(fmt, payee, vpa, amt, when(d, m), cat, ttype)
    UPI_REFS[gid] = rrn
    if payee == "Swiggy":
        SWIGGY_IDS.append(gid)
    if cat == "Transfers":
        FRIEND.append(gid)

# ---------------------------------------------------------------- B. UPI credits
for d, m, who, amt in [(5, 10, "Ravi Teja", 600.00), (20, 11, "Kiran M", 1500.00)]:
    at, rrn = when(d, m), digits(12)
    add("sms", "AD-HDFCBK", "", at, f"Received Rs.{money(amt)} in your HDFC Bank A/C *{ACCT} from "
        f"{who.lower().replace(' ', '')}@okaxis on {at:%d/%m/%y}. Ref {rrn}. -HDFC Bank",
        txn(who, amt, amt, "credit", "success", "transfer", rrn, at, "Transfers"), ["upi_credit"])
at, rrn = when(13, 11), digits(12)
add("sms", "VM-SBIUPI", "", at, f"Dear SBI UPI User, ur A/c X{ACCT} credited by Rs25.00 on {at:%d%b%y} "
    f"by (Ref no {rrn}) from CRED CASHBACK", txn("CRED", 25.00, 25.00, "credit", "success", "payment", rrn, at,
                                              "Income"), ["upi_credit", "cashback"])

# ---------------------------------------------------------------- C/D. card spends and declines
CARD = {}
for d, m, merch, amt, cat, fmt in [(12, 10, "Amazon", 1249.00, "Shopping", "sbi"),
                                   (15, 10, "Myntra", 2499.00, "Shopping", "hdfc"),
                                   (18, 11, "Third Wave Coffee", 465.00, "Dining out", "sbi"),
                                   (24, 11, "Croma", 6999.00, "Shopping", "hdfc")]:
    at = when(d, m)
    if fmt == "sbi":
        ref = None
        body = (f"Rs.{money(amt)} spent on your SBI Credit Card ending 7732 at {merch.upper()} on {at:%d/%m/%y}. "
                f"Trxn. not done by you? Report at https://sbicard.com/Dispute")
    else:
        ref = digits(6)
        body = (f"Thank you for using your HDFC Bank Credit Card ending 8812 for Rs {money(amt)} at {merch.upper()} "
                f"on {at:%Y-%m-%d}:{at:%H:%M:%S}. Authorization code:- {ref}")
    CARD[merch] = add("sms", "AD-SBICRD" if fmt == "sbi" else "AD-HDFCBK", "", at, body,
                      txn(merch, amt, amt, "debit", "success", "payment", ref, at, cat), ["card_spend", fmt])
for d, m, merch, amt in [(21, 10, "Flipkart", 4999.00), (26, 11, "Amazon", 3150.00)]:
    at = when(d, m)
    add("sms", "AD-HDFCBK", "", at, f"Your transaction of Rs {money(amt)} on HDFC Bank Credit Card x8812 at "
        f"{merch.upper()} on {at:%d-%m-%Y} was declined due to insufficient credit limit.",
        txn(merch, amt, amt, "debit", "failed", "payment", None, at, "Shopping"), ["card_declined"])

# ---------------------------------------------------------------- E. failed UPI
at, rrn = when(28, 10), digits(12)
add("sms", "JD-ICICIT", "", at, f"Your UPI transaction of Rs.560.00 to swiggy@icici on {at:%d-%b-%y} has FAILED. "
    f"Amount debited, if any, will be reversed within 48 hrs. UPI Ref: {rrn}",
    txn("Swiggy", 560.00, 560.00, "debit", "failed", "payment", rrn, at, "Food delivery"), ["upi_failed"])

# ---------------------------------------------------------------- F/G. mandates (success + failed)
SUBS = []
for d, m, merch, amt in [(5, 10, "Netflix", 649.00), (5, 11, "Netflix", 649.00), (10, 11, "Spotify", 119.00)]:
    at, ref = when(d, m, 6), digits(12)
    umrn = "HDFC" + digits(16)
    SUBS.append(add("sms", "AD-HDFCBK", "", at,
                    f"Rs.{money(amt)} debited from A/c XX{ACCT} on {at:%d-%m-%y} towards {merch.upper()} for "
                    f"e-mandate (UMRN {umrn}). Ref {ref}. -HDFC Bank",
                    txn(merch, amt, amt, "debit", "success", "mandate", ref, at, "Subscriptions"), ["mandate"]))
FAILED_MANDATES = []
at = when(15, 10, 7)
FAILED_MANDATES.append(add("email", "no-reply@razorpay.com", "AutoPay payment failed for cult.fit", at, f"""
<html><body><h2>AutoPay payment failed</h2>
<p>Hi, your scheduled AutoPay payment of <b>₹1,499.00</b> to <b>cult.fit</b> on {at:%d %b %Y} could not be
processed because of <b>insufficient balance</b> in your bank account.</p>
<p>Subscription ID: sub_{alnum(14)}<br>Payment ID: pay_{alnum(14)}</p>
<p>We will retry in 24 hours.</p><p>— Team Razorpay</p></body></html>""",
    txn("cult.fit", 1499.00, 1499.00, "debit", "failed", "mandate", None, at, "Health"), ["mandate_failed", "html"]))
at = when(7, 11, 9)
FAILED_MANDATES.append(add("sms", "AD-HDFCBK", "", at,
    f"e-NACH debit of Rs.3,250.00 for BAJAJ FINANCE LTD presented on {at:%d-%m-%y} returned unpaid - "
    f"reason: Balance Insufficient. Charges may apply. -HDFC Bank",
    txn("Bajaj Finance", 3250.00, 3250.00, "debit", "failed", "mandate", None, at, "Other"), ["mandate_failed"]))
at = when(10, 10, 6)
FAILED_MANDATES.append(add("sms", "VM-SBIUPI", "", at,
    f"Your UPI AutoPay mandate execution of Rs 119.00 for SPOTIFY on {at:%d%b%y} has been declined by your bank. "
    f"Please ensure sufficient balance. -SBI", txn("Spotify", 119.00, 119.00, "debit", "failed", "mandate", None, at,
                                                    "Subscriptions"), ["mandate_failed"]))

# ---------------------------------------------------------------- H/I. Razorpay receipts + refunds
def razorpay(merchant, amount, at, method, category, rrn=None):
    pay_id = "pay_" + alnum(14)
    rrn_line = f"<tr><td>RRN</td><td>{rrn}</td></tr>" if rrn else ""
    body = f"""<html><body><table>
<tr><td colspan=2><h2>Payment successful</h2></td></tr>
<tr><td>Paid to</td><td><b>{merchant}</b></td></tr>
<tr><td>Amount</td><td>₹{money(amount)}</td></tr>
<tr><td>Payment ID</td><td>{pay_id}</td></tr>{rrn_line}
<tr><td>Method</td><td>{method}</td></tr>
<tr><td>Paid on</td><td>{at:%d %b %Y, %I:%M %p}</td></tr>
</table><p>This is a payment receipt from Razorpay on behalf of {merchant}.</p></body></html>"""
    ref = rrn or pay_id
    gid = add("email", "no-reply@razorpay.com", f"Payment successful for ₹{money(amount)} to {merchant}",
              at, body, txn(merchant, amount, amount, "debit", "success", "payment", ref, at, category),
              ["razorpay", "html"] + (["cross_source_duplicate"] if rrn else []))
    return pay_id, gid


RZP = {}
for d, m, merch, amt, method, cat in [(3, 10, "Unacademy", 2499.00, "Card", "Education"),
                                      (17, 10, "Decathlon Sports", 1899.00, "Card", "Shopping"),
                                      (12, 11, "Urban Company", 649.00, "UPI", "Other"),
                                      (29, 11, "Hyderabad Book Depot", 780.00, "Netbanking", "Education")]:
    RZP[merch] = razorpay(merch, amt, when(d, m), method, cat)
# the same Swiggy payment as the first HDFC UPI SMS, reported again by Razorpay with the same RRN
first_swiggy = SWIGGY_IDS[0]
src = next(i for i in ITEMS if i["id"] == first_swiggy)
dup_at = datetime.fromisoformat(src["received_at"]) + timedelta(minutes=3)
_, DUP_ID = razorpay("Swiggy", 412.00, dup_at, "UPI", "Food delivery", rrn=UPI_REFS[first_swiggy])

REFUNDS = []
for merch, amt, d, m in [("Decathlon Sports", 1899.00, 24, 10), ("Urban Company", 649.00, 14, 11)]:
    pay_id, orig = RZP[merch]
    at, rfnd = when(d, m), "rfnd_" + alnum(14)
    REFUNDS.append((add("email", "no-reply@razorpay.com", f"Refund processed for ₹{money(amt)}", at, f"""
<html><body><h2>Refund processed</h2>
<p>A refund of <b>₹{money(amt)}</b> has been initiated by <b>{merch}</b> for your payment <b>{pay_id}</b>.</p>
<p>Refund ID: {rfnd}<br>Processed on: {at:%d %b %Y}</p>
<p>It will reach your account in 5-7 working days.</p></body></html>""",
        txn(merch, amt, amt, "credit", "success", "refund", rfnd, at, None, original_ref=pay_id),
        ["razorpay", "refund", "html"]), orig))

# ---------------------------------------------------------------- J. Cashfree receipts
for d, m, merch, amt, cat in [(6, 10, "ACT Fibernet", 1179.00, "Utilities"),
                              (9, 10, "Shree Coaching Centre", 3500.00, "Education"),
                              (18, 11, "TSSPDCL", 1342.00, "Utilities")]:
    at, oid, cf = when(d, m), "CF" + digits(10), digits(16)
    add("email", "receipts@cashfree.com", f"Payment Receipt - {merch}", at, f"""
Cashfree Payments - Payment Receipt
Merchant: {merch}
Order ID: {oid}
Transaction ID: {cf}
Amount Paid: INR {money(amt)}
Payment Mode: UPI
Status: SUCCESS
Date: {at:%d-%m-%Y %H:%M}
Thank you for your payment.""", txn(merch, amt, amt, "debit", "success", "payment", cf, at, cat),
        ["cashfree"])

# ---------------------------------------------------------------- K. Petpooja restaurant bills
BILLS = []
for d, m, rest, items, disc in [(11, 10, "Paradise Biryani", [("Chicken Biryani", 2, 380), ("Double Ka Meetha", 1, 120)], 0),
                                (26, 10, "Chutneys", [("Ghee Idli", 2, 140), ("Filter Coffee", 2, 60)], 40),
                                (15, 11, "Ohri's Jiva Imperia", [("Veg Thali", 2, 450)], 90),
                                (28, 11, "Cafe Niloufer", [("Irani Chai", 4, 30), ("Osmania Biscuit", 2, 50)], 0)]:
    at, bill_no = when(d, m, 20), f"PP{digits(8)}"
    sub = sum(q * p for _, q, p in items)
    taxable = sub - disc
    cgst = round(taxable * 0.025, 2)
    total = round(taxable + 2 * cgst, 2)
    gross = round(total + disc, 2)
    lines = "\n".join(f"<tr><td>{n}</td><td>{q}</td><td>{q * p:.2f}</td></tr>" for n, q, p in items)
    disc_line = f"<tr><td>Discount</td><td></td><td>-{disc:.2f}</td></tr>" if disc else ""
    BILLS.append(add("email", "ebill@petpooja.com", f"Your bill from {rest}", at, f"""
<html><body><h3>{rest}</h3><p>Bill No: {bill_no} | Date: {at:%d/%m/%Y %H:%M}</p>
<table><tr><th>Item</th><th>Qty</th><th>Amount</th></tr>{lines}
<tr><td>Sub Total</td><td></td><td>{sub:.2f}</td></tr>{disc_line}
<tr><td>CGST 2.5%</td><td></td><td>{cgst:.2f}</td></tr>
<tr><td>SGST 2.5%</td><td></td><td>{cgst:.2f}</td></tr>
<tr><td><b>Grand Total</b></td><td></td><td><b>₹{total:.2f}</b></td></tr></table>
<p>Paid via UPI. Powered by Petpooja.</p></body></html>""",
        txn(rest, gross, total, "debit", "success", "bill", bill_no, at, "Dining out"), ["petpooja", "html"]))

# ---------------------------------------------------------------- L/M. IRCTC bookings + cancellations
TRIPS = {}
for d, m, train, frm, to, fare in [(2, 10, "12760 CHARMINAR EXP", "SC", "MAS", 1245.50),
                                   (20, 10, "12727 GODAVARI EXP", "HYB", "VSKP", 890.40),
                                   (1, 11, "12723 TELANGANA EXP", "HYB", "NDLS", 2310.00)]:
    at, pnr, irctc_txn = when(d, m), digits(10), digits(15)
    TRIPS[pnr] = (add("email", "ticketadmin@irctc.co.in", f"Booking Confirmation on IRCTC, Train: {train}", at, f"""
Electronic Reservation Slip (ERS) - Booking Confirmation
Transaction ID: {irctc_txn}
PNR No: {pnr}
Train No/Name: {train}
From: {frm}  To: {to}
Date of Booking: {at:%d-%b-%Y}
Ticket Fare: Rs. {money(fare - 35.40)}
IRCTC Convenience Fee (incl. GST): Rs. 35.40
Total Fare: Rs. {money(fare)}
Payment Mode: UPI""", txn("IRCTC", fare, fare, "debit", "success", "booking", pnr, at, "Travel"),
        ["irctc", "booking"]), fare)
CANCELS = []
pnrs = list(TRIPS)
for pnr, charge, d, m in [(pnrs[1], 240.00, 23, 10), (pnrs[2], 480.00, 4, 11)]:
    orig_id, fare = TRIPS[pnr]
    at, can_id = when(d, m), "CAN" + digits(9)
    refund = round(fare - charge, 2)
    CANCELS.append((add("email", "ticketadmin@irctc.co.in", f"Cancellation of PNR {pnr}", at, f"""
Your ticket cancellation request has been processed.
PNR No: {pnr}
Cancellation ID: {can_id}
Amount Paid: Rs. {money(fare)}
Cancellation Charges: Rs. {money(charge)}
Amount Refunded: Rs. {money(refund)}
Refund Date: {at:%d-%b-%Y}
The refund will be credited to the original payment source.""",
        txn("IRCTC", fare, refund, "credit", "success", "cancellation", can_id, at, None, original_ref=pnr),
        ["irctc", "cancellation"]), orig_id, refund))
# a cancellation whose booking is not in our data: must stay unlinked (orphan)
at, ghost = when(9, 11), digits(10)
ORPHAN = add("email", "ticketadmin@irctc.co.in", f"Cancellation of PNR {ghost}", at, f"""
Your ticket cancellation request has been processed.
PNR No: {ghost}
Cancellation ID: CAN{digits(9)}
Amount Paid: Rs. 655.00
Cancellation Charges: Rs. 120.00
Amount Refunded: Rs. 535.00
Refund Date: {at:%d-%b-%Y}""", None, ["irctc", "cancellation", "orphan"])
ITEMS[-1]["expected"] = txn("IRCTC", 655.00, 535.00, "credit", "success", "cancellation",
                            ITEMS[-1]["body"].split("Cancellation ID: ")[1].split()[0], at, None, original_ref=ghost)

# ---------------------------------------------------------------- N/O. salary + ATM
SALARY = []
for m in (10, 11):
    at, utr = when(1, m, 10), "UTIBN" + digits(11)
    SALARY.append(add("sms", "AD-HDFCBK", "", at, f"Update! INR 85,000.00 deposited in HDFC Bank A/c XX{ACCT} on "
                      f"{at:%d-%b-%y} for NEFT Cr-UTIB0000123-ACME ANALYTICS PVT LTD-SALARY. Ref {utr}. "
                      f"Avl bal:INR 1,02,340.15", txn("Acme Analytics", 85000.00, 85000.00, "credit", "success",
                                                      "salary", utr, at, "Income"), ["salary"]))
at, atm_ref = when(19, 10, 18), digits(6)
ATM = add("sms", "VM-SBIINB", "", at, f"Dear Customer, Rs.3,000.00 withdrawn at ATM S1NW000123 from A/c X{ACCT} on "
          f"{at:%d%b%y}. Txn# {atm_ref}. Avl Bal Rs.41,230.55. Not you? Call 1800111109 -SBI",
          txn("SBI ATM", 3000.00, 3000.00, "debit", "success", "atm", atm_ref, at, "Cash"), ["atm"])

# ---------------------------------------------------------------- P. noise
NOISE = [
    ("sms", "AD-HDFCBK", f"{digits(6)} is the OTP for txn of INR 2,499.00 at MYNTRA on HDFC Bank card ending 8812. "
                         f"Valid till 19:42. Do not share OTP for security reasons.", "otp"),
    ("sms", "VM-SBIUPI", f"OTP for UPI registration is {digits(6)}. Do not share it with anyone. -SBI", "otp"),
    ("sms", "JD-ICICIT", f"Dear Customer, {digits(6)} is your OTP to login to iMobile. Never share OTP. -ICICI", "otp"),
    ("sms", "VK-SWIGGY", "Craving biryani? Get FLAT Rs.125 OFF + free delivery on orders above Rs.399! "
                         "Use code TREAT125. Order now: swig.gy/x1 T&C", "promo"),
    ("sms", "AD-HDFCBK", "Pre-approved Personal Loan of Rs.5,00,000 at 10.75% p.a. is waiting for you! "
                         "Get it in 10 secs. Click hdfcbk.io/a/xyz T&C apply", "promo"),
    ("email", "offers@myntra.com", "<html><body><h1>END OF REASON SALE</h1><p>Flat 50-80% OFF + extra ₹300 off "
                                   "on orders above ₹1,499. Shop now!</p></body></html>", "promo"),
    ("sms", "BZ-AMZPAY", "Get up to Rs.500 cashback on your first electricity bill payment via Amazon Pay UPI. "
                         "Offer valid till 30 Nov. T&C", "promo"),
    ("sms", "AD-HDFCBK", "Your HDFC Bank Credit Card XX8812 statement is generated. Total due: Rs.12,450.00, "
                         "Min due: Rs.620.00. Due date: 18-11-2026. Pay now to avoid charges.", "reminder"),
    ("sms", "AD-HDFCBK", f"Pre-debit notification: Rs.649.00 will be debited from A/c XX{ACCT} on 05-11-26 "
                         f"towards NETFLIX mandate UMRN HDFC{digits(16)}.", "reminder"),
    ("sms", "VM-TSSPDC", "TSSPDCL: Bill for USC 110234567 for Nov-26 is Rs.1342.00, due date 18-11-2026. "
                         "Pay online at tssouthernpower.com", "reminder"),
    ("sms", "VK-KBCLTD", "Congratulations! Your mobile no. has WON Rs.25,00,000 in KBC Lucky Draw. To claim "
                         "send your bank details to kbc.claim@gmail.com", "spam"),
    ("sms", "VM-RWDSIN", "Dear Customer, your 8,450 reward points worth Rs.2,112 will expire today! Redeem "
                         "now at bit.ly/redeem-pts-now", "spam"),
    ("sms", "VM-SBIINB", f"Dear Customer, the available balance in your A/c X{ACCT} is Rs.23,456.00 as on "
                         f"14-11-2026 10:30. -SBI", "info"),
    ("sms", "AD-HDFCBK", "Your UPI PIN for HDFC Bank A/c XX4521 was changed successfully on 02-11-26. "
                         "Not you? Call 18002586161", "info"),
]
for i, (src, sender, body, kind) in enumerate(NOISE):
    add(src, sender, "Offers for you" if src == "email" else "", when(1 + i * 2, 10 + (i % 2)), body,
        noise(kind), ["noise", kind])

# ---------------------------------------------------------------- R. ambiguous: should go to human review
at = when(14, 11)
REVIEW = [add("sms", "VM-SBIINB", "", at, f"Rs 2,000.00 debited from a/c **{ACCT} on {at:%d-%m-%y}. "
              f"Avl bal Rs 18,230.00", {**txn(None, 2000.00, 2000.00, "debit", "success", "payment", None, at,
                                              None, review=True)}, ["ambiguous"])]
at = when(21, 11)
REVIEW.append(add("sms", "AD-HDFCBK", "", at, f"Txn of INR 1,850.00 done on A/c XX{ACCT} at {at:%d-%m-%y} "
                  f"Info: BIL*{digits(8)}*ONLINE. Call 18002586161 if not you.",
                  txn(None, 1850.00, 1850.00, "debit", "success", "payment", None, at, None, review=True),
                  ["ambiguous"]))

# ---------------------------------------------------------------- Q. exact redelivery (same message id)
src = next(i for i in ITEMS if i["id"] == SWIGGY_IDS[1])
ITEMS.append({**src, "id": "g_redeliver", "redelivery_of": src["id"], "tags": ["redelivery"]})

# ================================================================ ground-truth ledger
def item(i):
    return next(x for x in ITEMS if x["id"] == i)


LEDGER = {}  # golden id -> dict(amount, effective, ...)
for it in ITEMS:
    e = it["expected"]
    if not e or not e["is_transaction"] or e.get("expect_review") or it["id"] in (DUP_ID, "g_redeliver"):
        continue
    LEDGER[it["id"]] = {"date": e["txn_date"], "merchant": e["merchant"], "category": e["category"],
                        "direction": e["direction"], "status": e["status"], "type": e["txn_type"],
                        "amount": Decimal(e["net_amount"]), "refunded": Decimal(0)}
for rid, orig in REFUNDS:
    LEDGER[orig]["refunded"] += LEDGER[rid]["amount"]
    LEDGER[rid]["category"] = LEDGER[orig]["category"]
for cid, orig, refund in CANCELS:
    LEDGER[orig]["refunded"] += Decimal(str(refund))
    LEDGER[cid]["category"] = LEDGER[orig]["category"]
LEDGER[ORPHAN]["category"] = "Travel"
for it in ITEMS:  # refunds inherit the original's category in the ledger, so mirror that in expectations
    if it["id"] in LEDGER and it["expected"]["category"] is None:
        it["expected"]["category"] = LEDGER[it["id"]]["category"]


def spend(pred):
    ids = [k for k, v in LEDGER.items() if v["direction"] == "debit" and v["status"] == "success" and pred(v)]
    return ids, float(sum(LEDGER[k]["amount"] - LEDGER[k]["refunded"] for k in ids))


def q(question, value, ids, aggregation, note=""):
    SQL.append({"id": f"q{len(SQL) + 1:02d}", "question": question, "expected_value": round(value, 2),
                "expected_ids": sorted(ids), "aggregation": aggregation, "note": note})


ids, v = spend(lambda x: x["date"].startswith("2026-10"))
q("How much did I spend in total in October 2026?", v, ids, "sum", "refunds netted, failed excluded")
ids, v = spend(lambda x: x["date"].startswith("2026-11") and x["category"] == "Food delivery")
q("What was my food delivery spend in November 2026?", v, ids, "sum")
ids, v = spend(lambda x: x["merchant"] == "Swiggy")
q("How much have I spent at Swiggy overall?", v, ids, "sum", "duplicate Razorpay receipt must not double count")
ids, v = spend(lambda x: x["category"] == "Travel")
q("What is my net spend on train travel after cancellation refunds?", v, ids, "sum")
ids = [k for k, x in LEDGER.items() if x["status"] == "failed"]
q("How many of my transactions failed or were declined?", len(ids), ids, "count")
ids = [k for k, x in LEDGER.items() if x["type"] in ("refund", "cancellation")]
q("How much money did I get back from refunds and cancellations?", float(sum(LEDGER[k]["amount"] for k in ids)),
  ids, "sum")
ids, v = spend(lambda x: x["category"] == "Subscriptions")
q("How much did I pay for subscriptions?", v, ids, "sum", "failed Spotify mandate excluded")
ids, v = spend(lambda x: x["category"] == "Dining out")
q("How much did I spend eating out at restaurants and cafes?", v, ids, "sum")
nov = {k: x for k, x in LEDGER.items() if x["date"].startswith("2026-11") and x["direction"] == "debit"
       and x["status"] == "success"}
top = max(nov, key=lambda k: nov[k]["amount"] - nov[k]["refunded"])
q("What was my single largest expense in November 2026?", float(nov[top]["amount"] - nov[top]["refunded"]), [top],
  "max")
ids, v = spend(lambda x: x["category"] == "Transfers")
q("How much money did I send to friends?", v, ids, "sum")
ids = [k for k, x in LEDGER.items() if x["date"].startswith("2026-11") and x["category"] == "Income"]
q("What was my total income in November 2026?", float(sum(LEDGER[k]["amount"] for k in ids)), ids, "sum")
ids, v = spend(lambda x: x["category"] == "Transport" and x["date"].startswith("2026-10"))
q("What was my average cab or bike ride cost in October 2026?", v / len(ids), ids, "avg")
oct_ids = [k for k, x in LEDGER.items() if x["date"].startswith("2026-10") and x["direction"] == "debit"
           and x["status"] == "success"]
by_cat = {}
for k in oct_ids:
    by_cat.setdefault(LEDGER[k]["category"], []).append(k)
best = max(by_cat, key=lambda c: sum(LEDGER[k]["amount"] - LEDGER[k]["refunded"] for k in by_cat[c]))
q("Which category did I spend the most on in October 2026?",
  float(sum(LEDGER[k]["amount"] - LEDGER[k]["refunded"] for k in by_cat[best])), by_cat[best], "group_sum",
  f"answer category: {best}")
SQL[-1]["expected_group"] = best

out = {"version": 1, "generated_by": "scripts/build_golden_set.py",
       "notes": "Synthetic, anonymized. Amounts in INR. Ground truth follows the reconciliation rules in README.",
       "messages": ITEMS, "sql_questions": SQL}
(ROOT / "evals").mkdir(exist_ok=True)
(ROOT / "evals" / "golden_set.json").write_text(json.dumps(out, indent=2, ensure_ascii=False))
n_noise = sum(1 for i in ITEMS if i["expected"] and not i["expected"]["is_transaction"])
print(f"{len(ITEMS)} messages ({n_noise} noise, {len(REVIEW)} ambiguous), {len(SQL)} SQL questions, "
      f"{len(LEDGER)} ledger transactions")
