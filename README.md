# Fund NAV Agent

A Python application for reviewing fund terms, calculating daily NAV, exporting an Excel workbook and checking invoices.

## Local setup

Use Python 3.13. Install dependencies with `python -m pip install -r requirements.txt`, set `OPENAI_API_KEY` in your environment for model-based extraction, then run `python app.py`. Open http://127.0.0.1:8080 and upload a fund terms PDF. Set `FUND_NAV_OPENAI_MODEL` to a model available to your account.

The financial calculations support the fee schedules and assumptions implemented in this real estate fund example. The bundled invoices are synthetic. The sample fund terms used by the app and tests are included at `samples/terms/SNB-Capital-Real-Estate-Fund-Terms-AR.pdf`.
