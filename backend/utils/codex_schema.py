"""Explicit additive deployment; dry-run reports exact local target and existing row counts."""
import argparse
from sqlalchemy import inspect, text
from sqlalchemy.schema import CreateTable, CreateIndex
from sqlalchemy.dialects import postgresql
from src.core.db import engine
from src.models.tables import CodexConversation, CodexConfiguration, CodexTurn, CodexEvent, CodexRuntime, CodexCommand
MODELS = (CodexConversation, CodexConfiguration, CodexTurn, CodexEvent, CodexRuntime, CodexCommand)


def ddl():
    parts = []
    for model in MODELS:
        parts.append(str(CreateTable(model.__table__, if_not_exists=True).compile(dialect=postgresql.dialect())).strip() + ';')
        for index in sorted(model.__table__.indexes, key=lambda item: item.name):
            parts.append(str(CreateIndex(index, if_not_exists=True).compile(dialect=postgresql.dialect())) + ';')
    return '\n\n'.join(parts) + '\n'


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--sql', action='store_true'); parser.add_argument('--apply', action='store_true'); args = parser.parse_args()
    if args.sql: print(ddl(), end=''); return
    with engine.connect() as connection:
        print('target', dict(connection.execute(text('SELECT current_database() AS database,current_schema() AS schema,inet_server_port() AS port')).mappings().one()))
        tables = inspect(connection).get_table_names()
        for model in MODELS:
            name = model.__tablename__
            print(name, connection.scalar(text(f'SELECT count(*) FROM {name}')) if name in tables else 'create empty table')
        connection.rollback()
        if args.apply:
            with connection.begin(): connection.execute(text(ddl()))
            print('additive_codex_schema_applied')


if __name__ == '__main__': main()
