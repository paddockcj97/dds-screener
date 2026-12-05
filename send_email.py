"""Emails the report link, the summary and the top 5 using Gmail (credentials come from GitHub Secrets)."""
import html
import json
import os
import smtplib
import sys
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

user = os.environ.get("GMAIL_ADDRESS")
password = os.environ.get("GMAIL_APP_PASSWORD")
to = os.environ.get("TO_ADDRESS") or user
url = os.environ.get("PAGES_URL", "")

if not user or not password:
    print("Email secrets not set - skipping email.")
    sys.exit(0)

data = json.load(open("email_data.json", encoding="utf-8"))
lines = [f"{t['ticker']}  DDS {t['dds']}  ({t['discount']}% below conservative value)" for t in data["top"]]
text = (f"Durable Discount Screener - {data['date']}\n\nOpen the full report: {url}\n\n{data['summary']}\n\n"
        "Top 5:\n" + "\n".join(lines) + "\n\nResearch screen, not investment advice.")
rows = "".join(
    f"<tr><td style='padding:6px 10px'><b>{html.escape(t['ticker'])}</b> "
    f"<span style='color:#667'>{html.escape(str(t['name'] or ''))}</span></td>"
    f"<td style='padding:6px 10px;text-align:right'><b>{t['dds']}</b></td>"
    f"<td style='padding:6px 10px;text-align:right'>{t['discount']}% below value</td></tr>" for t in data["top"])
body = f"""<div style="font-family:-apple-system,Segoe UI,Arial,sans-serif;max-width:560px;color:#131923">
<h2 style="margin:0 0 4px">Durable Discount Screener</h2><div style="color:#667;margin-bottom:14px">{html.escape(data['date'])}</div>
<p style="margin:0 0 16px"><a href="{html.escape(url)}" style="background:#0f4c52;color:#fff;padding:10px 18px;border-radius:8px;text-decoration:none;display:inline-block">Open the full report</a></p>
<p style="line-height:1.5">{html.escape(data['summary'])}</p>
<table style="border-collapse:collapse;width:100%;font-size:15px;margin-top:10px">{rows}</table>
<p style="color:#889;font-size:12px;margin-top:18px">Research screen, not investment advice.</p></div>"""

msg = MIMEMultipart("alternative")
msg["Subject"] = f"DDS screener: top pick {data['top'][0]['ticker']} ({data['date']})" if data["top"] else "DDS screener"
msg["From"], msg["To"] = user, to
msg.attach(MIMEText(text, "plain"))
msg.attach(MIMEText(body, "html"))
try:
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(user, password)
        s.sendmail(user, [to], msg.as_string())
    print("Email sent.")
except Exception as e:
    print("Email failed:", e)
    sys.exit(1)
