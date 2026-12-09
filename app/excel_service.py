import io
from datetime import datetime
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

HEADER_FILL = PatternFill("solid", fgColor="1E293B")
SUBHEADER_FILL = PatternFill("solid", fgColor="F1F5F9")
KEYENCE_FILL = PatternFill("solid", fgColor="EFF6FF")
HEADER_FONT = Font(bold=True, color="FFFFFF", size=10)
BOLD_FONT = Font(bold=True, size=10)
THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)

def build_data_excel(section_cfg: dict, samples: list[dict]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"

    ws.cell(1, 2, section_cfg["title"]).font = Font(bold=True, size=11)
    ws.cell(9, 1, "No.").font = HEADER_FONT
    ws.cell(9, 1).fill = HEADER_FILL
    ws.cell(9, 1).alignment = Alignment(horizontal="center")

    row_labels = {
        2: "Category", 3: "PRINT DIM #", 4: "NOM.", 5: "UPPER TOL.",
        6: "LOW TOL.", 7: "USL", 8: "LSL", 9: "Measure Method",
    }
    for r, label in row_labels.items():
        cell = ws.cell(r, 2, label)
        cell.font = HEADER_FONT if r in (3, 9) else BOLD_FONT
        cell.fill = HEADER_FILL if r in (3, 9) else SUBHEADER_FILL
        cell.border = THIN_BORDER

    for col_def in section_cfg["columns"]:
        c = col_def["col_idx"]
        is_keyence = col_def["keyence_no"] is not None
        vals = {
            2: col_def["category"], 3: col_def["print_dim"], 4: col_def["nom"],
            5: col_def["utol"], 6: col_def["ltol"], 7: col_def["usl"],
            8: col_def["lsl"], 9: col_def["method"],
        }
        for r, val in vals.items():
            cell = ws.cell(r, c, val)
            cell.alignment = Alignment(horizontal="center")
            cell.border = THIN_BORDER
            if r in (3, 9):
                cell.font = HEADER_FONT
                cell.fill = HEADER_FILL
            elif is_keyence:
                cell.fill = KEYENCE_FILL

    for idx, sample in enumerate(samples):
        r = 10 + idx
        c_no = ws.cell(r, 1, sample["sample_no"])
        c_no.alignment = Alignment(horizontal="center")
        c_no.border = THIN_BORDER

        dt_val = datetime.strptime(sample["date"], "%Y-%m-%d")
        c_dt = ws.cell(r, 2, dt_val)
        c_dt.number_format = "yyyy-mm-dd"
        c_dt.alignment = Alignment(horizontal="center")
        c_dt.border = THIN_BORDER

        readings = sample.get("readings", {})
        for col_def in section_cfg["columns"]:
            c = col_def["col_idx"]
            dim_key = col_def["dim"]
            cell = ws.cell(r, c)
            cell.border = THIN_BORDER
            cell.alignment = Alignment(horizontal="right")
            if col_def["keyence_no"] is not None and dim_key in readings and readings[dim_key] is not None:
                cell.value = float(readings[dim_key])
                cell.number_format = "0.000"

    ws.freeze_panes = "C10"
    ws.column_dimensions["A"].width = 7
    ws.column_dimensions["B"].width = 16
    for col_def in section_cfg["columns"]:
        ws.column_dimensions[col_def["col_letter"]].width = 13

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
