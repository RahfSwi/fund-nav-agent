"""HTTP routes. The page is served from the same origin and loads nothing from anywhere else."""
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from src.core.settings import Settings
from src.services.terms_reader.reader import compare

from . import service
from .schemas import AssumptionsIn, FundIn, NavRequest, TermsComparisonRequest

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).resolve().parent / "static"
SAMPLE = ROOT / "samples" / "terms" / "SNB-Capital-Real-Estate-Fund-Terms-AR.pdf"
SAMPLE_INVOICES = ROOT / "samples" / "invoices"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter()


def _bad(e: service.BadRequest, status: int = 400):
    return JSONResponse(status_code=status, content={"detail": e.message, "problems": e.problems})


@router.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", media_type="text/html")


@router.get("/api/v1/health")
def health():
    return {"status": "ok", "model_available": bool(Settings.from_env().openai_api_key)}


@router.get("/api/v1/defaults")
def defaults():
    """The case-study fund and the proposed assumptions, so the page and the API agree."""
    return {"fund": FundIn().model_dump(mode="json"), "assumptions": AssumptionsIn().model_dump(mode="json")}


@router.get("/api/v1/sample")
def sample():
    """The public sample document bundled with the project, so the demo does not depend on a file on disk."""
    if not SAMPLE.exists():
        raise HTTPException(404, "no sample document is bundled")
    return FileResponse(SAMPLE, media_type="application/pdf", filename=SAMPLE.name)


@router.post("/api/v1/terms")
async def terms(request: Request, use_model: bool = False, model_only: bool = False):
    """The body is the PDF itself (Content-Type: application/pdf). Returns the terms the agent read."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > service.MAX_PDF_BYTES:
        return _bad(service.BadRequest(f"The PDF is larger than {service.MAX_PDF_BYTES // (1024 * 1024)} MB."), 413)
    pdf = await request.body()
    try:
        read, usage = await run_in_threadpool(service.read_terms, pdf, use_model, model_only=model_only)
    except service.BadRequest as e:
        return _bad(e, 413 if "larger than" in e.message else 400)
    return {"terms": read.model_dump(mode="json"), "model_usage": usage}


@router.post("/api/v1/terms/compare")
def compare_terms(req: TermsComparisonRequest):
    agreement, warnings, _ = compare(req.rules, req.model)
    return {"agreement": agreement, "warnings": warnings}


@router.post("/api/v1/source-image")
async def source_image(request: Request):
    from src.services.terms_reader.source_image import render_source

    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > service.MAX_PDF_BYTES + 16384:
        raise HTTPException(413, "PDF too large")
    async with request.form(max_files=1, max_fields=5) as form:
        upload = form.get("file")
        if not hasattr(upload, "read"):
            raise HTTPException(400, "Choose a PDF")
        pdf = await upload.read(service.MAX_PDF_BYTES + 1)
        if len(pdf) > service.MAX_PDF_BYTES or not pdf.startswith(b"%PDF-"):
            raise HTTPException(400, "Invalid PDF")
        try:
            image = await run_in_threadpool(render_source, pdf, int(form.get("page", 0)),
                str(form.get("quote", ""))[:700], form.get("full") == "true", str(form.get("value", ""))[:50])
        except (ValueError, RuntimeError):
            raise HTTPException(400, "Cannot render this page")
    if image is None:
        return Response(status_code=204)
    return Response(image, media_type="image/jpeg")


@router.post("/api/v1/operational-summary")
async def operational_summary(request: Request):
    """Generate an English handout from the reading currently displayed."""
    from html import escape
    from src.core.models import Terms
    from pydantic import ValidationError
    import pymupdf

    payload = await request.body()
    if len(payload) > 1_000_000:
        raise HTTPException(413, "Reading too large")
    try:
        terms = Terms.model_validate_json(payload)
    except ValidationError:
        raise HTTPException(422, "Invalid reading")
    rows = []
    for fee in terms.fees:
        value = str(fee.value) + (f"–{fee.value_max}" if fee.value_max is not None else "")
        unit = " SAR" if fee.kind == "fixed_amount" else "%"
        page = ", ".join(str(e.page) for e in fee.evidence)
        detail = " · ".join(str(s).replace("_", " ") for s in
                            (fee.basis, fee.period, fee.payment_terms or fee.paid_frequency, fee.payer))
        rows.append(f"<p><b>{escape(fee.name_en)}</b> · {value}{unit} · p. {page}<br>{escape(detail)}</p>")
    for tier in terms.redemption_tiers:
        rows.append(f"<p>Redemption · {escape(tier.label)} · {tier.percent}%</p>")
    valuation = terms.valuation
    schedule = "" if not valuation else " · ".join([
        valuation.occurrence + " " + valuation.weekday, str(valuation.months),
        valuation.if_not_business_day.replace("_", " ")])
    markup = ("<h1>Operational summary</h1><h2>" + escape(terms.fund_name_en or "Fund") + "</h2>"
              + "<p>" + escape(schedule) + "</p>" + "".join(rows))
    import io
    stream = io.BytesIO()
    story = pymupdf.Story(html=markup, user_css="body{font-family:sans-serif;font-size:10pt;color:#18343b}")
    page = pymupdf.paper_rect("a4")
    with pymupdf.DocumentWriter(stream) as writer:
        story.write(writer, lambda number, filled: (page, page + (40, 40, -40, -40), None))
    return Response(stream.getvalue(), media_type="application/pdf")


@router.get("/api/v1/sample-invoices")
def sample_invoices(layouts: bool = False, workspace: bool = False):
    if workspace:
        return {"invoices": sorted(p.name for p in (SAMPLE_INVOICES / "workspace").glob("*.pdf"))}
    """The synthetic invoices bundled with the project (every vendor and number is invented)."""
    return {"invoices": sorted(p.name for p in SAMPLE_INVOICES.glob("demo_*.pdf" if layouts else "invoice_*.pdf"))}


@router.get("/api/v1/sample-invoices/{name}")
def sample_invoice(name: str):
    if name in {p.name for p in (SAMPLE_INVOICES / "workspace").glob("*.pdf")}:
        return FileResponse(SAMPLE_INVOICES / "workspace" / name, media_type="application/pdf", filename=name)
    path = SAMPLE_INVOICES / name
    if name not in {p.name for pattern in ("invoice_*.pdf", "demo_*.pdf") for p in SAMPLE_INVOICES.glob(pattern)}:       # only the bundled files, by exact name
        raise HTTPException(404, "no such sample invoice")
    return FileResponse(path, media_type="application/pdf", filename=name)


@router.post("/api/v1/invoices")
async def invoice(request: Request):
    from pydantic import ValidationError
    from src.core.models import Terms
    if not request.headers.get("content-type","").startswith("multipart/form-data"):
        return _bad(service.BadRequest("Upload the invoice PDF with its fund terms."))
    limit = service.MAX_INVOICE_BYTES
    size = request.headers.get("content-length", "")
    if size.isdigit() and int(size) > limit + 2 * 1024 * 1024:
        return _bad(service.BadRequest("The invoice is too large."), 413)
    try:
        async with request.form(max_files=1, max_fields=1, max_part_size=2*1024*1024) as form:
            upload = form.get("file")
            if not hasattr(upload, "read"):
                return _bad(service.BadRequest("Choose an invoice PDF."))
            terms = Terms.model_validate_json(form.get("terms", ""))
            pdf = await upload.read(limit + 1)
        read = await run_in_threadpool(service.read_invoice_pdf, pdf, terms)
    except (ValidationError, TypeError):
        return _bad(service.BadRequest("Supply the current fund terms."))
    except service.BadRequest as e:
        return _bad(e, 413 if "larger than" in e.message else 400)
    return {"invoice": read.model_dump(mode="json")}


@router.post("/api/v1/invoices/review")
def invoices_review(req: NavRequest):
    """Check invoices against the Terms and propose the entries. Nothing is posted."""
    try:
        reviews = service.review_invoices(req)
    except service.BadRequest as e:
        return _bad(e, 422)
    return {"reviews": [r.model_dump(mode="json") for r in reviews]}


@router.post("/api/v1/nav")
def nav(req: NavRequest):
    try:
        return service.summary(service.compute(req))
    except service.BadRequest as e:
        return _bad(e, 422)


@router.post("/api/v1/workbook")
def workbook(req: NavRequest):
    try:
        data = service.workbook_bytes(req)
    except service.BadRequest as e:
        return _bad(e, 422)
    return Response(data, media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="NAV_workbook.xlsx"'})
