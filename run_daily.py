"""Daily job: Stage 1 screen -> Stage 2 DDS -> CSV, history, HTML report."""
import datetime
import json
import os
import sys
from zoneinfo import ZoneInfo

import pandas as pd

import dds_screen as d
import build_report as br

DOCS = "docs"
TIMEZONE = "America/Chicago"      # change if you are in another time zone


def main():
    os.makedirs(os.path.join(DOCS, "archive"), exist_ok=True)
    now = datetime.datetime.now(ZoneInfo(TIMEZONE))

    candidates = d.stage1()
    if not candidates:
        print("Stage 1 returned nothing.")
        sys.exit(1)
    n_screened = len(candidates)
    print(f"\nStage 2: scoring {n_screened} stocks with DDS...\n")
    df = d.run(candidates)

    if "DDS" not in df.columns or not (df["Status"] == "OK").any():
        print("No stock could be scored today (Yahoo may be blocking). Keeping yesterday's report.")
        sys.exit(1)

    ok = df[df["Status"] == "OK"].sort_values("DDS", ascending=False)
    top = ok.head(br.TOP_N)

    df.to_csv(os.path.join(DOCS, "dds_results.csv"), index=False)

    # running history of each day's top results (useful when you refine the metric later)
    hist_path = os.path.join(DOCS, "history.csv")
    hist = top[["Ticker", "DDS", "Price", "discount"]].copy()
    hist.insert(0, "Date", now.date().isoformat())
    hist.to_csv(hist_path, mode="a", header=not os.path.exists(hist_path), index=False)

    summary = br.summarize_ai(top, ok, n_screened)
    ai_used = summary is not None
    if not ai_used:
        summary = br.summarize_rules(top, ok, n_screened)

    when_text = now.strftime("%A, %B %d, %Y · updated %I:%M %p %Z").replace(" 0", " ")
    page = br.build_html(top, ok, summary, when_text, ai_used, n_screened)
    with open(os.path.join(DOCS, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    with open(os.path.join(DOCS, "archive", now.date().isoformat() + ".html"), "w", encoding="utf-8") as f:
        f.write(page)

    # small files for the email step
    with open("email_data.json", "w", encoding="utf-8") as f:
        json.dump(dict(summary=summary, date=now.strftime("%A, %B %d, %Y"),
                       top=[dict(ticker=r["Ticker"], name=r.get("Name"), dds=round(float(r["DDS"]), 1),
                                 discount=round(float(r["discount"]) * 100), price=r.get("Price"))
                            for _, r in top.head(5).iterrows()]), f, default=str)
    print("Report written.")


if __name__ == "__main__":
    main()
