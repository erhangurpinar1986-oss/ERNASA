"""Kalıcı koruma: psycopg2 parametreli sorguda sabit '%' karakteri IndexError üretir.

30.11.2026 canlı hatası: hr_flow_automation.sweep içindeki LIKE '%"unreadable"%' her dakika
'FLOW notice worker unavailable (IndexError)' üretip hatırlatma/durum e-postalarını durdurdu.
"""
import ast
import pathlib
import re


def test_sql_with_parameters_has_no_unescaped_percent():
    """psycopg2: parametreli sorguda sabit '%' IndexError üretir (canlıdaki sweep hatası). Kalıcı koruma."""
    offenders = []
    root = pathlib.Path(__file__).resolve().parent.parent
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("execute", "executemany")
                    and len(node.args) >= 2 and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                sql = node.args[0].value
                if re.search(r"%(?![s%(])", sql) or re.search(r"(?<!%)%(?=[^s%(]|$)", sql.replace("%%", "")):
                    offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []
