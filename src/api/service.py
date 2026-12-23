"""What the routes do. Documents live in memory only: nothing the caller sends is written to disk or logged."""
from typing import Callable, Optional

from openai import OpenAIError
from pypdf.errors import PyPdfError

from src.core.models import Terms
from src.core.settings import Settings
from src.services.invoices.extract import read_invoice
from src.services.invoices.models import Invoice, InvoiceReview
from src.services.invoices.review import review_invoice
from src.services.nav_engine.engine import NavResult, compute_nav
from src.services.nav_engine.serialize import to_jsonable
from src.services.terms_reader import llm_reader
from src.services.terms_reader.reader import read_document
from src.services.terms_reader.validate import validate
from src.services.workbook.recalc import build_download

from .schemas import NavRequest

MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_INVOICE_BYTES = 10 * 1024 * 1024


class BadRequest(Exception):
    """The caller sent something we cannot use. `message` is safe to show."""

    def __init__(self, message: str, problems: Optional[list[str]] = None):
        super().__init__(message)
        self.message, self.problems = message, problems or []


def read_terms(pdf: bytes, use_model: bool, settings: Optional[Settings] = None,
               ask: Callable = llm_reader.ask_model, *, model_only: bool = False) -> tuple[Terms, Optional[dict]]:
    if not pdf.startswith(b"%PDF-"):
        raise BadRequest("The file is not a PDF.")
    if len(pdf) > MAX_PDF_BYTES:
        raise BadRequest(f"The PDF is larger than {MAX_PDF_BYTES // (1024 * 1024)} MB.")
    settings = settings or Settings.from_env()
    if (use_model or model_only) and not settings.openai_api_key:
        raise BadRequest("Reading with the model needs OPENAI_API_KEY in the server's environment.")
    try:
        if model_only:
            terms, usage = llm_reader.read_terms_llm(pdf, settings, ask)
            terms.warnings.extend(validate(terms))
            return terms, usage
        return read_document(pdf, settings, use_model=use_model, ask=ask)
    except PyPdfError:
        raise BadRequest("The PDF could not be read (damaged or protected).")
    except RuntimeError as e:                   # the model call failed
        raise BadRequest(f"The model could not read the document: {e}")
    except (OpenAIError, ValueError):
        raise BadRequest("The model could not read the document. Check the model connection and try again.")


def compute(req: NavRequest) -> NavResult:
    """Run the engine. Problems with the input become BadRequest with a message a person can act on."""
    from src.services.nav_engine.fees import MissingTerms

    try:
        fund, assumptions = req.fund.to_inputs(), req.assumptions.to_assumptions(req.terms)
    except ValueError as e:
        raise BadRequest(str(e))
    if fund.start.year != fund.end.year or (fund.end - fund.start).days > 365:
        raise BadRequest("The period must lie within one calendar year (the workbook covers up to 365 days).")
    try:
        result = compute_nav(req.terms, fund, assumptions)
    except MissingTerms as e:
        raise BadRequest("The terms do not give what the calculation needs.", e.problems)
    except ValueError as e:
        raise BadRequest(str(e))
    if len(result.valuation_days) < 2:
        raise BadRequest("The period must contain both valuation days (the workbook reports two).")
    return result


def summary(result: NavResult) -> dict:
    """The result as JSON for the page, without the thousands of daily rows and ledger entries."""
    data = to_jsonable(result)
    for heavy in ("daily", "entries", "assumptions"):
        data.pop(heavy, None)
    data["ok"] = result.ok
    data["year"] = {
        "rental_income": str(sum(p.rental_income for p in result.periods)),
        "net_income": str(sum(p.net_income for p in result.periods)),
        "vat": str(sum(p.vat for p in result.periods)),
    }
    return data


def read_invoice_pdf(pdf: bytes, terms: Terms, settings: Optional[Settings] = None, ask: Callable = None) -> Invoice:
    """Read one invoice and select a source row from the supplied terms."""
    if not pdf.startswith(b"%PDF-"):
        raise BadRequest("The file is not a PDF.")
    if len(pdf) > MAX_INVOICE_BYTES:
        raise BadRequest(f"The invoice is larger than {MAX_INVOICE_BYTES // (1024 * 1024)} MB.")
    settings = settings or Settings.from_env()
    if not settings.openai_api_key:
        raise BadRequest("Reading with the model needs OPENAI_API_KEY in the server's environment.")
    try:
        kwargs = {"ask": ask} if ask else {}
        return read_invoice(pdf, terms, settings, **kwargs)
    except PyPdfError:
        raise BadRequest("The invoice could not be read (damaged or protected).")
    except RuntimeError as e:
        raise BadRequest(f"The model could not read the invoice: {e}")
    except (OpenAIError, ValueError):
        raise BadRequest("OpenAI could not read the invoice. Try again or select deterministic parsing.")


def review_invoices(req: NavRequest, result: Optional[NavResult] = None) -> list[InvoiceReview]:
    """Each invoice checked against the Terms, with the entries proposed. Nothing is posted."""
    result = result or compute(req)
    fund, assumptions = req.fund.to_inputs(), req.assumptions.to_assumptions(req.terms)
    return [review_invoice(inv, req.terms, fund, assumptions, result) for inv in req.invoices]


def workbook_bytes(req: NavRequest) -> bytes:
    """Download the live workbook with values available even before Excel recalculates."""
    result = compute(req)
    reviews = review_invoices(req, result) if req.invoices else None
    return build_download(req.terms, req.fund.to_inputs(), req.assumptions.to_assumptions(req.terms), result, invoices=reviews)
