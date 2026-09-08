"""Restore only the exact scoped rows from a verified retirement backup, on explicit apply."""
import argparse,gzip,hashlib,json
from pathlib import Path
from sqlalchemy import text,inspect
from src.core.db import engine
from retire_agentops import DETAILS,RESEARCH

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--backup-dir',type=Path,required=True);parser.add_argument('--database',required=True);parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    if engine.url.host not in {'localhost','127.0.0.1'} or engine.url.database!=args.database:raise RuntimeError('Restore requires the explicit local database target')
    info=json.loads((args.backup_dir/'backup-manifest.json').read_text());path=args.backup_dir/info['file']
    if path.parent!=args.backup_dir or hashlib.sha256(path.read_bytes()).hexdigest()!=info['sha256']:raise RuntimeError('Backup checksum mismatch')
    print(json.dumps({'database':args.database,'counts':info['counts'],'apply':args.apply}))
    if not args.apply:return
    with engine.begin() as c,gzip.open(path,'rt') as source:
        if c.scalar(text('SELECT current_schema()'))!='public':raise RuntimeError('Restore requires public schema')
        for line in source:
            item=json.loads(line);table=item['table']
            if table not in ('strategies','strategy_runs',*DETAILS,*RESEARCH):raise RuntimeError('Unexpected backup table')
            columns=list(item['row'])
            actual={x['name'] for x in inspect(c).get_columns(table)}
            if set(columns)!=actual:raise RuntimeError('Restore matching table schema before restoring '+table)
            updates=','.join('"'+x+'"=excluded."'+x+'"' for x in columns if x!='id')
            c.execute(text(f'INSERT INTO {table} SELECT * FROM jsonb_populate_record(NULL::{table},CAST(:row AS jsonb)) ON CONFLICT(id) DO UPDATE SET '+updates),{'row':json.dumps(item['row'])})
    print('restored')
if __name__=='__main__':main()
