"""Explicit additive deployment; dry-run reports exact local target and existing row counts."""
import argparse
from pathlib import Path
from sqlalchemy import inspect, text
from sqlalchemy.schema import CreateTable, CreateIndex
from sqlalchemy.dialects import postgresql
from src.core.db import engine
from src.models.tables import CodexConversation, CodexConfiguration, CodexTurn, CodexEvent, CodexRuntime, CodexCommand
from src.knowledge.models import KnowledgeWorkspace
MODELS = (KnowledgeWorkspace, CodexConversation, CodexConfiguration, CodexTurn, CodexEvent, CodexRuntime, CodexCommand)


def ddl():
    parts = []
    for model in MODELS:
        parts.append(str(CreateTable(model.__table__, if_not_exists=True).compile(dialect=postgresql.dialect())).strip() + ';')
        for index in sorted(model.__table__.indexes, key=lambda item: item.name):
            parts.append(str(CreateIndex(index, if_not_exists=True).compile(dialect=postgresql.dialect())) + ';')
    parts.append(Path(__file__).with_name('codex_token_budget.sql').read_text().strip())
    return '\n'.join(line.rstrip() for line in '\n\n'.join(parts).splitlines()) + '\n'


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--sql', action='store_true'); parser.add_argument('--apply', action='store_true'); args = parser.parse_args()
    if args.sql: print(ddl(), end=''); return
    with engine.connect() as connection:
        if not args.apply:
            connection.execute(text('SET TRANSACTION READ ONLY'))
        print('target', dict(connection.execute(text('SELECT current_database() AS database,current_schema() AS schema,inet_server_port() AS port')).mappings().one()))
        tables = inspect(connection).get_table_names()
        for model in MODELS:
            name = model.__tablename__
            print(name, connection.scalar(text(f'SELECT count(*) FROM {name}')) if name in tables else 'create empty table')
        if 'codex_configurations' in tables:
            present = 'max_auto_tokens' in {item['name'] for item in inspect(connection).get_columns('codex_configurations')}
            print('max_auto_tokens', 'present' if present else 'add nullable BIGINT; existing records receive NULL')
        connection.rollback()
        if args.apply:
            with connection.begin(): connection.execute(text(ddl()))
            print('additive_codex_schema_applied')


if __name__ == '__main__': main()
