"""Bounded file decoder, launched in a dedicated resource-limited child process.

This module deliberately imports no database, application settings or user code.
"""
import csv
from contextlib import closing
import io
import json
import math
import os
if os.name != "nt":
    import resource
import sys
import zipfile
from datetime import date, datetime
from pathlib import Path

MAX_CELLS = 1_000_000
MAX_PAGES = 300
MAX_PIXELS = 40_000_000
MAX_UNPACKED = 128 * 1024 * 1024


def limits():
    ceiling = 512 * 1024 * 1024
    if os.name == "nt":
        # Set descendant, CPU and memory ceilings before reading any input.
        import ctypes, win32api, win32job
        global parser_job
        parser_job = win32job.CreateJobObject(None, "")
        kind = win32job.JobObjectExtendedLimitInformation
        limits = win32job.QueryInformationJobObject(parser_job, kind)
        basic = limits["BasicLimitInformation"]
        basic["LimitFlags"] = (win32job.JOB_OBJECT_LIMIT_PROCESS_TIME |
                               win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY |
                               win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS)
        basic["ActiveProcessLimit"] = 1
        basic["PerProcessUserTimeLimit"] = 60 * 10_000_000
        limits["ProcessMemoryLimit"] = ceiling
        win32job.SetInformationJobObject(parser_job, kind, limits)
        win32job.AssignProcessToJobObject(parser_job, win32api.GetCurrentProcess())
        if ctypes.CDLL("ucrtbase")._setmaxstdio(64) != 64:
            raise RuntimeError("Cannot apply file stream limit")
        return
    # Darwin rejects address-space/data limits; the parent monitors resident memory.
    if sys.platform != "darwin":
        resource.setrlimit(resource.RLIMIT_AS, (ceiling, ceiling))
        resource.setrlimit(resource.RLIMIT_DATA, (ceiling, ceiling))
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_UNPACKED, MAX_UNPACKED))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    os.umask(0o077)


def value(cell):
    if isinstance(cell, (datetime, date)):
        return cell.isoformat()
    if isinstance(cell, float) and not math.isfinite(cell):
        raise ValueError('Non-finite spreadsheet value')
    return cell


def text_bytes(path):
    raw = path.read_bytes()
    if b'\x00' in raw and not raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        raise ValueError('Text file contains binary data')
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16')
    return raw.decode('utf-8-sig')


def parse(path, suffix):
    if suffix in {'.png', '.jpg', '.jpeg', '.webp'}:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        with Image.open(path) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ValueError('Images must not exceed 40 million pixels')
            if image.format not in {'PNG', 'JPEG', 'WEBP'}:
                raise ValueError('Image format does not match an allowed image type')
            if getattr(image, 'n_frames', 1) != 1:
                raise ValueError('Animated images are not supported; upload a still image')
            image.verify()
            return {'kind': 'image', 'metadata': {'page_count': 1, 'width': image.width, 'height': image.height, 'text_available': False}}
    if suffix == '.pdf':
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(str(path)) as document:
            if len(document) > MAX_PAGES:
                raise ValueError('PDF files must not exceed 300 pages')
            pages = []
            for index in range(len(document)):
                with closing(document[index]) as page:
                    with closing(page.get_textpage()) as textpage:
                        pages.append(textpage.get_text_range())
            return {'kind': 'pdf', 'metadata': {'page_count': len(pages), 'text_available': any(p.strip() for p in pages),
                'text_pages': [i + 1 for i, p in enumerate(pages) if p.strip()]}, 'pages': pages}
    if suffix == '.xlsx':
        from openpyxl import load_workbook
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 10000 or sum(x.file_size for x in entries) > MAX_UNPACKED:
                raise ValueError('Workbook exceeds decompression resource limits')
            if any(x.flag_bits & 1 for x in entries):
                raise ValueError('Encrypted workbooks are not supported')
            if any('/externalLinks/' in x.filename or x.filename.endswith('vbaProject.bin') for x in entries):
                raise ValueError('Macro and external-link workbooks are not supported')
        raw = path.read_bytes()
        formulas = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        cached = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
        sheets, count = [], 0
        try:
            for source in formulas.worksheets:
                if source.max_row * source.max_column + count > MAX_CELLS:
                    raise ValueError('Workbooks must not exceed one million cells')
                rows, missing = [], []
                for index, (formula_row, cached_row) in enumerate(zip(source.iter_rows(), cached[source.title].iter_rows(), strict=True), 1):
                    count += len(formula_row)
                    if count > MAX_CELLS:
                        raise ValueError('Workbooks must not exceed one million cells')
                    cells = []
                    for column, (formula, result) in enumerate(zip(formula_row, cached_row, strict=True), 1):
                        cells.append(value(result.value))
                        if formula.data_type == 'f' and result.value is None:
                            missing.append({'row': index, 'column': column})
                    rows.append(cells)
                sheets.append({'name': source.title, 'rows': rows, 'missing_formula_cells': missing})
        finally:
            formulas.close()
            cached.close()
        return table_result(sheets)
    content = text_bytes(path)
    if suffix == '.csv':
        csv.field_size_limit(1024 * 1024)
        rows, count = [], 0
        for cells in csv.reader(io.StringIO(content)):
            count += len(cells)
            if count > MAX_CELLS:
                raise ValueError('CSV files must not exceed one million cells')
            rows.append(cells)
        return table_result([{'name': 'CSV', 'rows': rows, 'missing_formula_cells': []}])
    return {'kind': 'text', 'metadata': {'line_count': len(content.splitlines()), 'text_available': True}, 'text': content}


def table_result(sheets):
    return {'kind': 'table', 'metadata': {'sheets': [{'name': s['name'], 'rows': len(s['rows']),
        'columns': max((len(r) for r in s['rows']), default=0), 'missing_formula_count': len(s['missing_formula_cells'])} for s in sheets],
        'text_available': True}, 'sheets': sheets}


def render(path, suffix, page, destination):
    from PIL import Image, ImageOps
    if suffix == '.pdf':
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(str(path)) as document:
            if page < 1 or page > min(len(document), MAX_PAGES):
                raise ValueError('PDF page is outside the file')
            with closing(document[page - 1]) as source:
                scale = min(2.0, 2048 / max(source.get_size()))
                bitmap = source.render(scale=scale)
                try:
                    image = bitmap.to_pil()
                    image.save(destination, format='PNG')
                finally:
                    bitmap.close()
    else:
        if page != 1:
            raise ValueError('Images contain one page')
        with Image.open(path) as source:
            if source.width * source.height > MAX_PIXELS:
                raise ValueError('Images must not exceed 40 million pixels')
            image = ImageOps.exif_transpose(source)
            image.thumbnail((2048, 2048))
            image.save(destination, format='PNG')
    return {'page': page}


def read(folder, selection):
    parsed = json.loads((folder / 'parsed.json').read_text())
    kind = parsed['kind']
    offset, limit = selection.get('offset', 0), selection.get('limit', 100)
    query = selection.get('q', '').casefold()
    result = {'kind': kind, 'offset': offset}
    if kind == 'image':
        return {**result, 'total': 1, 'page': 1, 'text': '', 'text_available': False}
    if kind == 'table':
        name = selection.get('sheet') or parsed['sheets'][0]['name']
        sheet = next((s for s in parsed['sheets'] if s['name'] == name), None)
        if sheet is None:
            raise ValueError('Worksheet does not exist')
        rows = [(i, row) for i, row in enumerate(sheet['rows'], 1) if not query or query in json.dumps(row, ensure_ascii=False).casefold()]
        selected = rows[offset:offset + limit]
        result.update(sheet=name, total=len(rows), columns=[str(i + 1) for i in range(max((len(r) for _, r in selected), default=0))],
            rows=[r for _, r in selected], row_numbers=[i for i, _ in selected], missing_formula_cells=[c for c in sheet['missing_formula_cells'] if c['row'] in {i for i, _ in selected}])
    else:
        if kind == 'pdf':
            page = selection.get('page', 1)
            if page < 1 or page > len(parsed['pages']):
                raise ValueError('PDF page is outside the file')
            content = parsed['pages'][page - 1]
            result['page'] = page
        else:
            content = parsed['text']
        lines = [(i, line) for i, line in enumerate(content.splitlines(), 1) if not query or query in line.casefold()]
        selected = lines[offset:offset + limit]
        result.update(total=len(lines), text='\n'.join(line for _, line in selected), line_numbers=[i for i, _ in selected])
    result['next_offset'] = offset + limit if offset + limit < result['total'] else None
    if len(json.dumps(result).encode()) > 65536:
        raise ValueError('Selected content exceeds 64 KiB; select fewer rows or lines')
    return result


def main():
    limits()
    request = json.loads(sys.stdin.read(8192))
    folder = Path(request['folder'])
    action = request['action']
    if action == 'parse':
        result = parse(folder / 'original', request['suffix'])
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode('utf-8')
        if len(encoded) > MAX_UNPACKED:
            raise ValueError('Parsed file exceeds resource limits')
        (folder / 'parsed.json').write_bytes(encoded)
        result = {'kind': result['kind'], 'metadata': result['metadata']}
    elif action == 'render':
        result = render(folder / 'original', request['suffix'], request['page'], Path(request['destination']))
    else:
        result = read(folder, request['selection'])
    print(json.dumps({'ok': True, 'result': result}, ensure_ascii=False, allow_nan=False))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError, MemoryError, zipfile.BadZipFile, EOFError, KeyError, IndexError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc) or type(exc).__name__}))
        sys.exit(1)
