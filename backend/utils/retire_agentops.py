"""Explicit, scoped retirement. Default is read-only; never infers lineage from strategy origin."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
from uuid import UUID
from sqlalchemy import text, inspect
from src.core.db import engine

DETAILS=('transactions','signals','portfolio_snapshots','backtest_jobs','support_resistance_run_events','support_resistance_run_materializations')
RESEARCH=('experiment_trials','experiment_candidates','experiment_rounds','research_experiments')
LEGACY_KEYS={'workflowRunId','workflow_run_id','agentopsRunId','agentops_run_id','tokenUsage'}

def cleaned(value):
    if isinstance(value,list):return [cleaned(v) for v in value]
    if not isinstance(value,dict):return value
    result={}
    for key,item in value.items():
        if key in LEGACY_KEYS:continue
        if key=='research_origin' and isinstance(item,dict) and any(k in item for k in LEGACY_KEYS):continue
        result[key]=cleaned(item)
    return result

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def records(c,table,where='',params=None):
    return list(c.execute(text(f'SELECT to_jsonb(t) FROM {table} t '+where+' ORDER BY id'),params or {}).scalars())

def snapshot(c,proof):
    target=dict(c.execute(text('SELECT current_database() AS database,current_schema() AS schema,inet_server_port() AS port')).mappings().one())
    if engine.url.host not in {'localhost','127.0.0.1'} or target['schema']!='public':raise RuntimeError('Only a named local public database is supported')
    ids=sorted(str(UUID(i)) for i in proof)
    if not ids or any(not proof[i] for i in ids):raise RuntimeError('Every selected ID requires explicit reviewed tool-result evidence')
    params={'ids':ids}
    runs=records(c,'strategy_runs');selected=[r for r in runs if r['id'] in ids]
    if len(selected)!=len(ids) or any(r['mode']!='backtest' or r['status'] not in {'completed','failed','cancelled'} for r in selected):raise RuntimeError('Selected runs must all be existing terminal backtests')
    for table in RESEARCH:
        if c.scalar(text(f'SELECT count(*) FROM {table}')):raise RuntimeError('Research rows now exist: rebuild explicit lineage manifest before this retirement')
    active=c.scalar(text("SELECT count(*) FROM backtest_jobs WHERE status IN ('queued','running')"))
    if active:raise RuntimeError('Wait for all queued/running backtests to finish before retirement')
    for table in inspect(c).get_table_names():
        for fk in inspect(c).get_foreign_keys(table):
            if fk['referred_table']=='strategy_runs' and table not in DETAILS+RESEARCH:
                raise RuntimeError(f'Unreviewed run dependency: {table}')
    counts={t:c.scalar(text(f'SELECT count(*) FROM {t} WHERE run_id=ANY(CAST(:ids AS uuid[]))'),params) for t in DETAILS}
    counts['strategy_runs']=len(ids)
    metadata=[]
    for table,column in [('strategies','params'),('strategy_runs','config_snapshot'),('strategy_runs','summary_metrics')]:
        for record in records(c,table):
            if table=='strategy_runs' and record['id'] in ids:continue
            if cleaned(record[column])!=record[column]:metadata.append({'table':table,'column':column,'id':record['id']})
    protected={}
    # Hash complete surviving rows after the explicitly intended metadata normalization.
    for table in ['strategies','strategy_runs']:
        values=records(c,table)
        if table=='strategy_runs':values=[r for r in values if r['id'] not in ids]
        protected[table]=digest([cleaned(r) for r in values])
    return {'target':target,'backtest_ids':ids,'proof_sha256':digest(proof),'delete_counts':counts,'metadata_updates':metadata,'protected_hashes':protected,
        'before':{'backtests':sum(r['mode']=='backtest' for r in runs),'paper_runs':sum(r['mode']=='paper' for r in runs),'strategies':len(records(c,'strategies'))}}

def backup(c,manifest,directory):
    path=directory/'retirement-rows.jsonl.gz'
    if path.exists():
        info=json.loads((directory/'backup-manifest.json').read_text())
        if info['snapshot_sha256']!=digest(manifest) or info['sha256']!=hashlib.sha256(path.read_bytes()).hexdigest():
            raise RuntimeError('Existing backup does not match this preflight')
        return info
    counts={}
    with gzip.open(path,'wt') as output:
        for table in ['strategies','strategy_runs',*DETAILS,*RESEARCH]:
            values=records(c,table,'WHERE run_id=ANY(CAST(:ids AS uuid[]))',{'ids':manifest['backtest_ids']}) if table in DETAILS else records(c,table)
            counts[table]=len(values)
            for row in values:output.write(json.dumps({'table':table,'row':row})+'\n')
    actual={}
    with gzip.open(path,'rt') as source:
        for line in source:
            item=json.loads(line);actual[item['table']]=actual.get(item['table'],0)+1
    if any(actual.get(t,0)!=n for t,n in counts.items()):raise RuntimeError('Backup record validation failed')
    info={'snapshot_sha256':digest(manifest),'file':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'counts':counts}
    (directory/'backup-manifest.json').write_text(json.dumps(info,indent=2))
    return info

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--proof',type=Path,required=True);parser.add_argument('--database',required=True)
    parser.add_argument('--manifest',type=Path,required=True);parser.add_argument('--backup-dir',type=Path)
    parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    proof=json.loads(args.proof.read_text())
    if engine.url.database!=args.database:raise RuntimeError('DATABASE_URL does not match the explicit --database target')
    with engine.connect() as c:
        if not args.apply:
            c.execute(text('SET TRANSACTION READ ONLY'));plan=snapshot(c,proof)
            args.manifest.write_text(json.dumps(plan,indent=2));print(json.dumps(plan,indent=2));return
        expected=json.loads(args.manifest.read_text())
        if args.backup_dir is None:raise RuntimeError('--apply requires --backup-dir')
        args.backup_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
        # Lock only the affected Quant tables. Signal Center, market data and shared native tables are not touched.
        c.execute(text('SET LOCAL lock_timeout = \'5s\''))
        c.execute(text('LOCK TABLE '+','.join(['strategies','strategy_runs',*DETAILS,*RESEARCH])+' IN SHARE ROW EXCLUSIVE MODE'))
        actual=snapshot(c,proof)
        if actual!=expected:raise RuntimeError('Preflight drift: regenerate and review the manifest')
        backup(c,actual,args.backup_dir)
        ids={'ids':actual['backtest_ids']}
        for table in DETAILS:
            result=c.execute(text(f'DELETE FROM {table} WHERE run_id=ANY(CAST(:ids AS uuid[]))'),ids)
            if result.rowcount!=actual['delete_counts'][table]:raise RuntimeError('Delete count drift: '+table)
        result=c.execute(text('DELETE FROM strategy_runs WHERE id=ANY(CAST(:ids AS uuid[]))'),ids)
        if result.rowcount!=len(actual['backtest_ids']):raise RuntimeError('Run count drift')
        for update in actual['metadata_updates']:
            table,column,identity=update['table'],update['column'],update['id']
            old=c.scalar(text(f'SELECT {column} FROM {table} WHERE id=CAST(:id AS uuid)'),{'id':identity})
            c.execute(text(f'UPDATE {table} SET {column}=CAST(:value AS jsonb) WHERE id=CAST(:id AS uuid)'),{'id':identity,'value':json.dumps(cleaned(old))})
        for table,expected_hash in actual['protected_hashes'].items():
            if digest([cleaned(r) for r in records(c,table)])!=expected_hash:raise RuntimeError('Protected record changed: '+table)
        c.commit()
        (args.backup_dir/'applied-manifest.json').write_text(json.dumps(actual,indent=2))
        print(json.dumps({'applied':True,'target':actual['target'],'deleted':actual['delete_counts'],'metadata_updates':len(actual['metadata_updates']),'backup':str(args.backup_dir)}))

if __name__=='__main__':main()
