"""Layer 1 of the SQL firewall: AST check with sqlglot. (Layer 2 is the SQLite mode=ro connection.)"""
import sqlglot
from sqlglot import exp

from .db import AGENT_TABLES

FORBIDDEN_FUNCS = ("load_extension", "readfile", "writefile", "edit", "fts3_tokenizer", "sqlite_", "randomblob",
                   "zeroblob")
FORBIDDEN_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command, exp.Pragma,
                   exp.Attach, exp.Detach, exp.Transaction, exp.Commit, exp.Rollback)


class SQLGuardError(ValueError):
    pass


def validate_sql(sql: str) -> str:
    """Allow exactly one SELECT over the agent's tables. Returns normalized SQL or raises SQLGuardError."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="sqlite") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise SQLGuardError(f"SQL syntax error: {str(e).splitlines()[0]}") from e
    if len(statements) != 1:
        raise SQLGuardError("Exactly one SQL statement is allowed")
    stmt = statements[0]
    if not isinstance(stmt, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise SQLGuardError(f"Only SELECT is allowed, got {type(stmt).__name__.upper()}")
    for node in stmt.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise SQLGuardError(f"Forbidden operation: {type(node).__name__.upper()}")
    ctes = {c.alias_or_name.lower() for c in stmt.find_all(exp.CTE)}
    for t in stmt.find_all(exp.Table):
        name = (t.name or "").lower()
        if not name or (name not in AGENT_TABLES and name not in ctes):
            raise SQLGuardError(f"Table '{t.sql()}' is not allowed. Query only: {', '.join(sorted(AGENT_TABLES))}")
    for f in stmt.find_all(exp.Func):
        fname = (f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower()
        if any(fname.startswith(p) for p in FORBIDDEN_FUNCS):
            raise SQLGuardError(f"Function '{fname}' is not allowed")
    return stmt.sql(dialect="sqlite")
