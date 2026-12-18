# PDF catalog V4 quality notes

## Property data path

The catalog uses `core.property_selection` and its existing exact-code detail
adapter. Incomplete search summaries are enriched before the card model is
created. `core.property_values` extracts only known human-readable labels and
numeric fields; dictionaries, lists rendered as Python representations, UUIDs
and object IDs are not accepted as display text. PDF quantity formatting is
applied only to quantities and prices; advertisement codes and contact
identifiers remain identifiers.

## Persian font

The repository includes Vazirmatn Regular/Medium/Bold with an SIL Open Font
License 1.1 notice at `apps/web/static/fonts/OFL.txt`. The requested Vazir
Sharif family was not found locally. The renderer emits a warning when using
Vazirmatn so that it is not mistaken for Vazir Sharif. An operator with an
authorized local Vazir/Vazir Sharif font can configure the renderer process:

```text
ADVISOR24_CATALOG_FONT_PATH=/absolute/path/to/authorized-font.ttf
```

The font is checked for a Vazir family name and embedded in the generated PDF.
An explicitly configured path that is missing or belongs to another family
fails PDF generation rather than silently falling back.

## Layout behavior

Rows, columns, orientation, density, card font mode/override, image proportion
and note lines are validated per saved catalog settings. Nine-card standard
layouts were rendered in both A4 landscape and portrait, rasterized and visually
reviewed. Per-property text is measured and font size is reduced in quarter
point steps down to 6.5 pt. If required card fields still cannot fit, rendering
fails with a Persian explanation; descriptions are included only when they fit.

## Local verification

```powershell
.venv\Scripts\python.exe scripts\smoke_property_catalog.py
.venv\Scripts\python.exe scripts\create_catalog_v4_samples.py
```

The sample generator writes fixture-only PDFs and PNGs under
`artifacts/catalog-v4/`; it does not contact the MelkeTabriz API or Bale.
