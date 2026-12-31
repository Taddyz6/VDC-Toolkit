"""Import plain XLSX worksheets and rebuild a clean workbook from values only."""

from io import BytesIO
from zipfile import BadZipFile, ZipFile

from .errors import FlowError

_MAX_EXPANDED = 24 * 1024 * 1024


def _inspect(raw):
    # Reject macros, external references and embedded data before loading the workbook.
    from defusedxml.ElementTree import fromstring

    with ZipFile(BytesIO(raw)) as archive:
        files = archive.infolist()
        names = {part.filename.casefold() for part in files}
        if (
            not 1 <= len(files) <= 384
            or len(files) != len(names)
            or sum(part.file_size for part in files) > _MAX_EXPANDED
            or "xl/workbook.xml" not in names
        ):
            raise FlowError("请使用普通 XLSX 工作簿，解压后最多 24 MiB、384 个组件。")
        for part in files:
            name = part.filename.casefold()
            if part.is_dir():
                continue
            if not name.endswith((".xml", ".rels")) or name.startswith(
                ("xl/externallinks/", "xl/embeddings/", "xl/drawings/", "xl/charts/", "xl/pivot")
            ):
                raise FlowError("Excel 仅支持纯数据，请移除宏、嵌入对象和外部链接。")
            if name.endswith(".rels") or name == "[content_types].xml":
                for item in fromstring(archive.read(part), forbid_dtd=True):
                    if (
                        item.get("TargetMode") == "External"
                        or "macroenabled" in item.get("ContentType", "").casefold()
                    ):
                        raise FlowError("请移除 Excel 中的链接或宏，再提交纯数据工作簿。")


def read(raw, consume):
    """Stream row values. Do not trust worksheet dimensions declared by the file."""
    try:
        import defusedxml  # noqa: F401
        import openpyxl
    except ImportError:
        raise FlowError("暂时无法读取 Excel 文件，请改用 CSV。") from None
    try:
        _inspect(raw)
        book = openpyxl.load_workbook(
            BytesIO(raw), read_only=True, data_only=False, keep_links=False
        )
        try:
            if not 1 <= len(book.worksheets) <= 16:
                raise FlowError("Excel 请保留 1 至 16 张数据工作表。")
            for index, sheet in enumerate(book.worksheets, 1):
                if sheet.sheet_state != "visible":
                    raise FlowError("请移除隐藏表或设为可见后再扫描。")
                sheet.reset_dimensions()
                consume(index, _rows(sheet))
        finally:
            book.close()
    except FlowError:
        raise
    except BadZipFile:
        raise FlowError("工作簿损坏或并非有效的 XLSX 文件。") from None
    except Exception:  # noqa: BLE001
        # openpyxl and the XML/zip parsers may include hostile names and cell data.
        raise FlowError("Excel 无法完整读取，请另存为不带保护的纯数据 XLSX。") from None


def _rows(sheet):
    for row in sheet.iter_rows():
        if any(cell.data_type in ("f", "e") for cell in row):
            raise FlowError("Excel 中检测到公式或错误单元格，请先转为纯数据。")
        yield [cell.value for cell in row]


def write(sheets, target):
    import openpyxl

    # A new package prevents old shared strings, comments and document properties
    # from following the processed data into the result. Use generated sheet names.
    book = openpyxl.Workbook()
    book.remove(book.active)
    for index, rows in enumerate(sheets, 1):
        sheet = book.create_sheet(f"Sheet{index}")
        for row in rows:
            sheet.append(row)
    book.save(target)
