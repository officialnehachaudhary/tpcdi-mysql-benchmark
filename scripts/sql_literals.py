"""SQL literal encoding for generated input values."""


def sql_text(value):
    encoded = value.encode("utf-8").hex()
    return f"CONVERT(0x{encoded} USING utf8mb4)"
