# Fund NAV Agent

**AI-powered document processing & financial automation**

![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white) ![OpenAI](https://img.shields.io/badge/OpenAI-412991?style=flat-square) ![Excel](https://img.shields.io/badge/Excel-217346?style=flat-square)

Preparing a NAV workbook starts with understanding the fund's Terms and Conditions. Fees, payment schedules and valuation rules are often spread across multiple pages and require manual interpretation.

I built Fund NAV Agent to automate this process, from reading the original Arabic document to generating a financial workbook that can be reviewed by an accountant. The application combines AI-based document extraction with deterministic financial calculations to keep results transparent and reproducible.

![NAV dashboard](assets/nav-dashboard.png)

## 01 — Key Features

- **Document extraction:** Extracts fee rates, calculation bases, payment schedules and valuation rules from Arabic PDFs using structured outputs.
- **Source traceability:** Links extracted terms to original pages and quotations, highlights supporting text when a reliable match is found, and preserves original model outputs separately from edited inputs.
- **Financial engine:** Calculates daily rental income, expense accruals and NAV per unit, with configurable fee bases, valuation dates, payment schedules and VAT assumptions.
- **Excel reporting:** Generates linked financial statements, fee schedules and daily calculations with editable assumptions.
- **Invoice reconciliation:** Matches invoices to fund terms, calculates expected amounts, flags differences and suggests accounting entries for review.

## 02 — System Architecture

```mermaid
flowchart TD
    A[Fund Terms and Conditions] --> B[AI Extraction]
    A -.-> C[Optional Deterministic Parsing]
    B --> D[Review and Validation]
    C -.-> D
    D --> E[NAV Calculation Engine]
    F[Invoices] --> G[Invoice Review]
    D --> G
    E --> G
    E --> H[Dynamic Excel Workbook]
    G --> H
    style E fill:#167d78,stroke:#167d78,color:#fff
    style H fill:#167d78,stroke:#167d78,color:#fff
```

## 03 — Engineering Decisions

**Separating AI from financial calculations.** I chose to use the language model for document interpretation and invoice matching, while keeping financial calculations in a deterministic engine. This makes the results reproducible and easier to test.

**Avoiding circular dependencies.** The default daily NAV-based fee model uses the previous day's closing NAV. Alternative calculation bases can be configured.

**Combining AI and rule-based extraction.** Optional deterministic parsing provides a second extraction method for comparison and review.

**Preserving traceability.** Original model outputs remain separate from reviewed inputs, so changes can be distinguished from extracted information.

**Financial precision.** Python Decimal reduces binary floating-point precision issues in financial calculations.

## 04 — Financial Modelling & Results

The demonstration uses publicly available Terms and Conditions of the SNB Capital Real Estate Fund and illustrative financial assumptions for 2026.

| Model input | Value |
|---|---:|
| Initial fund size | SAR 100,000,000 |
| Investment property | SAR 90,000,000 |
| Cash | SAR 10,000,000 |
| Annual rental yield | 7% |
| Initial unit price | SAR 10.00 |
| Units outstanding | 10,000,000 |

| Year-end metric | Value |
|---|---:|
| Annual rental income | SAR 6,300,000.00 |
| Fees | SAR 1,735,179.32 |
| VAT | SAR 252,776.90 |
| Net income | SAR 4,312,043.78 |
| Closing NAV | SAR 104,312,043.78 |
| **Closing NAV per unit** | **SAR 10.4312** |
| Modelled NAV growth | +4.31% |

The model applies the full operating expense estimate in the absence of actual expense data. Fee bases and VAT treatment are configurable. Property is held at cost in this example.

> These figures are illustrative and do not reflect actual fund performance.

## 05 — Generated Financial Workbook

The formula-driven workbook allows users to inspect calculations, change assumptions and review financial results.

| Worksheet | Purpose |
|---|---|
| Summary | NAV and reconciliation results |
| Terms | Extracted terms and source references |
| Assumptions | Editable financial inputs |
| Fees | Supporting fee calculations |
| Income Statement | Income and expenses by period |
| Balance Sheet | Assets, liabilities and NAV |
| Journal | Double-entry accounting entries |
| Daily | Daily balances and accruals |
| Invoices | Invoice comparisons and suggested entries, when provided |

![Balance sheet and reconciliation checks](assets/financial-workbook.png)

## 06 — Application Walkthrough

### Document Extraction

The demonstration extracted 49 entries: 45 fee entries and 4 redemption tiers. Users can inspect fee bases, payment schedules, source pages and comparisons with deterministic rules.

![Extracted financial terms](assets/document-extraction.png)

### Source Verification

Extracted terms can be reviewed alongside the original Arabic PDF, including highlighted supporting text where available.

![Source traceability](assets/source-traceability.png)

### Invoice Reconciliation

Five synthetic invoices demonstrate the review workflow: one matched the expected amount, three differed and one had no matching fee. Suggested entries are not posted automatically.

![Invoice review](assets/invoice-reconciliation.png)

## 07 — Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, FastAPI |
| AI integration | OpenAI API, structured outputs |
| PDF processing | PyMuPDF, pypdf |
| Data validation | Pydantic |
| Financial calculations | Python Decimal |
| Excel generation | XlsxWriter, Excel formulas |
| Frontend | HTML, CSS, JavaScript |
| Testing | pytest |
| Containerization | Docker |

## 08 — Testing & Validation

The validation approach covers structured inputs and outputs, fee accruals, workbook formulas, invoice discrepancies and financial reconciliation. The illustrated workbook passes its balance sheet and journal checks. Broader extraction accuracy across different funds has not been established by this demonstration.

## 09 — Security & Design Considerations

The prototype uses server-side API key management and in-memory document handling. Document interpretation involves an external AI API. Production deployment would require verified data residency and retention policies, access controls, audit logging and regulatory assessment.

## 10 — Future Development

- Broader validation across fund types and document structures.
- Integration with accounting systems and actual financial records.
- Expanded valuation and transaction modelling.
- Production-grade access controls and audit trails.

## 11 — Getting Started

### Prerequisites

- Python 3.13
- An OpenAI API key for model-based extraction

### 1. Clone the repository

```bash
git clone https://github.com/RahfSwi/fund-nav-agent.git
cd fund-nav-agent
python -m venv .venv
```

### 2. Activate the virtual environment and install dependencies

Windows (PowerShell):

```powershell
.venv\Scripts\Activate.ps1
```

macOS / Linux:

```bash
source .venv/bin/activate
```

```bash
python -m pip install -r requirements.txt
```

### 3. Configure the API key

Set `OPENAI_API_KEY` as an environment variable. Optionally, set `FUND_NAV_OPENAI_MODEL` to a model available to your account. Keep API keys out of source control.

### 4. Run the application

```bash
python app.py
```

Open [http://127.0.0.1:8080](http://127.0.0.1:8080) in your browser and upload a fund Terms and Conditions PDF. Use public or synthetic documents for testing.

## 12 — Testing

Run the automated tests from the project directory:

```bash
python -m pytest
```

To include full workbook recalculation tests:

```bash
python -m pytest --run-slow
```

## About This Repository

This repository showcases the project's architecture, functionality and financial outputs.

**Developed by Rahf Swi**
