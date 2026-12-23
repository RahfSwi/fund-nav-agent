"""The JSON schema the model must answer with (OpenAI structured outputs, strict).

Every property is required; a value the document may not state is nullable, so the model cannot leave a field out
without saying so. The same lesson as the document agent's certificate schema.
"""

FEE_KEYS = [
    "subscription_fee", "management_fee", "operating_expenses", "custody_fee", "spv_setup_fee",
    "spv_additional_setup_fee", "audit_fee", "board_remuneration", "regulatory_fee", "tadawul_fee",
    "developer_performance_fee", "acquisition_fee", "disposal_fee", "property_management_fee",
    "leasing_contract_fee", "other",
]
KINDS = ["percent", "percent_range", "fixed_amount"]
PERIODS = ["per_year", "one_time", "per_event"]
FREQUENCIES = ["annual", "semi_annual", "quarterly", "one_time", "on_event", "unknown"]
BASES = [
    "fund_assets", "net_asset_value", "assets_after_expenses_and_liabilities", "subscription_amount",
    "redeemed_units_nav", "purchase_price", "sale_price", "rental_income", "none", "unknown",
]


def _nullable(kind: str) -> dict:
    return {"type": [kind, "null"]}


FEE = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "key": {"type": "string", "enum": FEE_KEYS},
        "name_en": {"type": "string"},
        "kind": {"type": "string", "enum": KINDS},
        "value": {"type": "number"},
        "value_max": _nullable("number"),
        "period": {"type": "string", "enum": PERIODS},
        "accrual_frequency": {"type": "string", "enum": FREQUENCIES},
        "payment_terms": _nullable("string"),
        "minimum_sar": _nullable("number"),
        "paid_frequency": {"type": "string", "enum": FREQUENCIES},
        "basis": {"type": "string", "enum": BASES},
        "payer": {"type": "string", "enum": ["fund", "unitholder", "unknown"]},
        "vat_applies": _nullable("boolean"),
        "page": {"type": "integer"},
        "quote": {"type": "string"},
        "notes": {"type": "string"},
    },
    "required": ["key", "name_en", "kind", "value", "value_max", "period", "paid_frequency", "basis",
                 "payer", "accrual_frequency", "payment_terms", "minimum_sar", "vat_applies", "page", "quote", "notes"],
}

TERMS_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "fund_name_en": _nullable("string"),
        "currency": _nullable("string"),
        "initial_unit_price": _nullable("number"),
        "day_count": _nullable("integer"),
        "valuation": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "frequency": {"type": "string", "enum": FREQUENCIES},
                "months": {"type": "array", "items": {"type": "integer"}},
                "weekday": _nullable("string"),
                "occurrence": _nullable("string"),
                "if_not_business_day": _nullable("string"),
                "page": _nullable("integer"),
                "quote": _nullable("string"),
            },
            "required": ["frequency", "months", "weekday", "occurrence", "if_not_business_day", "page", "quote"],
        },
        "fees": {"type": "array", "items": FEE},
        "redemption_tiers": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False,
                "properties": {"label": {"type": "string"}, "percent": {"type": "number"},
                               "page": {"type": "integer"}, "quote": {"type": "string"}},
                "required": ["label", "percent", "page", "quote"],
            },
        },
        "worked_example": {
            "type": ["object", "null"], "additionalProperties": False,
            "properties": {"total_assets": {"type": "number"}, "management_fee": {"type": "number"},
                           "other_fees": {"type": "number"}, "nav": {"type": "number"},
                           "pages": {"type": "array", "items": {"type": "integer"}},
                           "quote": {"type": "string"}},
            "required": ["total_assets", "management_fee", "other_fees", "nav", "pages", "quote"],
        },
        "unclear": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["fund_name_en", "currency", "initial_unit_price", "day_count", "valuation", "fees",
                 "redemption_tiers", "worked_example", "unclear"],
}
