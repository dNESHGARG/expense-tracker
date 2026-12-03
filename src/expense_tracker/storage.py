"""SQLite persistence with account-scoped transaction identity."""
from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
import hashlib
from pathlib import Path
import sqlite3
from typing import Iterator

from .core import Transaction

SCHEMA = """
CREATE TABLE IF NOT EXISTS category_rules (
    pattern TEXT PRIMARY KEY,
    category TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    institution TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS transactions (
    fingerprint TEXT PRIMARY KEY,
    date TEXT NOT NULL,
    description TEXT NOT NULL,
    amount TEXT NOT NULL,
    category TEXT NOT NULL,
    transaction_id TEXT,
    account_id TEXT NOT NULL DEFAULT 'default'
);
CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(date);
"""


def fingerprint(tx: Transaction) -> str:
    """Identity based on account and external ID, or content fallback.

    The default account retains historical fingerprints for legacy imports.
    """
    if tx.transaction_id:
        fields = ('bank-id', tx.transaction_id) if tx.account_id == 'default' else (
            'bank-id', tx.account_id, tx.transaction_id)
    else:
        content = (tx.date.isoformat(), tx.description, str(tx.amount.normalize()), tx.category)
        fields = content if tx.account_id == 'default' else ('content', tx.account_id, *content)
    return hashlib.sha256('\x1f'.join(fields).encode('utf-8')).hexdigest()


@contextmanager
def connect(path: str | Path) -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(str(path))
    try:
        db.executescript(SCHEMA)
        columns = {row[1] for row in db.execute('PRAGMA table_info(transactions)')}
        if 'transaction_id' not in columns:
            db.execute('ALTER TABLE transactions ADD COLUMN transaction_id TEXT')
        if 'account_id' not in columns:
            db.execute("ALTER TABLE transactions ADD COLUMN account_id TEXT NOT NULL DEFAULT 'default'")
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_account_transaction_id '
                   'ON transactions(account_id, transaction_id) WHERE transaction_id IS NOT NULL')
        db.execute("INSERT OR IGNORE INTO accounts(id, name, institution) VALUES ('default', 'Legacy imports', '')")
        db.execute("INSERT OR IGNORE INTO accounts(id, name, institution) SELECT DISTINCT account_id, account_id, '' FROM transactions")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def import_transactions(db: sqlite3.Connection, transactions: list[Transaction]) -> int:
    """Insert new transactions atomically; return inserted row count."""
    rules = list_category_rules(db)
    before = db.total_changes
    with db:
        db.executemany(
            'INSERT OR IGNORE INTO transactions '
            '(fingerprint, date, description, amount, category, transaction_id, account_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            [(fingerprint(t), t.date.isoformat(), t.description, str(t.amount), categorize(t, rules),
              t.transaction_id, t.account_id) for t in transactions],
        )
    return db.total_changes - before


def list_transactions(db: sqlite3.Connection) -> list[Transaction]:
    from datetime import date
    return [Transaction(date.fromisoformat(day), description, Decimal(amount), category,
                        transaction_id, account_id)
            for day, description, amount, category, transaction_id, account_id in db.execute(
                'SELECT date, description, amount, category, transaction_id, account_id '
                'FROM transactions ORDER BY date, fingerprint'
            )]


def create_account(db: sqlite3.Connection, account_id: str, name: str, institution: str = '') -> None:
    """Create an account with a stable, non-sensitive identifier."""
    if not account_id.strip() or not name.strip() or account_id != account_id.strip():
        raise ValueError('Account ID and display name are required')
    with db:
        db.execute('INSERT INTO accounts(id, name, institution) VALUES (?, ?, ?)',
                   (account_id, name.strip(), institution.strip()))


def list_accounts(db: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """Return (account_id, display_name, institution) tuples."""
    return list(db.execute('SELECT id, name, institution FROM accounts ORDER BY id'))


def set_category_rule(db: sqlite3.Connection, pattern: str, category: str) -> None:
    pattern, category = pattern.strip().casefold(), category.strip()
    if not pattern or not category:
        raise ValueError('Pattern and category are required')
    with db:
        db.execute('INSERT INTO category_rules(pattern, category) VALUES (?, ?) '
                   'ON CONFLICT(pattern) DO UPDATE SET category=excluded.category',
                   (pattern, category))


def delete_category_rule(db: sqlite3.Connection, pattern: str) -> bool:
    with db:
        return db.execute('DELETE FROM category_rules WHERE pattern=?',
                          (pattern.strip().casefold(),)).rowcount > 0


def list_category_rules(db: sqlite3.Connection) -> list[tuple[str, str]]:
    return list(db.execute('SELECT pattern, category FROM category_rules '
                           'ORDER BY length(pattern) DESC, pattern ASC'))


def categorize(tx: Transaction, rules: list[tuple[str, str]]) -> str:
    if tx.category != 'Uncategorized':
        return tx.category
    description = tx.description.casefold()
    return next((category for pattern, category in rules if pattern in description),
                tx.category)
