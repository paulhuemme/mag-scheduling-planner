import io
import re

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from django.views import View
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import Personnel, RosterEvent
from .units import current_unit


HEADERS = ['Name', 'Category', 'Subcategory', 'Qualification', 'Role', 'Notes']


def excel_text(value):
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(value or ''))[:32767]


def build_roster_workbook(title, rows, unit_name):
    """Create a readable XLSX; all user-entered values remain literal text."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Roster'
    sheet.sheet_view.showGridLines = False
    sheet.merge_cells('A1:F1')
    sheet['A1'] = excel_text(f'{unit_name} — {title}')
    sheet['A2'] = 'Total Personnel'
    sheet['B2'] = len(rows)
    sheet.append([])
    for column, header in enumerate(HEADERS, start=1):
        sheet.cell(4, column, header)
    for row_number, row in enumerate(rows, start=5):
        for column, value in enumerate(row, start=1):
            # XLSX cells cannot contain XML control characters; never interpret names/notes as formulas.
            text = excel_text(value)
            cell = sheet.cell(row_number, column, text)
            cell.data_type = 's'
            cell.font = Font(name='Calibri', size=11, color='000000')
            cell.alignment = Alignment(vertical='top', wrap_text=True)
            if row_number % 2:
                cell.fill = PatternFill('solid', fgColor='F2F4F5')
    # Assign the title explicitly as text, too, even when a roster name starts with '='.
    sheet['A1'].data_type = 's'
    sheet['A1'].font = Font(name='Calibri', size=16, bold=True, color='202020')
    sheet['A1'].alignment = Alignment(vertical='center')
    sheet.row_dimensions[1].height = 30
    for cell in sheet[4]:
        cell.font = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='303030')
        cell.alignment = Alignment(vertical='center')
    sheet.row_dimensions[4].height = 24
    for column, width in enumerate((28, 22, 24, 28, 24, 60), start=1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = 'A5'
    sheet.auto_filter.ref = f'A4:F{max(4, 4 + len(rows))}'
    sheet.print_title_rows = '1:4'
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)
    return output


class RosterExcelView(LoginRequiredMixin, View):
    def get(self, request, pk=None):
        if pk is None:
            title = 'Master Roster'
            people = Personnel.objects.filter(is_active=True).select_related('category', 'subcategory', 'qualification').order_by(
                'category__order', 'category__name', 'subcategory__order', 'subcategory__name', 'order', 'name')
            rows = [[person.name, person.category.name if person.category else '',
                     person.subcategory.name if person.subcategory else '',
                     person.qualification.name if person.qualification else '', '', ''] for person in people]
        else:
            roster = get_object_or_404(RosterEvent, pk=pk, is_active=True)
            title = roster.title
            members = roster.members.select_related('personnel__category', 'personnel__subcategory', 'personnel__qualification', 'pilot').order_by(
                'personnel__category__order', 'personnel__category__name', 'personnel__order', 'pilot__order', 'personnel__name', 'pilot__name')
            rows = [[member.display_name, member.display_category,
                     member.personnel.subcategory.name if member.personnel and member.personnel.subcategory else '',
                     member.display_qualification, member.role, member.notes] for member in members]
        filename = f'{current_unit().slug}-{slugify(title)[:100] or "roster"}.xlsx'
        response = FileResponse(build_roster_workbook(title, rows, current_unit().name), as_attachment=True, filename=filename,
                                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Cache-Control'] = 'private, no-store'
        return response
