# CFAI 2.0 — Optional historical tax-slip JSON exchange (v1)

The external notebook is the teammate's independent contribution, linked from Client & finances. It is **optional**. No notebook execution, authentication, PDF processing or extraction is required for CFAI. Its latest output has not been certified against this interface. If needed, manually transform fictional output to this format. Do not upload personal records. Manual profile input is the authoritative source for future projection assumptions.

## Exchange contract

One UTF-8 JSON object per file (UTF-8 BOM accepted), at most 256 KiB. Three required fields:

- `document_type`: exact supported type (case-sensitive).
- `tax_year`: integer 2000–2026, inclusive, the year the reported income/amount relates to, not the year the return is filed. This is the project snapshot range.
- `boxes`: object mapping a two- or three-digit box number, optionally ending in an uppercase letter, to a CAD amount. Use decimal strings such as `"75000.00"` (preferred), or ordinary JSON numbers with at most two decimal places and 12 integer digits. Negative values can be staged as historical data; `null` means not supplied, not zero. At least one non-null box required; at most 200 entries. Scientific notation, commas, currency signs, boolean values, duplicate keys, nonfinite amounts, arrays, and arbitrary text are not accepted. Only include monetary boxes, not identifying or categorical boxes. The importer does not determine whether a numeric value actually belongs to a monetary box; the user is responsible for that distinction. A structurally valid box is not proof of a valid CRA slip or box meaning.

Optional `schema` must equal `cfai_tax_slip_v1`. Optional `special_fields` must be `{}` (legacy envelope compatibility). No personal identifying information or other fields allowed. No automatic totals across slips. Identical normalized slips within a staging session are flagged; the user can clear the session if two real fictional slips happen to be identical.

```json
{
  "schema": "cfai_tax_slip_v1",
  "document_type": "T4",
  "tax_year": 2025,
  "boxes": {"14": "75000.00", "16": "3500.00", "22": "12000.00"}
}
```

```json
{"document_type":"T4A","tax_year":2025,"boxes":{"018":"1000.00","022":"150.00"}}
```

Accepted **structural** types: T4, T4A, T4A(P), T4A(OAS), T4E, T4RSP, T4RIF, T5, T3, T5008, T2202, T4FHSA. These are not full type-specific tax-return validators. Only ordinary nonnegative T4 boxes 14, 16, 16A, 18, 22 and T5 box 13 have existing historical labels. All other populated boxes remain displayed and explicitly unmapped. The T4 box 14 amount can be explicitly copied as a proposed future salary, with subsequent questionnaire review; no other values alter inputs. No automatic deduction, taxable income, withholding, cost basis, eligibility, tax credit or projection inference from imported slips. Historical slips are not equivalent to a full client profile.

The external link is https://colab.research.google.com/drive/1L4mLAB_Jnk_QP_Nw9BbT-k--bchqvsWB?usp=sharing ; its access and execution are controlled by its owner. No slip is sent to Colab by CFAI. The optional local staging feature is transient and independent of the academic simulation. The actual notebook and synthetic generated output are useful only if claiming verified interoperability; that claim is explicitly outside the acceptance gate.
