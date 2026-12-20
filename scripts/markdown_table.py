"""Markdown tables padded so their columns also line up in a terminal."""


def format_markdown_table(header: list[str], rows: list[list[str]], *, text_column_count: int) -> list[str]:
    """The table's lines, each column padded to its widest cell; numbers aligned to the right."""
    columns = list(zip(header, *rows, strict=True))
    # A markdown separator needs at least three characters.
    widths = [max(3, *(len(cell) for cell in column)) for column in columns]
    is_text_by_column = [column_index < text_column_count for column_index in range(len(columns))]

    def format_row(cells: list[str]) -> str:
        padded_cells = [cell.ljust(width) if is_text else cell.rjust(width)
                        for cell, width, is_text in zip(cells, widths, is_text_by_column, strict=True)]
        return "| " + " | ".join(padded_cells) + " |"

    separator_cells = ["-" * width if is_text else "-" * (width - 1) + ":"
                       for width, is_text in zip(widths, is_text_by_column, strict=True)]
    return [format_row(header), "| " + " | ".join(separator_cells) + " |", *map(format_row, rows)]
